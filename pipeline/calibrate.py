"""Calibration for M1: label 100 posts, then check that the top underdogs are really gems.

    python -m pipeline.calibrate sample   writes data/labels.csv with 100 random scored posts
    (fill the `label` column with gem, fine or skip)
    python -m pipeline.calibrate check    reports how many of the top 10 underdogs you labelled gem

The pass mark is at least 7 of the top 10 underdogs labelled gem.
"""
from __future__ import annotations

import csv
import random
import sys

from . import common

PASS_MARK = 7


def sample(n: int = 100) -> None:
    items = [it for it in common.Store().items() if it.get("score") and not it["score"]["duplicate"]]
    random.Random(11).shuffle(items)
    path = common.data_dir() / "labels.csv"
    old = {r["id"] for r in csv.DictReader(path.open(encoding="utf-8"))} if path.exists() else set()
    rows = [it for it in items if str(it["id"]) not in old][:n]
    new_file = not path.exists()
    with path.open("a", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        if new_file:
            w.writerow(["id", "title", "url", "blurb", "label"])
        for it in rows:
            w.writerow([it["id"], it["hn"]["title"], it["hn"].get("url") or "", it["tags"]["blurb"], ""])
    print(f"wrote {len(rows)} rows to {path}")


def check() -> int:
    path = common.data_dir() / "labels.csv"
    labels = {int(r["id"]): r["label"].strip().lower() for r in csv.DictReader(path.open(encoding="utf-8")) if r["label"].strip()}
    scored = [it for it in common.Store().items() if it.get("score") and it["id"] in labels]
    ranked = sorted((it for it in scored if it["score"]["underdog"]), key=lambda it: -it["score"]["gem"])[:10]
    if len(ranked) < 10:
        print(f"only {len(ranked)} labelled underdogs; label more posts (sample adds more) before checking")
        return 0
    gems = sum(labels[it["id"]] == "gem" for it in ranked)
    print(f"{gems} of the top 10 labelled underdogs are gems (pass mark {PASS_MARK})")
    return gems


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    {"sample": sample, "check": check}.get(cmd, lambda: print(__doc__))()
