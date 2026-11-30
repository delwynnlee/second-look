"""Write the site's data files from data/items.

site/data/index.json   compact rows, trimmed (lowest gem first) until it fits the gzip budget
site/data/feeds.json   precomputed id lists for the feeds

Only Second Look's own blurb, the tags and the numbers are published. Fetched page text and HN
comment text never leave cache/ and data/.
"""
from __future__ import annotations

import argparse
import gzip
import json
from datetime import datetime, timedelta

from . import common


def _dump(obj) -> bytes:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def row(it: dict) -> dict:
    hn, tags, score = it["hn"], it["tags"], it["score"]
    return {
        "id": it["id"],
        "t": common.strip_show_hn(hn["title"]),
        "u": hn.get("url"),
        "k": tags["kind"],
        "d": tags["domains"],
        "th": tags["themes"],
        "f": tags["flags"],
        "p": tags["price"],
        "b": tags["blurb"],
        "g": score["gem"],
        "ud": 1 if score["underdog"] else 0,
        "tu": score["theme_underdog"],
        "pt": hn["points"],
        "c": hn["comments"],
        "ts": int(common.parse_iso(hn["created_at"]).timestamp()),
    }


def publishable(items: list[dict], now: datetime, window_days: int) -> list[dict]:
    cutoff = now - timedelta(days=window_days)
    out = []
    for it in items:
        tags, score = it.get("tags"), it.get("score")
        if not tags or tags.get("needs_review") or not score or score["duplicate"]:
            continue
        if (it.get("page") or {}).get("dead"):
            continue
        if common.parse_iso(it["hn"]["created_at"]) < cutoff:
            continue
        out.append(it)
    return out


def fit_rows(rows: list[dict], now: datetime, max_gz: int, base: dict, unsung_hours: int) -> tuple[list[dict], bool]:
    """Keep the newest posts always, then the highest gem, as many as fit under max_gz."""
    recent_ts = int(now.timestamp()) - unsung_hours * 3600
    ordered = sorted(rows, key=lambda r: (r["ts"] < recent_ts, -r["g"], -r["pt"]))

    def size(n: int) -> int:
        return len(gzip.compress(_dump({**base, "items": ordered[:n]}), compresslevel=6))

    if size(len(ordered)) <= max_gz:
        return ordered, False
    lo, hi = 0, len(ordered)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if size(mid) <= max_gz:
            lo = mid
        else:
            hi = mid - 1
    return ordered[:lo], True


def build_feeds(rows: list[dict], now: datetime, unsung_hours: int) -> dict:
    cutoff = int(now.timestamp()) - unsung_hours * 3600
    by_gem = sorted(rows, key=lambda r: (-r["g"], -r["pt"]))
    theme_unsung: dict[str, list[int]] = {}
    for r in by_gem:
        for t in r["tu"]:
            theme_unsung.setdefault(t, []).append(r["id"])
    return {
        "unsung": [r["id"] for r in by_gem if r["ud"] and r["ts"] >= cutoff][:50],
        "playable": [r["id"] for r in by_gem if "playable" in r["f"] and "signup" not in r["f"]][:50],
        "theme_unsung": {t: ids[:30] for t, ids in theme_unsung.items()},
    }


def publish(items: list[dict], now: datetime, out_dir=None) -> dict:
    cfg, w = common.load_config("pipeline"), common.load_config("weights")
    domains, themes = common.load_config("domains"), common.load_config("themes")
    rows = [row(it) for it in publishable(items, now, cfg["publish_window_days"])]
    total = len(rows)
    base = {
        "generated_at": common.iso(now),
        "domains": [{"id": d["id"], "label": d["label"]} for d in domains],
        "themes": [{"id": t["id"], "label": t["label"]} for t in themes],
    }
    kept, trimmed = fit_rows(rows, now, cfg["publish_max_gz_bytes"], base, w["unsung_hours"])
    index = {**base, "count": len(kept), "total": total, "trimmed": trimmed, "items": kept}
    feeds = build_feeds(kept, now, w["unsung_hours"])
    out = (out_dir or common.site_dir()) / "data"
    out.mkdir(parents=True, exist_ok=True)
    (out / "index.json").write_bytes(_dump(index))
    (out / "feeds.json").write_bytes(_dump(feeds))
    return {"rows": len(kept), "total": total, "trimmed": trimmed,
            "index_gz_bytes": len(gzip.compress((out / "index.json").read_bytes())),
            "unsung": len(feeds["unsung"]), "playable": len(feeds["playable"])}


def main(argv: list[str] | None = None, now: datetime | None = None) -> dict:
    ap = argparse.ArgumentParser(prog="pipeline.publish")
    ap.parse_args(argv)
    res = publish(list(common.Store().items()), now or common.utcnow())
    print(f"publish: {res}")
    return res


if __name__ == "__main__":
    main()
