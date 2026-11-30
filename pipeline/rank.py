"""Gem score and underdogs.

    Q    = (novelty + craft + substance + delight - 4) / 16
    E    = 0.5 + (p - 0.5) * n / (n + k)    p = points percentile in the quarter, n = points + comments
    gem  = min(100, round(100 * merit * boosts * penalties)),  merit = weighted mean of Q and E

E is missing for the first 6 hours, and merit then uses Q alone. Scores are recomputed every run
until a post is 72 hours old, then frozen. Duplicates and underdogs are re-evaluated on every run
because they depend on the other posts in the quarter.
"""
from __future__ import annotations

import argparse
from bisect import bisect_left, bisect_right
from datetime import datetime
from urllib.parse import urlparse

from . import common

MIN_POOL = 10  # fewest posts in a quarter before underdogs are worked out


def q_score(quality: dict) -> float:
    return (sum(quality[k] for k in ("novelty", "craft", "substance", "delight")) - 4) / 16


def percentile(sorted_vals: list[int], v: int) -> float:
    """Mid-rank percentile of v within sorted_vals (0 to 1)."""
    lo, hi = bisect_left(sorted_vals, v), bisect_right(sorted_vals, v)
    return (lo + hi) / 2 / max(len(sorted_vals), 1)


def quantile(sorted_vals: list[float], q: float) -> float:
    return sorted_vals[round(q * (len(sorted_vals) - 1))]


def norm_url(url: str) -> str:
    u = urlparse(url)
    query = "&".join(sorted(p for p in u.query.split("&") if p and not p.startswith("utm_")))
    base = f"{u.netloc.lower().removeprefix('www.')}{u.path.rstrip('/')}"
    return f"{base}?{query}" if query else base


def flags_of(item: dict) -> set[str]:
    flags = set(item["tags"].get("flags") or [])
    if (item.get("page") or {}).get("dead"):
        flags.add("dead")
    return flags


def multiplier(item: dict, w: dict) -> float:
    flags = flags_of(item)
    boost = 1.0
    for f in w["boost_flags"]:
        if f in flags:
            boost *= w["boost_each"]
    if item["tags"].get("kind") in w["boost_kinds"]:
        boost *= w["boost_each"]
    boost = min(boost, w["boost_cap"])
    for f, m in w["penalties"].items():
        if f in flags:
            boost *= m
    return boost


def score_item(item: dict, now: datetime, quarter_points: list[int], w: dict) -> dict:
    hn = item["hn"]
    Q = q_score(item["quality"])
    E = None
    if common.age_hours(item, now) >= w["min_age_hours_for_E"] and quarter_points:
        n = hn["points"] + hn["comments"]
        p = percentile(quarter_points, hn["points"])
        E = 0.5 + (p - 0.5) * n / (n + w["e_shrink_k"])
    parts = {"Q": Q, "E": E}
    wt = w["weights"]
    den = sum(wt[k] for k, v in parts.items() if v is not None)
    merit = sum(wt[k] * v for k, v in parts.items() if v is not None) / den
    gem = min(100, round(100 * merit * multiplier(item, w)))
    return {"Q": round(Q, 4), "E": None if E is None else round(E, 4), "gem": gem,
            "underdog": False, "theme_underdog": [], "duplicate": False, "scored_at": common.iso(now)}


def rank_items(items: list[dict], now: datetime, w: dict, force_all: bool = False) -> dict:
    """Score, dedupe and flag underdogs in place. Returns counts and the ids that changed."""
    scorable = [it for it in items if it.get("tags") and not it["tags"].get("needs_review") and it.get("quality")]
    changed: set[int] = set()

    # points distribution per quarter (posts old enough for their points to mean something)
    pools: dict[str, list[int]] = {}
    for it in items:
        if common.age_hours(it, now) >= w["min_age_hours_for_E"]:
            pools.setdefault(common.quarter_of(it), []).append(it["hn"]["points"])
    for v in pools.values():
        v.sort()

    rescored = 0
    for it in scorable:
        if it.get("score") is None or force_all or common.age_hours(it, now) < w["freeze_after_hours"]:
            old = it.get("score")
            new = score_item(it, now, pools.get(common.quarter_of(it), []), w)
            if old:
                new["duplicate"], new["underdog"], new["theme_underdog"] = old["duplicate"], old["underdog"], old["theme_underdog"]
            it["score"] = new
            rescored += 1
            if not old or {k: v for k, v in old.items() if k != "scored_at"} != {k: v for k, v in new.items() if k != "scored_at"}:
                changed.add(it["id"])

    # duplicates: the same project posted more than once keeps only its best post
    groups: dict[str, list[dict]] = {}
    for it in scorable:
        if it["hn"].get("url"):
            groups.setdefault(norm_url(it["hn"]["url"]), []).append(it)
    dup_ids: set[int] = set()
    for members in groups.values():
        if len(members) > 1:
            members.sort(key=lambda m: (-m["score"]["gem"], -m["hn"]["points"], m["id"]))
            dup_ids.update(m["id"] for m in members[1:])

    # underdogs, per quarter and per theme
    by_quarter: dict[str, list[dict]] = {}
    for it in scorable:
        if it["id"] not in dup_ids:
            by_quarter.setdefault(common.quarter_of(it), []).append(it)

    def thresholds(members: list[dict]):
        gems = sorted(m["score"]["gem"] for m in members)
        pts = sorted(m["hn"]["points"] for m in members)
        return quantile(gems, w["underdog_gem_pct"]), quantile(pts, w["underdog_points_pct"])

    underdogs: set[int] = set()
    theme_underdogs: dict[int, list[str]] = {}
    for members in by_quarter.values():
        if len(members) >= MIN_POOL:
            g_thr, p_thr = thresholds(members)
            underdogs.update(m["id"] for m in members if m["score"]["gem"] >= g_thr and m["hn"]["points"] <= p_thr)
        themed: dict[str, list[dict]] = {}
        for m in members:
            for t in m["tags"].get("themes") or []:
                themed.setdefault(t, []).append(m)
        for t, group in themed.items():
            if len(group) >= w["theme_min_items"]:
                g_thr, p_thr = thresholds(group)
                for m in group:
                    if m["score"]["gem"] >= g_thr and m["hn"]["points"] <= p_thr:
                        theme_underdogs.setdefault(m["id"], []).append(t)

    for it in scorable:
        s = it["score"]
        new = (it["id"] in dup_ids, it["id"] in underdogs, sorted(theme_underdogs.get(it["id"], [])))
        if (s["duplicate"], s["underdog"], s["theme_underdog"]) != new:
            s["duplicate"], s["underdog"], s["theme_underdog"] = new
            changed.add(it["id"])

    return {"scorable": len(scorable), "rescored": rescored, "duplicates": len(dup_ids),
            "underdogs": len(underdogs), "theme_underdogs": len(theme_underdogs), "changed": changed}


def main(argv: list[str] | None = None, now: datetime | None = None) -> dict:
    ap = argparse.ArgumentParser(prog="pipeline.rank")
    ap.add_argument("--all", action="store_true", help="rescore every item, including frozen ones")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)
    w = common.load_config("weights")
    store = common.Store()
    items = list(store.items())
    res = rank_items(items, now or common.utcnow(), w, force_all=args.all)
    if not args.dry_run:
        for it in items:
            if it["id"] in res["changed"]:
                store.touch(it)
        store.save()
    res["changed"] = len(res["changed"])
    print(f"rank: {res}")
    return res


if __name__ == "__main__":
    main()
