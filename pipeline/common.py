"""Shared helpers: paths, config, item storage, and a polite HTTP session.

Items live in data/items/YYYY-MM.jsonl.gz, one JSON object per line, keyed by HN item id.
Each pipeline stage owns one section of an item and leaves the others untouched.
"""
from __future__ import annotations

import gzip
import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterable, Iterator

ROOT = Path(__file__).resolve().parent.parent


def data_dir() -> Path:
    return Path(os.environ.get("SL_DATA", ROOT / "data"))


def cache_dir() -> Path:
    return Path(os.environ.get("SL_CACHE", ROOT / "cache"))


def site_dir() -> Path:
    return Path(os.environ.get("SL_SITE", ROOT / "site"))


def load_config(name: str):
    return json.loads((ROOT / "config" / f"{name}.json").read_text(encoding="utf-8"))


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def parse_date(s: str) -> datetime:
    """Accept YYYY-MM-DD or a full ISO timestamp; return an aware UTC datetime."""
    dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def month_of(item: dict) -> str:
    return item["hn"]["created_at"][:7]


def quarter_of(item: dict) -> str:
    y, m = item["hn"]["created_at"][:4], int(item["hn"]["created_at"][5:7])
    return f"{y}Q{(m - 1) // 3 + 1}"


def age_hours(item: dict, now: datetime) -> float:
    return (now - parse_iso(item["hn"]["created_at"])).total_seconds() / 3600


# ---------------------------------------------------------------- storage

def _month_path(month: str) -> Path:
    return data_dir() / "items" / f"{month}.jsonl.gz"


def list_months() -> list[str]:
    d = data_dir() / "items"
    return sorted(p.name.removesuffix(".jsonl.gz") for p in d.glob("*.jsonl.gz")) if d.exists() else []


def read_month(month: str) -> dict[int, dict]:
    p = _month_path(month)
    if not p.exists():
        return {}
    out: dict[int, dict] = {}
    with gzip.open(p, "rt", encoding="utf-8") as f:
        for line in f:
            if line.strip():
                it = json.loads(line)
                out[it["id"]] = it
    return out


def write_month(month: str, items: dict[int, dict]) -> None:
    p = _month_path(month)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    with gzip.open(tmp, "wt", encoding="utf-8", compresslevel=9) as f:
        for _id in sorted(items):
            f.write(json.dumps(items[_id], ensure_ascii=False, separators=(",", ":")) + "\n")
    tmp.replace(p)


def load_all(since: datetime | None = None) -> dict[int, dict]:
    """Every item, optionally only those posted at or after `since`. Reads only the months needed."""
    out: dict[int, dict] = {}
    first = since.strftime("%Y-%m") if since else ""
    for month in list_months():
        if month < first:
            continue
        for _id, it in read_month(month).items():
            if since is None or parse_iso(it["hn"]["created_at"]) >= since:
                out[_id] = it
    return out


class Store:
    """Collects changed items and writes back only the months that changed."""

    def __init__(self) -> None:
        self._months: dict[str, dict[int, dict]] = {}
        self._dirty: set[str] = set()

    def _month(self, month: str) -> dict[int, dict]:
        if month not in self._months:
            self._months[month] = read_month(month)
        return self._months[month]

    def get(self, item_id: int, month: str) -> dict | None:
        return self._month(month).get(item_id)

    def put(self, item: dict) -> None:
        m = month_of(item)
        self._month(m)[item["id"]] = item
        self._dirty.add(m)

    def touch(self, item: dict) -> None:
        self._dirty.add(month_of(item))

    def items(self, since: datetime | None = None) -> Iterator[dict]:
        """Load and yield all items (registering their months so touch() works)."""
        first = since.strftime("%Y-%m") if since else ""
        for month in list_months():
            if month < first:
                continue
            for it in self._month(month).values():
                if since is None or parse_iso(it["hn"]["created_at"]) >= since:
                    yield it

    def save(self) -> int:
        for m in sorted(self._dirty):
            write_month(m, self._months[m])
        n = len(self._dirty)
        self._dirty.clear()
        return n


def read_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]


def append_jsonl(path: Path, row: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")


# ---------------------------------------------------------------- http

def make_session():
    import requests

    cfg = load_config("pipeline")
    if "OWNER" in cfg["user_agent"]:
        import sys

        print("warning: replace OWNER in user_agent (config/pipeline.json) with your GitHub name "
              "so site owners can contact you", file=sys.stderr)
    s = requests.Session()
    s.headers["User-Agent"] = cfg["user_agent"]
    return s


def hn_url(item_id: int) -> str:
    return f"https://news.ycombinator.com/item?id={item_id}"


def strip_show_hn(title: str) -> str:
    for prefix in ("Show HN:", "Show HN –", "Show HN -", "Show HN"):
        if title.startswith(prefix):
            return title[len(prefix):].lstrip(" :–-")
    return title


def days_ago(now: datetime, n: int) -> datetime:
    return now - timedelta(days=n)


def chunks(seq: Iterable, n: int) -> Iterator[list]:
    buf: list = []
    for x in seq:
        buf.append(x)
        if len(buf) == n:
            yield buf
            buf = []
    if buf:
        yield buf
