"""The nightly run: harvest -> fetch -> classify -> rank -> publish.

A failed stage stops the run and puts data/items back exactly as it was. Every run, successful or
not, appends one line to data/runs.jsonl. Classification stops at the spending cap (`max_run_usd`
in config/pipeline.json, or the MAX_RUN_USD environment variable); the posts left over are picked up
on the next run, newest first.
"""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
import time
import traceback
from datetime import datetime
from pathlib import Path

from . import classify, common, fetch, harvest, publish, rank


def run(session=None, client=None, now: datetime | None = None) -> dict:
    now = now or common.utcnow()
    cfg = common.load_config("pipeline")
    items_dir = common.data_dir() / "items"
    snapshot = Path(tempfile.mkdtemp(prefix="sl-snapshot-")) / "items"
    if items_dir.exists():
        shutil.copytree(items_dir, snapshot)
    log: dict = {"started_at": common.iso(now), "ok": True, "stages": {}, "error": None}
    t0 = time.time()
    stage = "start"
    try:
        session = session or common.make_session()
        budget = os.environ.get("MAX_RUN_USD")
        stage = "harvest"
        log["stages"][stage] = harvest.main([], session, now)
        stage = "fetch"
        log["stages"][stage] = fetch.main([], session, now)
        stage = "classify"
        args = ["--budget", budget] if budget else []
        res = classify.main(args, client, now)
        log["stages"][stage] = {k: res[k] for k in ("targets", "done", "needs_review", "cost_usd", "stopped_for_budget")}
        stage = "rank"
        res = rank.main([], now)
        log["stages"][stage] = res
        stage = "publish"
        log["stages"][stage] = publish.main([], now)
    except BaseException as e:  # noqa: BLE001 - SystemExit from a missing key must also roll back
        log["ok"] = False
        log["error"] = f"{stage}: {type(e).__name__}: {e}"
        traceback.print_exc()
        shutil.rmtree(items_dir, ignore_errors=True)
        if snapshot.exists():
            shutil.copytree(snapshot, items_dir)
    finally:
        shutil.rmtree(snapshot.parent, ignore_errors=True)
    log["cost_usd"] = log["stages"].get("classify", {}).get("cost_usd", 0.0)
    log["seconds"] = round(time.time() - t0, 1)
    common.append_jsonl(common.data_dir() / "runs.jsonl", log)
    return log


def main() -> None:
    log = run()
    print("run:", log)
    sys.exit(0 if log["ok"] else 1)


if __name__ == "__main__":
    main()
