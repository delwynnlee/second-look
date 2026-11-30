import gzip
import json
from datetime import timedelta

import pytest

from pipeline import common, publish, rank
from tests.fakes import NOW

W = common.load_config("weights")


def mk(i, pts=5, comments=2, q=(3, 3, 3, 3), flags=(), kind="tool", age_h=100.0, themes=(), url="auto", dead=False):
    created = NOW - timedelta(hours=age_h)
    return {
        "id": i,
        "hn": {"title": f"Show HN: P{i} – thing", "url": f"https://p{i}.example/" if url == "auto" else url,
               "domain": "x", "by": "a", "created_at": common.iso(created), "points": pts, "comments": comments, "text": None},
        "page": {"dead": dead, "parked": False, "error": None, "status": 200, "readable": True},
        "tags": {"kind": kind, "domains": ["dev-tools"], "themes": list(themes), "theme_candidates": [],
                 "price": "free", "flags": list(flags), "blurb": "A short blurb that is long enough to look real here."},
        "quality": dict(zip(("novelty", "craft", "substance", "delight"), q)),
        "score": None,
    }


def rank_one(item, others=(), w=W, now=NOW):
    items = [item, *others]
    rank.rank_items(items, now, w)
    return item["score"]


def test_q_is_the_rubric_total_scaled_to_0_1():
    assert rank.q_score({"novelty": 1, "craft": 1, "substance": 1, "delight": 1}) == 0
    assert rank.q_score({"novelty": 5, "craft": 5, "substance": 5, "delight": 5}) == 1
    assert rank.q_score({"novelty": 3, "craft": 3, "substance": 3, "delight": 3}) == 0.5


def test_young_posts_are_scored_on_quality_alone():
    young = mk(1, age_h=2, q=(4, 4, 4, 4))
    s = rank_one(young)
    assert s["E"] is None and s["gem"] == round(100 * rank.q_score(young["quality"]))


def test_engagement_is_pulled_toward_neutral_when_there_are_few_votes():
    others = [mk(100 + i, pts=i) for i in range(50)]
    thin = rank_one(mk(1, pts=60, comments=0), others)      # top of the quarter, but n = 60
    thin2 = rank_one(mk(2, pts=3, comments=0, ), others)    # near the middle, tiny n
    assert thin["E"] > 0.5 > 0 and thin["E"] < 0.99
    assert abs(thin2["E"] - 0.5) < 0.1
    heavy = rank_one(mk(3, pts=2000, comments=500), others)
    assert heavy["E"] > thin["E"]


def test_gem_is_the_weighted_mean_of_q_and_e_times_boosts_and_penalties():
    base = rank_one(mk(1, q=(3, 3, 3, 3)))
    assert base["gem"] == round(100 * (0.65 * 0.5 + 0.35 * base["E"]))
    boosted = rank_one(mk(2, flags=["oss", "playable"], kind="hardware", q=(3, 3, 3, 3)))
    assert boosted["gem"] == round(100 * (0.65 * 0.5 + 0.35 * boosted["E"]) * 1.20)   # three boosts, capped at x1.20
    assert rank_one(mk(3, flags=["wrapper"]))["gem"] < base["gem"]
    waitlist = rank_one(mk(4, flags=["waitlist"]))
    assert waitlist["gem"] == round(base["gem"] * 0.3 if base["gem"] else 0) or abs(waitlist["gem"] - base["gem"] * 0.3) <= 1
    assert rank_one(mk(5, dead=True))["gem"] < base["gem"] * 0.25
    crowd = [mk(100 + i, pts=i) for i in range(50)]
    assert rank_one(mk(6, q=(5, 5, 5, 5), flags=["oss", "playable"], kind="hardware", pts=500, comments=100), crowd)["gem"] == 100


def test_the_same_url_posted_twice_keeps_only_the_best_post():
    a, b = mk(1, url="https://www.same.example/x/?utm_source=hn", q=(4, 4, 4, 4)), mk(2, url="https://same.example/x", q=(2, 2, 2, 2))
    rank.rank_items([a, b], NOW, W)
    assert not a["score"]["duplicate"] and b["score"]["duplicate"]


def test_underdogs_are_high_gem_and_low_points_within_the_quarter():
    items = [mk(i, pts=i * 3, q=(5, 5, 5, 5) if i in (3, 4, 40) else (2, 2, 2, 2)) for i in range(1, 41)]
    rank.rank_items(items, NOW, W)
    ud = {it["id"] for it in items if it["score"]["underdog"]}
    assert {3, 4} <= ud            # excellent and under-voted
    assert 40 not in ud            # excellent but already one of the most-voted
    assert all(not it["score"]["underdog"] for it in items if it["id"] in range(10, 40) and it["quality"]["novelty"] == 2)


def test_small_quarters_get_no_underdogs():
    items = [mk(i, pts=i, q=(5, 5, 5, 5)) for i in range(1, rank.MIN_POOL)]
    rank.rank_items(items, NOW, W)
    assert not any(it["score"]["underdog"] for it in items)


def test_theme_underdogs_are_worked_out_inside_each_theme():
    w = {**W, "theme_min_items": 20}
    llm = [mk(i, pts=i * 5, themes=["llm"], q=(5, 5, 5, 5) if i == 2 else (3, 3, 3, 3)) for i in range(1, 31)]
    few = [mk(100 + i, pts=i, themes=["rust"], q=(5, 5, 5, 5)) for i in range(1, 6)]
    rank.rank_items(llm + few, NOW, w)
    assert llm[1]["score"]["theme_underdog"] == ["llm"]
    assert all(it["score"]["theme_underdog"] == [] for it in few)       # fewer than theme_min_items


def test_scores_freeze_after_72_hours_unless_forced():
    old = mk(1, age_h=200)
    rank.rank_items([old], NOW, W)
    old["score"]["gem"] = 1
    rank.rank_items([old], NOW, W)
    assert old["score"]["gem"] == 1
    rank.rank_items([old], NOW, W, force_all=True)
    assert old["score"]["gem"] != 1
    young = mk(2, age_h=10)
    rank.rank_items([young], NOW, W)
    young["score"]["gem"] = 1
    rank.rank_items([young], NOW, W)
    assert young["score"]["gem"] != 1


def test_items_without_valid_tags_are_not_scored():
    review = mk(1)
    review["tags"] = {"needs_review": True, "errors": ["x"]}
    untagged = {**mk(2), "tags": None, "quality": None}
    res = rank.rank_items([review, untagged], NOW, W)
    assert res["scorable"] == 0 and review["score"] is None and untagged["score"] is None


def test_percentile_and_quantile():
    assert rank.percentile([1, 2, 3, 4], 2) == pytest.approx(0.375)
    assert rank.percentile([5, 5, 5, 5], 5) == 0.5
    assert rank.quantile([1, 2, 3, 4, 5], 0.8) == 4


# ------------------------------------------------------------------ publish

def scored(n=40):
    items = [mk(i, pts=i * 2, q=(5, 5, 5, 5) if i % 7 == 0 else (3, 3, 3, 2), flags=["playable"] if i % 5 == 0 else [],
                age_h=10 + i * 3, themes=["llm"] if i % 2 else []) for i in range(1, n + 1)]
    rank.rank_items(items, NOW, W)
    return items


def test_publishable_excludes_dead_duplicates_unreviewed_and_old():
    items = scored(12)
    items[0]["page"]["dead"] = True
    items[1]["score"]["duplicate"] = True
    items[2]["tags"] = {"needs_review": True}
    items[3]["hn"]["created_at"] = common.iso(NOW - timedelta(days=400))
    ids = {it["id"] for it in publish.publishable(items, NOW, 180)}
    assert ids.isdisjoint({items[i]["id"] for i in range(4)}) and len(ids) == 8


def test_rows_carry_only_our_own_blurb_tags_and_numbers():
    it = scored(3)[0]
    it["hn"]["text"] = "secret submitter text"
    r = publish.row(it)
    assert "secret" not in json.dumps(r)
    assert set(r) == {"id", "t", "u", "k", "d", "th", "f", "p", "b", "g", "ud", "tu", "pt", "c", "ts"}
    assert r["t"] == f"P{it['id']} – thing"


def test_trim_keeps_the_newest_then_the_best_and_fits_the_budget():
    rows = [publish.row(it) for it in scored(40)]
    base = {"generated_at": "x", "domains": [], "themes": []}
    full, trimmed = publish.fit_rows(rows, NOW, 10_000_000, base, 48)
    assert len(full) == 40 and not trimmed
    full_gz = len(gzip.compress(json.dumps({**base, "items": full}, separators=(",", ":"), ensure_ascii=False).encode()))
    budget = full_gz // 2
    kept, trimmed = publish.fit_rows(rows, NOW, budget, base, 48)
    assert trimmed and 0 < len(kept) < 40
    assert len(gzip.compress(publish._dump({**base, "items": kept}), compresslevel=6)) <= budget
    recent = [r for r in rows if r["ts"] >= int(NOW.timestamp()) - 48 * 3600]
    assert all(r in kept for r in recent[: len(kept)])


def test_feeds():
    rows = [publish.row(it) for it in scored(40)]
    rows[0].update(ud=1, ts=int(NOW.timestamp()) - 3600, f=["playable", "signup"])
    rows[1].update(ud=1, ts=int(NOW.timestamp()) - 10 * 86400)
    feeds = publish.build_feeds(rows, NOW, 48)
    assert rows[0]["id"] in feeds["unsung"] and rows[1]["id"] not in feeds["unsung"]
    assert rows[0]["id"] not in feeds["playable"]                      # needs an account
    playable = {r["id"] for r in rows if "playable" in r["f"] and "signup" not in r["f"]}
    assert set(feeds["playable"]) == playable


def test_publish_writes_both_files(env):
    res = publish.publish(scored(30), NOW)
    out = common.site_dir() / "data"
    index = json.loads((out / "index.json").read_text(encoding="utf-8"))
    assert index["count"] == res["rows"] == 30 and index["themes"][0]["id"] == "llm"
    assert set(json.loads((out / "feeds.json").read_text(encoding="utf-8"))) == {"unsung", "playable", "theme_unsung"}
