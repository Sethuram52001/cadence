"""Collect publisher feeds into the existing Technology Brief export format."""

import argparse
from datetime import datetime
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
import http.client
import json
from pathlib import Path
import re
import sys
from tempfile import NamedTemporaryFile
from urllib.parse import urljoin, urlsplit
from xml.etree import ElementTree as ET

from .editions import edition_for
from .guardrails import decode_document
from .pool import eligible, freeze


class _Text(HTMLParser):
    blocks = "br p li div blockquote tr h1 h2 h3 h4 h5 h6 pre".split()

    def __init__(self):
        super().__init__()
        self.parts = []
        self.hidden = False

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self.hidden = True
        elif tag in self.blocks:
            self.parts.append("\n\n")
        elif tag == "img" and dict(attrs).get("alt"):
            self.parts.append(f" {dict(attrs)['alt']} ")

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self.hidden = False
        elif tag in self.blocks:
            self.parts.append("\n\n")

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)

    def extract(self, markup):
        self.feed(markup)
        self.close()
        return "\n\n".join(text for part in re.split(r"\n\s*\n", "".join(self.parts))
                           if (text := " ".join(part.split())))


ATOM = "{http://www.w3.org/2005/Atom}"
ENCODED = "{http://purl.org/rss/1.0/modules/content/}encoded"


def _articles(channel, cutoff, full_text, edition):
    atom = channel.tag == ATOM + "feed"
    tag = ATOM + "entry" if atom else "item"
    for item in channel:
        if item.tag != tag:
            if item.tag.split("}")[-1] in ("item", "entry"):
                raise ValueError("Unexpected entry format")
            continue
        if atom:
            published = datetime.fromisoformat(item.findtext(ATOM + "published") or "")
        else:
            published = parsedate_to_datetime(item.findtext("pubDate") or "")
        if published.utcoffset() is None:
            raise ValueError("Publication time requires a UTC offset")
        if not eligible(published, cutoff, edition):
            continue
        if atom:
            url = next((link.get("href") for link in item.findall(ATOM + "link")
                        if link.get("rel", "alternate") == "alternate"), None)
            title = item.findtext(ATOM + "title")
            field = item.find(ATOM + ("summary" if full_text == "summary" else "content"))
            if field is None or field.get("type", "text") not in ("text", "html") or len(field):
                raise ValueError("Expected inline Atom text or HTML")
            body = field.text or ""
            if field.get("type") == "html":
                body = _Text().extract(body)
        else:
            url = item.findtext("link")
            title = item.findtext("title")
            field = item.find("description" if full_text == "description" else ENCODED)
            if field is None or len(field):
                raise ValueError("Expected full RSS content")
            body = _Text().extract(field.text or "")
        yield {"url": url, "title": title, "published": published.isoformat(), "body": body}


MAX_BYTES = 8 * 1024 * 1024


def _channel(raw):
    if len(raw) > MAX_BYTES or b"<!DOCTYPE" in raw or b"\x00" in raw:
        raise ValueError("Expected a bounded UTF-8 feed without a DTD")
    try:
        root = ET.fromstring(raw.decode("utf-8-sig"))
    except ET.ParseError:
        raise ValueError("Malformed feed XML") from None
    if root.tag == ATOM + "feed" and root.findtext(ATOM + "title"):
        return root
    channel = root.find("channel")
    if (root.tag == "rss" and len(root.findall("channel")) == 1
            and channel.findtext("title")):
        return channel
    raise ValueError("Expected RSS or Atom")


def _validate_url(url):
    if not isinstance(url, str) or not url.isascii() or re.search(r"[\s\\#]", url):
        raise ValueError("Expected an HTTPS feed URL")
    parts = urlsplit(url)
    if (parts.scheme != "https" or parts.username is not None or parts.port not in (None, 443)
            or not re.fullmatch(r"[A-Za-z0-9.-]+\.[A-Za-z]{2,}", parts.hostname or "")):
        raise ValueError("Expected an HTTPS publisher hostname")


def _listing(publisher, feed, cutoff, fetch, edition):
    first = url = feed["url"]
    pages = []
    seen = set()
    while url:
        _validate_url(url)
        if (url in seen or len(seen) >= 50
                or urlsplit(url).netloc != urlsplit(first).netloc):
            raise ValueError("Incomplete feed pagination")
        seen.add(url)
        channel = _channel(fetch(url))
        articles = list(_articles(channel, cutoff, feed.get("full_text"), edition))
        links = channel.findall(ATOM + "link[@rel='next']")
        if len(links) > 1 or (links and not links[0].get("href")):
            raise ValueError("Ambiguous feed pagination")
        following = urljoin(url, links[0].get("href")) if links else None
        pages.append({"url": url, "next": following, "articles": articles})
        url = following
    return {"publisher": publisher, "first": first, "pages": pages}


class FeedError(ValueError):
    """A publisher failure safe to report without response data or URLs."""


class TransientFeedError(FeedError):
    """A temporary failure reading a publisher feed."""


def _fetch(url):
    parts = urlsplit(url)
    connection = http.client.HTTPSConnection(parts.hostname, timeout=15)
    try:
        path = parts.path or "/"
        if parts.query:
            path += "?" + parts.query
        connection.request("GET", path, headers={"User-Agent": "Cadence/0.1"})
        response = connection.getresponse()
        if response.status != 200:
            error = FeedError
            if response.status in (408, 502, 503, 504) and response.getheader("Retry-After") is None:
                error = TransientFeedError
            raise error(f"HTTP {response.status}")
        return response.read(MAX_BYTES + 1)
    finally:
        connection.close()


def collect(config, cutoff: datetime, *, fetch=None):
    if cutoff.utcoffset() is None or not isinstance(config, dict):
        raise ValueError("Expected configuration and an offset-aware cutoff")
    workflow = config.get("workflow")
    publishers = workflow.get("publishers") if isinstance(workflow, dict) else None
    sources = config.get("feeds")
    if (not isinstance(publishers, list) or not publishers
            or not all(isinstance(p, str) and p.strip() and p.isprintable() for p in publishers)
            or not isinstance(sources, dict) or set(publishers) != set(sources)
            or len(publishers) != len(sources)):
        raise ValueError("Configure exactly one feed for every publisher")
    for feed in sources.values():
        if (not isinstance(feed, dict) or set(feed) - {"url", "full_text"}
                or feed.get("full_text") not in (None, "summary", "description")):
            raise ValueError("Invalid feed configuration")
        _validate_url(feed.get("url"))
    edition = edition_for(workflow.get("id"))
    data = dict(config, cutoff=cutoff.isoformat(), listings=[])
    data.pop("feeds")
    for publisher in publishers:
        try:
            listing = _listing(publisher, sources[publisher], cutoff, fetch or _fetch, edition)
        except TransientFeedError as error:
            raise TransientFeedError(f"{publisher}: {error}") from None
        except FeedError as error:
            raise FeedError(f"{publisher}: {error}") from None
        except (TimeoutError, ConnectionError, http.client.IncompleteRead) as error:
            raise TransientFeedError(f"{publisher}: incomplete feed ({type(error).__name__})") from None
        except (ValueError, OSError, http.client.HTTPException, OverflowError) as error:
            raise FeedError(f"{publisher}: incomplete feed ({type(error).__name__})") from None
        data["listings"].append(listing)
    freeze(data)
    return data


def main(argv=None, *, fetch=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("config", type=Path)
    parser.add_argument("--cutoff", type=datetime.fromisoformat, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        config = decode_document(args.config.read_text(encoding="utf-8"))
        data = collect(config, args.cutoff, fetch=fetch)
        with NamedTemporaryFile("w", encoding="utf-8", dir=args.output.parent) as temp:
            json.dump(data, temp, ensure_ascii=False)
            temp.flush()
            args.output.hardlink_to(temp.name)
    except FileExistsError:
        print("Export already exists", file=sys.stderr)
        return 1
    except ValueError as error:
        print(f"Collection failed: {error}", file=sys.stderr)
        return 1
    except OSError:
        print("Check configuration and output paths", file=sys.stderr)
        return 1
    print(json.dumps({"coverage": freeze(data)[1]}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
