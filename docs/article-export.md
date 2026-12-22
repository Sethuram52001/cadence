# Prepare one Technology Brief article export

Start with a copy of the [example input](../examples/brief.json) under
`.cadence/`. Keep the same export for both providers when comparing
them. This is a manual, local capture of public articles. The importer
never fetches URLs.

## Capture and reconcile

1. Set `cutoff` to one instant with an explicit time zone. For Wednesday,
   January 8, 2025 at 08:00 UTC, include articles first published **after**
   Monday 08:00 UTC and **through** Wednesday 08:00 UTC. An updated date
   alone cannot establish eligibility.
2. Set `workflow.publishers` to the trusted publisher names. Create one
   listing per name. Copy the first listing URL into `first`, then follow
   every page covering the window, including pages of different content
   types. Record the next page's absolute URL in `next` and use `null`
   only when coverage is complete. The importer checks that the chain
   starts at `first`, has no gaps or loops and ends explicitly.
3. Reconcile each page against its publisher. For every item in the
   window, verify the original URL, exact publication time, title and
   complete article text including the ending. Use only public items
   approved for this purpose. Keep release notes and independent articles
   eligible regardless of format. Do not impose a count limit.
4. For a confirmed empty listing, include a page with `articles: []`.
   A failed lookup or inaccessible article leaves the capture incomplete.
   Stop and resolve it before evaluation. The importer cannot detect
   omissions inside a page, partial text presented as complete, or a URL
   attributed to the wrong publisher.

This fragment illustrates one listing. Replace the example content and
keep the remaining workflow and provider settings from the prototype input.

```json
{
  "cutoff": "2025-01-08T08:00:00Z",
  "workflow": {"id": "daily", "publishers": ["Lab"]},
  "listings": [
    {
      "publisher": "Lab",
      "first": "https://example.org/news",
      "pages": [
        {
          "url": "https://example.org/news",
          "next": null,
          "articles": [
            {
              "title": "Queue update",
              "url": "https://example.org/queue?utm_source=feed",
              "canonical_url": "https://example.org/queue",
              "published": "2025-01-06T18:00:00+00:00",
              "body": "The queue now waits for a write acknowledgment before sending the next batch."
            }
          ]
        }
      ]
    }
  ]
}
```

## Reuse selected article IDs

Provide `canonical_url` only when verified at the publisher. Otherwise,
omit the field and Cadence uses `url` for identity. The original URL
remains the display link. Article IDs stay stable across fragments and
known tracking parameters. Other query values remain significant.
Aliases without a shared canonical URL may count as separate articles.
Conflicting copies require manual review.

Optionally add `"previous": {"workflow_id": "daily", "ids": [...]}` at
the top level. Replace `[...]` with the complete `selected_ids` list
from the chosen attempt in the preceding edition's `review.json`.
Omit `previous` for the first edition. Keep the same exclusions for
both providers. Articles the previous edition passed over remain
eligible, as do other authors' accounts of the same event.

The coverage counts on stderr show eligible articles per publisher
after filtering and deduplication. For matching copies, the first in
configured publisher and page order receives the count.
