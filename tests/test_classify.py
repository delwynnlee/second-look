import pytest

from pipeline import classify, common, fetch
from tests.fakes import NOW, FakeClient, FakeSession, make_projects
from tests.test_harvest_fetch import by_id, run_harvest

DOMAINS = {d["id"] for d in common.load_config("domains")}
THEMES = {t["id"] for t in common.load_config("themes")}
GOOD = {"kind": "tool", "domains": ["dev-tools"], "themes": ["rust"], "price": "free", "flags": ["oss"],
        "blurb": "A small Rust library for reading log files quickly, for people who debug production systems.",
        "novelty": 3, "craft": 4, "substance": 4, "delight": 3}


def test_validate_accepts_a_good_record_and_cleans_it():
    clean, errs = classify.validate({**GOOD, "themes": ["rust", "rust"], "theme_candidates": [" parsers ", ""]}, DOMAINS, THEMES)
    assert errs == []
    assert clean["tags"]["themes"] == ["rust"] and clean["tags"]["theme_candidates"] == ["parsers"]
    assert clean["quality"] == {"novelty": 3, "craft": 4, "substance": 4, "delight": 3}


@pytest.mark.parametrize("change,fragment", [
    ({"kind": "gadget"}, "kind"),
    ({"domains": []}, "domains"),
    ({"domains": ["dev-tools", "ai-ml", "data"]}, "domains"),
    ({"themes": ["not-a-theme"]}, "themes"),
    ({"themes": ["rust", "llm", "agents", "rag"]}, "themes"),
    ({"price": "cheap"}, "price"),
    ({"flags": ["shiny"]}, "flags"),
    ({"blurb": "Too short."}, "12 to 28"),
    ({"blurb": GOOD["blurb"] + " It is great!"}, "exclamation"),
    ({"blurb": 'A tool that says "hello" to every log line it reads, for people who debug production systems.'}, "quotation"),
    ({"novelty": 6}, "novelty"),
    ({"craft": "high"}, "craft"),
])
def test_validate_rejects_bad_records(change, fragment):
    _, errs = classify.validate({**GOOD, **change}, DOMAINS, THEMES)
    assert any(fragment in e for e in errs)


def test_tool_schema_lists_only_allowed_ids():
    tool = classify.make_tool(common.load_config("domains"), common.load_config("themes"))
    props = tool["input_schema"]["properties"]
    assert set(props["themes"]["items"]["enum"]) == THEMES
    assert set(props["domains"]["items"]["enum"]) == DOMAINS
    assert "blurb" in tool["input_schema"]["required"]


def test_system_prompt_contains_anchors_domains_themes_and_version():
    text = (common.ROOT / "prompts" / "classify.md").read_text(encoding="utf-8")
    system = classify.build_system(common.load_config("domains"), common.load_config("themes"),
                                   common.read_jsonl(common.ROOT / "prompts" / "quality_anchors.jsonl"))
    assert classify.prompt_version(text) == 1
    assert "{anchors}" not in system and "{themes}" not in system and "{domains}" not in system
    assert "llm: LLMs" in system and "Scores: novelty 5" in system


def setup(**client_kw):
    projects = make_projects()
    session = FakeSession(projects)
    store, _ = run_harvest(session)
    fetch.fetch_all(store, session, NOW)
    return projects, store, FakeClient(projects, **client_kw)


def test_classifies_fetched_and_text_only_posts_but_skips_dead_and_unfetched():
    projects, store, client = setup()
    summary = classify.classify_all(store, client, now=NOW, budget=5)
    items = by_id(store)
    assert items[projects[0].id]["tags"]["kind"] == projects[0].truth["kind"]
    assert items[projects[0].id]["quality"]["prompt_v"] == 1
    assert items[projects[0].id]["quality"]["model"] == "claude-haiku-5-5"
    assert items[projects[4].id]["tags"] is not None          # text-only post is classified
    assert items[projects[1].id]["tags"] is None              # 404 page
    assert items[projects[2].id]["tags"] is None              # parked page
    assert summary["needs_review"] == 0 and summary["done"] == client.calls
    assert summary["cost_usd"] == pytest.approx(client.calls * 150e-6, abs=1e-4)   # rounded to 4 places


def test_prompt_marks_page_text_as_untrusted_and_includes_it():
    projects, store, client = setup()
    classify.classify_all(store, client, now=NOW, budget=5, limit=1)
    assert "untrusted" in client.last_user and "Page text:" in client.last_user


def test_invalid_answer_is_retried_once_with_the_errors():
    projects, store, client = setup(bad_once={make_projects()[0].title})
    classify.classify_all(store, client, now=NOW, budget=5, ids={projects[0].id})
    assert client.calls == 2
    assert by_id(store)[projects[0].id]["tags"]["kind"] == projects[0].truth["kind"]
    assert "rejected" in client.last_user and "12 to 28" in client.last_user


def test_answer_that_stays_invalid_is_marked_needs_review_and_can_be_retried():
    projects, store, client = setup(always_bad={make_projects()[0].title})
    s = classify.classify_all(store, client, now=NOW, budget=5, ids={projects[0].id})
    tags = by_id(store)[projects[0].id]["tags"]
    assert s["needs_review"] == 1 and tags["needs_review"] and tags["errors"]
    calls = client.calls
    classify.classify_all(store, client, now=NOW, budget=5, ids={projects[0].id})
    assert client.calls == calls                              # not retried by default
    client.always_bad = set()
    classify.classify_all(store, client, now=NOW, budget=5, ids={projects[0].id}, retry=True)
    assert "needs_review" not in by_id(store)[projects[0].id]["tags"]


def test_spending_cap_stops_cleanly_and_the_rest_waits_for_the_next_run():
    projects, store, client = setup()
    est = classify.classify_all(store, client, now=NOW, dry_run=True)
    assert est["estimate_usd"] > 0 and client.calls == 0
    s = classify.classify_all(store, client, now=NOW, budget=est["estimate_usd"] / 3)
    assert s["stopped_for_budget"] and 0 < s["done"] < s["targets"]
    assert s["cost_usd"] <= est["estimate_usd"] / 3
    done_first = s["done"]
    s2 = classify.classify_all(store, client, now=NOW, budget=5)
    assert s2["targets"] == s["targets"] - done_first and not s2["stopped_for_budget"]


def test_newest_posts_come_first_and_a_failing_api_leaves_posts_for_next_time():
    projects, store, client = setup()
    eligible = [it for it in store.items() if classify._eligible(it, False)]
    expected = {it["id"] for it in sorted(eligible, key=lambda it: it["hn"]["created_at"], reverse=True)[:3]}
    s = classify.classify_all(store, client, now=NOW, budget=5, limit=3)
    assert s["done"] == 3 and {it["id"] for it in store.items() if it["tags"]} == expected

    class Down:
        def message(self, **kw):
            raise RuntimeError("API down")

    s = classify.classify_all(store, Down(), now=NOW, budget=5)
    assert s["done"] == 0 and s["needs_review"] == 0


def test_cost_from_usage_counts_cache_reads_and_writes():
    price = {"input": 0.10, "output": 0.50}
    u = {"input_tokens": 1000, "output_tokens": 100, "cache_creation_input_tokens": 2000, "cache_read_input_tokens": 4000}
    assert classify.usage_cost(u, price) == pytest.approx((1000 + 2500 + 400) * 0.10 / 1e6 + 100 * 0.50 / 1e6)
