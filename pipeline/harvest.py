"""Harvest Show HN posts from the Algolia HN search API into data/items.

Algolia stops paging at about 1,000 hits per query, so the harvest goes one day at a time and
splits a day in half if it still reports more than 1,000 hits. Re-running over recent days also
refreshes points and comments, so no second API is needed.
"""
from __future__ import annotations

import argparse
import re
import time
from datetime import datetime, timedelta, timezone
from typing import Iterator
from urllib.parse import urlparse

from . import common

ALGOLIA = "https://hn.algolia.com/api/v1/search_by_date"
PAGE_SIZE = 1000
REFRESH_DAYS = 3


def _get(session, lo: int, hi: int, page: int) -> dict:
    params = {
        "tags": "story,show_hn",
        "hitsPerPage": PAGE_SIZE,
        "page": page,
        "numericFilters": f"created_at_i>={lo},created_at_i<{hi}",
    }
    resp = session.get(ALGOLIA, params=params, timeout=30)
    resp.raise_for_status()
    return resp.json()


def fetch_range(session, start: datetime, end: datetime, pause: float = 0.2) -> Iterator[dict]:
    """Yield every hit with start <= created_at < end."""
    stack = [(int(start.timestamp()), int(end.timestamp()))]
    while stack:
        lo, hi = stack.pop()
        data = _get(session, lo, hi, 0)
        if data["nbHits"] > PAGE_SIZE and hi - lo > 1:
            mid = (lo + hi) // 2
            stack.extend([(mid, hi), (lo, mid)])
            continue
        yield from data["hits"]
        for page in range(1, data.get("nbPages", 1)):
            time.sleep(pause)
            yield from _get(session, lo, hi, page)["hits"]
        time.sleep(pause)


def _plain(html: str | None, limit: int = 2000) -> str | None:
    if not html:
        return None
    text = re.sub(r"<[^>]+>", " ", html.replace("<p>", "\n"))
    from html import unescape

    text = re.sub(r"[ \t]+", " ", unescape(text)).strip()
    return text[:limit] or None


def domain_of(url: str | None) -> str | None:
    if not url:
        return None
    host = urlparse(url).netloc.lower()
    return host.removeprefix("www.") or None


def hit_to_hn(hit: dict) -> dict:
    created = datetime.fromtimestamp(hit["created_at_i"], tz=timezone.utc)
    url = hit.get("url") or None
    return {
        "title": hit["title"],
        "url": url,
        "domain": domain_of(url),
        "by": hit.get("author"),
        "created_at": common.iso(created),
        "points": hit.get("points") or 0,
        "comments": hit.get("num_comments") or 0,
        "text": _plain(hit.get("story_text")),
    }


def upsert(store: common.Store, hit: dict) -> str:
    """Add or refresh one item. Only the `hn` section is written. Returns 'new' or 'updated'."""
    if not hit.get("title") or not hit.get("created_at_i"):
        return "skipped"
    hn = hit_to_hn(hit)
    item_id = int(hit["objectID"])
    month = hn["created_at"][:7]
    existing = store.get(item_id, month)
    if existing:
        existing["hn"].update(points=hn["points"], comments=hn["comments"], text=hn["text"])
        store.touch(existing)
        return "updated"
    store.put({"id": item_id, "hn": hn, "page": None, "tags": None, "quality": None, "score": None})
    return "new"


def default_since(store: common.Store, now: datetime, window_days: int) -> datetime:
    newest = None
    for it in store.items():
        t = common.parse_iso(it["hn"]["created_at"])
        newest = t if newest is None or t > newest else newest
    if newest is None:
        return now - timedelta(days=window_days)
    return max(newest - timedelta(days=REFRESH_DAYS), now - timedelta(days=window_days))


def harvest(store: common.Store, session, since: datetime, until: datetime, dry_run: bool = False) -> dict:
    counts = {"new": 0, "updated": 0, "skipped": 0, "hits": 0}
    day = since.replace(hour=0, minute=0, second=0, microsecond=0)
    while day < until:
        end = min(day + timedelta(days=1), until)
        for hit in fetch_range(session, max(day, since), end):
            counts["hits"] += 1
            if not dry_run:
                counts[upsert(store, hit)] += 1
        if not dry_run:
            store.save()
        day += timedelta(days=1)
    return counts


def main(argv: list[str] | None = None, session=None, now: datetime | None = None) -> dict:
    ap = argparse.ArgumentParser(prog="pipeline.harvest")
    ap.add_argument("--since")
    ap.add_argument("--until")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)
    cfg = common.load_config("pipeline")
    now = now or common.utcnow()
    store = common.Store()
    since = common.parse_date(args.since) if args.since else default_since(store, now, cfg["window_days"])
    until = common.parse_date(args.until) if args.until else now
    counts = harvest(store, session or common.make_session(), since, until, args.dry_run)
    print(f"harvest {common.iso(since)} -> {common.iso(until)}: {counts}")
    return counts


if __name__ == "__main__":
    main()
