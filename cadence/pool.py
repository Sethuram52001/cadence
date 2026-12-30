"""Build a reproducible candidate set from local publisher listings."""

import re
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from urllib.parse import unquote, urlsplit

from .editions import DAILY, WEEKLY, edition_for


TRACKING = {"utm_source", "utm_medium", "utm_campaign", "utm_id",
            "utm_term", "utm_content", "gclid", "fbclid"}


def _text(record, field, location):
    value = record.get(field) if isinstance(record, dict) else None
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{location}: invalid {field}")
    return value


def _collection(record, field, location, item_type=dict):
    values = record.get(field) if isinstance(record, dict) else None
    if not isinstance(values, list) or not all(isinstance(v, item_type) for v in values):
        raise ValueError(f"{location}: invalid {field}")
    return values


def _instant(record, field, location):
    value = _text(record, field, location)
    for fmt in ("%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M:%S.%f%z", "%Y-%m-%dT%H:%M%z"):
        try:
            instant = datetime.strptime(value, fmt)
        except ValueError:
            continue
        # Python 3.15 can match %z without an offset.
        if instant.utcoffset() is not None:
            return instant
    raise ValueError(f"{location}: invalid {field}, expected a timestamp with offset")


def _url(record, field, location):
    value = _text(record, field, location)
    try:
        parts = urlsplit(value)
        if (parts.scheme not in ("http", "https") or not parts.hostname
                or parts.username is not None or parts.port == 0
                or not value.isprintable() or any(c in value for c in " <>\\")):
            raise ValueError
    except ValueError:
        raise ValueError(f"{location}: invalid {field}") from None
    return value


def _article_id(url):
    parts = urlsplit(url)
    query = "&".join(
        pair for pair in parts.query.split("&")
        if unquote(pair.partition("=")[0]).lower() not in TRACKING
    )
    identity = parts._replace(netloc=parts.netloc.lower(), query=query, fragment="")
    return sha256(identity.geturl().encode()).hexdigest()


def _items(listing):
    publisher = listing["publisher"]
    expected = _url(listing, "first", publisher)
    seen = set()
    for number, page in enumerate(_collection(listing, "pages", publisher), 1):
        location = f"{publisher} page {number}"
        url = _url(page, "url", location)
        if url != expected or url in seen or "next" not in page:
            raise ValueError(f"{location}: incomplete or repeated listing page")
        seen.add(url)
        expected = page["next"]
        for index, item in enumerate(_collection(page, "articles", location), 1):
            yield item, f"{location} article {index}"
    if not seen or expected is not None:
        raise ValueError(f"{publisher}: missing listing page {len(seen) + 1}")


def eligible(published, cutoff, edition=DAILY):
    age = cutoff.astimezone(UTC) - published.astimezone(UTC)
    if edition == WEEKLY:
        return timedelta(0) < age <= edition.lookback
    return timedelta(0) <= age < edition.lookback


def _candidates(listing, cutoff, edition):
    for item, location in _items(listing):
        if not eligible(_instant(item, "published", location), cutoff, edition):
            continue
        url = _url(item, "url", location)
        canonical = _url(item, "canonical_url", location) if "canonical_url" in item else url
        yield location, {
            "id": _article_id(canonical),
            "url": url,
            "publisher": listing["publisher"],
            "published": item["published"],
            "title": _text(item, "title", location),
            "body": _text(item, "body", location),
        }


def freeze(data):
    """Return unique eligible articles and counts, in configured publisher order."""
    cutoff = _instant(data, "cutoff", "export")
    workflow = data.get("workflow")
    workflow_id = _text(workflow, "id", "workflow")
    edition = edition_for(workflow_id)
    publishers = _collection(workflow, "publishers", "workflow", str)
    if not publishers or any(not p.strip() or not p.isprintable() for p in publishers):
        raise ValueError("workflow: invalid publishers")
    listings = _collection(data, "listings", "export")
    articles = {}
    aliases = {}
    coverage = dict.fromkeys(publishers, 0)
    for publisher in coverage:
        matches = [entry for entry in listings if entry.get("publisher") == publisher]
        if len(matches) != 1:
            raise ValueError(f"{publisher}: expected exactly one listing")
        for location, article in _candidates(matches[0], cutoff, edition):
            identity = article["id"]
            for key in (identity, _article_id(article["url"])):
                if aliases.setdefault(key, identity) != identity:
                    raise ValueError(f"{location}: conflicting canonical URLs")
            original = articles.setdefault(article["id"], article)
            if original["body"] != article["body"]:
                raise ValueError(f"{location}: conflicting copies of article {article['id']}")

    previous = data.get("previous")
    if previous is not None and _text(previous, "workflow_id", "previous") == workflow_id:
        for identity in _collection(previous, "ids", "previous", str):
            if not re.fullmatch("[0-9a-f]{64}", identity):
                raise ValueError("previous: invalid ids, copy selected_ids from review.json")
            articles.pop(identity, None)
    for article in articles.values():
        coverage[article["publisher"]] += 1
    return list(articles.values()), coverage
