"""Fetch each project's landing page once, politely, and record what the page looks like.

The page section (status, title, description, dead/parked, readable) goes into the item. The visible
text, which is only used to classify, goes into cache/ and is never published.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from urllib.parse import urlparse
from urllib.robotparser import RobotFileParser

from . import common

UA_TOKEN = "SecondLook"
MAX_ATTEMPTS = 3
RETRY_AFTER = timedelta(hours=12)

PARKED = re.compile(
    r"(domain (name )?is for sale|buy this domain|this domain (may be|is|name is) for sale|"
    r"domain parking|parked (free|domain|by)|hugedomains|sedo\.com|account suspended|"
    r"welcome to nginx|apache2 (ubuntu )?default page|site can.t be reached)",
    re.I,
)


def cache_path(url: str):
    return common.cache_dir() / "pages" / (hashlib.sha1(url.encode()).hexdigest() + ".json")


def read_cached_text(url: str) -> dict | None:
    p = cache_path(url)
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


class Robots:
    """robots.txt checks, one fetch per host. Any failure to read robots.txt means allowed."""

    def __init__(self, session):
        self.session = session
        self._cache: dict[str, RobotFileParser | None] = {}
        self._lock = threading.Lock()

    def allowed(self, url: str) -> bool:
        u = urlparse(url)
        key = f"{u.scheme}://{u.netloc}"
        with self._lock:
            known = key in self._cache
        if not known:
            rp: RobotFileParser | None = None
            try:
                r = self.session.get(key + "/robots.txt", timeout=5)
                if r.status_code == 200:
                    rp = RobotFileParser()
                    rp.parse(r.text.splitlines())
            except Exception:
                rp = None
            with self._lock:
                self._cache[key] = rp
        rp = self._cache[key]
        return True if rp is None else rp.can_fetch(UA_TOKEN, url)


def _read_capped(resp, max_bytes: int) -> bytes:
    buf = bytearray()
    for chunk in resp.iter_content(65536):
        buf.extend(chunk)
        if len(buf) >= max_bytes:
            break
    return bytes(buf[:max_bytes])


def parse_html(html: str, text_chars: int) -> tuple[str | None, str | None, str]:
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, "lxml")
    title = soup.title.get_text(" ", strip=True) if soup.title else None
    desc = None
    for attrs in ({"name": "description"}, {"property": "og:description"}):
        tag = soup.find("meta", attrs=attrs)
        if tag and tag.get("content"):
            desc = tag["content"].strip()
            break
    for t in soup(["head", "script", "style", "noscript", "nav", "footer", "header", "svg", "form"]):
        t.decompose()
    text = " ".join(soup.get_text(" ").split())[:text_chars]
    return title, desc, text


def fetch_one(session, robots: Robots, url: str, cfg: dict, now: datetime, attempts: int) -> tuple[dict, str]:
    page = {
        "fetched_at": common.iso(now), "status": None, "final_url": None, "title": None,
        "description": None, "readable": False, "dead": False, "parked": False,
        "error": None, "attempts": attempts,
    }
    if not robots.allowed(url):
        page["error"] = "robots"
        return page, ""
    try:
        resp = session.get(url, timeout=cfg["page_timeout_s"], stream=True, allow_redirects=True)
    except Exception as e:  # noqa: BLE001 - any network failure is recorded, not raised
        name = type(e).__name__
        page["error"] = name
        page["dead"] = "Timeout" not in name
        return page, ""
    page["status"] = resp.status_code
    page["final_url"] = getattr(resp, "url", url)
    if resp.status_code in (404, 410) or resp.status_code >= 500:
        page["dead"] = True
        return page, ""
    ctype = (resp.headers.get("Content-Type") or "").lower()
    if resp.status_code != 200 or ("html" not in ctype and "text" not in ctype):
        return page, ""
    raw = _read_capped(resp, cfg["page_max_bytes"])
    html = raw.decode(resp.encoding or "utf-8", errors="replace")
    title, desc, text = parse_html(html, cfg["page_text_chars"])
    page.update(title=title, description=desc, readable=len(text) >= 200)
    if PARKED.search((title or "") + " " + text[:3000]):
        page.update(parked=True, dead=True)
    return page, text


def _needs_fetch(item: dict, now: datetime, force: bool) -> bool:
    if not item["hn"].get("url"):
        return False
    page = item.get("page")
    if page is None or force:
        return True
    if (page["dead"] or page["error"] in ("Timeout", "ConnectionError")) and page.get("attempts", 1) < MAX_ATTEMPTS:
        return now - common.parse_iso(page["fetched_at"]) >= RETRY_AFTER
    return False


def fetch_all(store: common.Store, session, now: datetime, ids: set[int] | None = None,
              limit: int | None = None, force: bool = False, dry_run: bool = False) -> dict:
    cfg = common.load_config("pipeline")
    targets = [it for it in store.items() if (ids is None or it["id"] in ids) and _needs_fetch(it, now, force)]
    targets.sort(key=lambda it: it["hn"]["created_at"], reverse=True)
    if limit:
        targets = targets[:limit]
    counts = {"targets": len(targets), "ok": 0, "dead": 0, "unreadable": 0, "errors": 0}
    if dry_run or not targets:
        return counts
    robots = Robots(session)
    (common.cache_dir() / "pages").mkdir(parents=True, exist_ok=True)

    def work(it: dict):
        prev = (it.get("page") or {}).get("attempts", 0)
        return it, fetch_one(session, robots, it["hn"]["url"], cfg, now, prev + 1)

    with ThreadPoolExecutor(max_workers=cfg["fetch_workers"]) as pool:
        for n, (it, (page, text)) in enumerate(pool.map(work, targets), 1):
            it["page"] = page
            store.touch(it)
            cache_path(it["hn"]["url"]).write_text(
                json.dumps({"title": page["title"], "description": page["description"], "text": text}),
                encoding="utf-8",
            )
            if page["dead"]:
                counts["dead"] += 1
            elif page["error"]:
                counts["errors"] += 1
            elif not page["readable"]:
                counts["unreadable"] += 1
            else:
                counts["ok"] += 1
            if n % 200 == 0:
                store.save()
    store.save()
    return counts


def main(argv: list[str] | None = None, session=None, now: datetime | None = None) -> dict:
    ap = argparse.ArgumentParser(prog="pipeline.fetch")
    ap.add_argument("--ids", nargs="*", type=int)
    ap.add_argument("--limit", type=int)
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)
    counts = fetch_all(common.Store(), session or common.make_session(), now or common.utcnow(),
                       set(args.ids) if args.ids else None, args.limit, args.force, args.dry_run)
    print(f"fetch: {counts}")
    return counts


if __name__ == "__main__":
    main()
