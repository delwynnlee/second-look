import json

from pipeline import common, rank, run
from tests.fakes import NOW, FakeClient, FakeSession, make_projects


def snapshot():
    return {p.name: p.read_bytes() for p in sorted((common.data_dir() / "items").glob("*.gz"))}


def test_full_run_end_to_end_is_idempotent_and_logged():
    projects = make_projects()
    session, client = FakeSession(projects), FakeClient(projects)
    log = run.run(session, client, NOW)
    assert log["ok"], log
    assert set(log["stages"]) == {"harvest", "fetch", "classify", "rank", "publish"}
    assert log["stages"]["classify"]["done"] > 40 and log["cost_usd"] > 0

    index = json.loads((common.site_dir() / "data" / "index.json").read_text(encoding="utf-8"))
    titles = {r["t"] for r in index["items"]}
    assert index["count"] > 30
    assert all(not p.title.startswith("Show HN") or p.title[8:] not in titles for p in projects[1:3])  # dead + parked excluded
    assert all(r["b"] and r["k"] and r["d"] for r in index["items"])
    assert len([r for r in index["items"] if r["u"] == projects[5].url]) == 1                          # duplicate collapsed

    runs = common.read_jsonl(common.data_dir() / "runs.jsonl")
    assert len(runs) == 1 and runs[0]["ok"]

    calls, page_calls = client.calls, len(session.calls)
    log2 = run.run(session, client, NOW)
    assert log2["ok"] and client.calls == calls                       # nothing was classified twice
    assert log2["stages"]["classify"]["targets"] == 0
    assert len(session.calls) > page_calls                            # but harvest did run again
    assert len(common.read_jsonl(common.data_dir() / "runs.jsonl")) == 2


def test_failed_stage_rolls_data_back_and_reports(monkeypatch):
    projects = make_projects()
    assert run.run(FakeSession(projects), FakeClient(projects), NOW)["ok"]
    before = snapshot()

    newer = make_projects(n=70, seed=3)
    monkeypatch.setattr(rank, "rank_items", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    log = run.run(FakeSession(newer), FakeClient(newer), NOW)
    assert not log["ok"] and log["error"].startswith("rank:") and "boom" in log["error"]
    assert snapshot() == before
    assert common.read_jsonl(common.data_dir() / "runs.jsonl")[-1]["ok"] is False


def test_missing_api_key_fails_cleanly_and_leaves_no_data():
    projects = make_projects()
    log = run.run(FakeSession(projects), None, NOW)
    assert not log["ok"] and "ANTHROPIC_API_KEY" in log["error"]
    assert snapshot() == {}


def test_spending_cap_from_the_environment(monkeypatch):
    projects = make_projects()
    monkeypatch.setenv("MAX_RUN_USD", "0.002")
    log = run.run(FakeSession(projects), FakeClient(projects), NOW)
    cl = log["stages"]["classify"]
    assert log["ok"] and cl["stopped_for_budget"] and 0 < cl["done"] < cl["targets"] and cl["cost_usd"] <= 0.002
