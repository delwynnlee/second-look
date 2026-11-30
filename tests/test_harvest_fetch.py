import re
from datetime import timedelta

from pipeline import common, fetch, harvest
from tests.fakes import NOW, FakeResp, FakeSession, make_projects


def run_harvest(session, days=25):
    store = common.Store()
    counts = harvest.harvest(store, session, NOW - timedelta(days=days), NOW)
    return store, counts


def test_hit_mapping_strips_html_and_defaults():
    hit = {"objectID": "1", "title": "Show HN: X", "url": "https://www.example.com/a", "author": "a",
           "created_at_i": 1_700_000_000, "story_text": "<p>Hello &amp; welcome</p>"}
    hn = harvest.hit_to_hn(hit)
    assert hn["points"] == 0 and hn["comments"] == 0
    assert hn["domain"] == "example.com"
    assert hn["text"] == "Hello & welcome"
    assert hn["created_at"] == "2023-11-14T22:13:20Z"


def test_harvest_adds_items_and_refresh_keeps_other_sections():
    projects = make_projects()
    store, counts = run_harvest(FakeSession(projects))
    assert counts["new"] == len(projects) and counts["updated"] == 0
    assert all(set(it) == {"id", "hn", "page", "tags", "quality", "score"} for it in store.items())

    one = next(store.items())
    one["tags"] = {"kind": "tool"}
    store.touch(one)
    store.save()
    p = next(p for p in projects if p.id == one["id"])
    p.points += 50
    store2, counts2 = run_harvest(FakeSession(projects))
    assert counts2["updated"] == len(projects) and counts2["new"] == 0
    again = next(it for it in store2.items() if it["id"] == one["id"])
    assert again["hn"]["points"] == p.points
    assert again["tags"] == {"kind": "tool"}


def test_harvest_splits_a_range_that_reports_over_1000_hits():
    class Busy(FakeSession):
        def _algolia(self, params):
            lo, hi = (int(x) for x in re.findall(r"created_at_i(?:>=|<)(\d+)", params["numericFilters"]))
            if hi - lo > 6 * 3600:
                return FakeResp(200, json_data={"nbHits": 1500, "nbPages": 2, "hits": []})
            return super()._algolia(params)

    projects = make_projects()
    session = Busy(projects)
    store, counts = run_harvest(session)
    assert counts["new"] == len(projects)
    assert session.algolia_pages > 25


def test_default_since_resumes_from_newest_minus_refresh_window():
    store, _ = run_harvest(FakeSession(make_projects()))
    newest = max(common.parse_iso(it["hn"]["created_at"]) for it in store.items())
    assert harvest.default_since(store, NOW, 30) == newest - timedelta(days=harvest.REFRESH_DAYS)


def test_default_since_for_an_empty_store_is_the_window():
    assert harvest.default_since(common.Store(), NOW, 30) == NOW - timedelta(days=30)


def fetched(projects=None, now=NOW):
    projects = projects or make_projects()
    session = FakeSession(projects)
    store, _ = run_harvest(session)
    counts = fetch.fetch_all(store, session, now)
    return projects, session, store, counts


def by_id(store):
    return {it["id"]: it for it in store.items()}


def test_fetch_records_page_sections_and_caches_text():
    projects, session, store, counts = fetched()
    items = by_id(store)
    ok = items[projects[0].id]["page"]
    assert ok["status"] == 200 and ok["readable"] and not ok["dead"]
    assert ok["title"] == projects[0].name
    assert "text" not in ok
    cached = fetch.read_cached_text(projects[0].url)
    assert cached["text"] and len(cached["text"]) <= 4000

    assert items[projects[1].id]["page"]["dead"] and items[projects[1].id]["page"]["status"] == 404
    parked = items[projects[2].id]["page"]
    assert parked["parked"] and parked["dead"]
    blocked = items[projects[3].id]["page"]
    assert blocked["error"] == "robots" and not blocked["dead"] and blocked["status"] is None
    assert items[projects[4].id]["page"] is None  # text-only post: nothing to fetch
    assert not items[projects[6].id]["page"]["readable"]
    assert counts["dead"] == 2 and counts["unreadable"] >= 1


def test_each_url_is_fetched_once_and_robots_is_asked_once_per_host():
    projects, session, store, _ = fetched()
    page_calls = [c for c in session.calls if c == projects[0].url]
    assert len(page_calls) == 1
    assert session.calls.count(projects[0].url.rstrip("/") + "/robots.txt") == 1
    n = len(session.calls)
    fetch.fetch_all(store, session, NOW)
    assert len(session.calls) == n  # nothing new to fetch, not even the dead pages yet


def test_dead_pages_are_retried_after_12_hours_at_most_three_times():
    projects, session, store, _ = fetched()
    dead_id = projects[1].id
    later = NOW
    for expected in (2, 3):
        later += timedelta(hours=13)
        fetch.fetch_all(store, session, later)
        assert by_id(store)[dead_id]["page"]["attempts"] == expected
    n = len(session.calls)
    fetch.fetch_all(store, session, later + timedelta(hours=13))
    assert len(session.calls) == n


def test_parse_html_extracts_title_description_and_visible_text():
    html = ('<html><head><title> T </title><meta property="og:description" content="D"></head>'
            "<body><nav>menu</nav><script>x()</script><p>Hello   world</p></body></html>")
    title, desc, text = fetch.parse_html(html, 4000)
    assert (title, desc, text) == ("T", "D", "Hello world")
    assert len(fetch.parse_html("<p>" + "a " * 5000 + "</p>", 100)[2]) <= 100


def test_page_larger_than_the_cap_is_truncated():
    big = "<html><body>" + "<p>word</p>" * 400_000 + "</body></html>"
    cfg = common.load_config("pipeline")

    class Big:
        def get(self, url, **kw):
            return FakeResp(200, big, url=url) if not url.endswith("robots.txt") else FakeResp(404)

    page, text = fetch.fetch_one(Big(), fetch.Robots(Big()), "https://big.example/", cfg, NOW, 1)
    assert page["readable"] and len(text) <= cfg["page_text_chars"]
