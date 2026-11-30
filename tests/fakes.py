"""Synthetic Show HN posts plus fake HTTP and Claude clients, so every stage runs offline.

Everything here is invented: project names, pages, points and scores. Hits copy the shape of the
Algolia response. Do not mistake any of it for real data.
"""
from __future__ import annotations

import json
import math
import random
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone

NOW = datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc)

# kind, domains, themes, flags, price, quality bias (0-4), description
ARCHETYPES = [
    ("toy", ["music-audio"], ["webaudio"], ["playable", "oss"], "free", 3, "a browser synth that teaches chord theory as you play"),
    ("tool", ["ai-ml"], ["llm", "local-models"], ["oss"], "free", 3, "runs a small language model on your laptop with one command"),
    ("tool", ["ai-ml"], ["llm"], ["wrapper", "signup"], "freemium", 0, "an AI assistant that drafts emails in your tone"),
    ("tool", ["ai-ml", "dev-tools"], ["agents", "llm"], ["oss"], "free", 2, "an agent that triages bug reports and proposes fixes"),
    ("app", ["ai-ml"], ["rag", "llm"], ["signup"], "freemium", 1, "chat with your documents and get answers with citations"),
    ("hardware", ["hardware-iot"], ["e-ink", "robotics"], ["oss"], "free", 4, "an open e-ink family calendar with build instructions"),
    ("library", ["dev-tools"], ["rust", "wasm"], ["oss"], "free", 3, "a small Rust library for parsing log files, built for WebAssembly"),
    ("game", ["games"], ["webgl", "creative-coding"], ["playable"], "free", 3, "a one-button puzzle game you can finish in ten minutes"),
    ("tool", ["productivity"], ["local-first", "privacy"], ["oss"], "free", 3, "a notes app that syncs without a server and keeps data on your devices"),
    ("dataset", ["data", "science"], ["open-data"], ["oss"], "free", 3, "a cleaned public dataset of weather station readings with a query page"),
    ("tool", ["dev-tools"], ["terminal", "developer-productivity"], ["oss"], "free", 2, "a terminal tool that shows git history as a readable timeline"),
    ("app", ["education"], ["learning-tools"], ["playable"], "free", 2, "interactive lessons that teach binary numbers with small puzzles"),
    ("tool", ["design"], ["browser-extension", "accessibility"], ["oss"], "free", 2, "a browser extension that checks colour contrast on any page"),
    ("app", ["finance"], [], ["waitlist"], "unknown", 0, "a new way to manage your money, join the waitlist"),
    ("tool", ["dev-tools"], ["self-hosted", "databases"], ["oss"], "free", 3, "a self-hosted dashboard for SQLite databases with a clean query editor"),
    ("writing", ["science"], [], [], "free", 2, "a long essay on how clocks were synchronised before radio"),
]
PREFIX = ["Chord", "Quill", "Lumen", "Pebble", "Tern", "Marrow", "Fable", "Cinder", "Gantry", "Wick", "Plover", "Sable"]
SUFFIX = ["well", "kit", "ly", "forge", "nest", "loop", "mark", "dock", "lab", "pad"]


@dataclass
class Project:
    id: int
    name: str
    url: str | None
    title: str
    created_at_i: int
    points: int
    comments: int
    truth: dict
    html: str = ""
    status: int = 200
    robots_blocked: bool = False
    story_text: str | None = None
    extra: dict = field(default_factory=dict)

    def hit(self) -> dict:
        return {
            "objectID": str(self.id), "title": self.title, "url": self.url, "author": "maker",
            "points": self.points, "num_comments": self.comments, "created_at_i": self.created_at_i,
            "created_at": datetime.fromtimestamp(self.created_at_i, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z"),
            "story_text": self.story_text, "_tags": ["story", "show_hn"],
        }


def _page(name: str, desc: str, readable: bool = True) -> str:
    body = f"<h1>{name}</h1><p>{desc.capitalize()}.</p>"
    if readable:
        body += "".join(f"<p>{name} is {desc}. It is documented, tested and small enough to read in an evening.</p>" for _ in range(4))
    return f'<html><head><title>{name}</title><meta name="description" content="{desc}"></head><body>{body}</body></html>'


def _blurb(name: str, desc: str) -> str:
    return f"{name} is {desc}, for people who want something small to try straight away."


def make_projects(n: int = 60, seed: int = 3, days: int = 20, now: datetime = NOW) -> list[Project]:
    rnd = random.Random(seed)
    out: list[Project] = []
    for i in range(n):
        kind, doms, themes, flags, price, bias, desc = ARCHETYPES[i % len(ARCHETYPES)]
        name = rnd.choice(PREFIX) + rnd.choice(SUFFIX) + str(i)
        age_s = int(rnd.uniform(0.2, days) * 86400)
        points = max(1, int(math.exp(rnd.gauss(2.2, 1.4))))
        comments = int(points * rnd.uniform(0.1, 0.8))
        q = [min(5, max(1, round(bias + rnd.gauss(0.6, 0.8)))) for _ in range(4)]
        truth = {
            "kind": kind, "domains": doms, "themes": themes, "theme_candidates": [], "price": price,
            "flags": flags, "blurb": _blurb(name, desc),
            "novelty": q[0], "craft": q[1], "substance": q[2], "delight": q[3],
        }
        url = f"https://{name.lower()}.example/"
        out.append(Project(
            id=46_000_000 + i, name=name, url=url, title=f"Show HN: {name} – {desc}",
            created_at_i=int(now.timestamp()) - age_s, points=points, comments=comments,
            truth=truth, html=_page(name, desc),
        ))
    # special cases the tests rely on
    out[1].status = 404                                       # a dead link
    out[2].html = _page(out[2].name, "domain is for sale. Buy this domain", readable=False)  # parked
    out[3].robots_blocked = True                              # robots.txt disallows everything
    out[4].url, out[4].story_text = None, "<p>I built this over a few months &amp; would love feedback.</p>"  # text-only post
    out[4].html = ""
    dup = out[5]
    twin = Project(id=dup.id + 10_000, name=dup.name, url=dup.url, title=dup.title,
                   created_at_i=dup.created_at_i + 3600, points=1, comments=0, truth=dup.truth, html=dup.html)
    out.append(twin)                                          # the same URL posted twice
    out[6].html = _page(out[6].name, "an app", readable=False)  # a page that needs JavaScript
    return out


# ------------------------------------------------------------------ HTTP

class FakeResp:
    def __init__(self, status: int = 200, text: str = "", json_data=None, ctype: str = "text/html; charset=utf-8", url: str = ""):
        self.status_code = status
        self.text = text
        self._json = json_data
        self.headers = {"Content-Type": ctype}
        self.encoding = "utf-8"
        self.url = url

    def iter_content(self, n: int):
        raw = self.text.encode("utf-8")
        for i in range(0, len(raw), n):
            yield raw[i:i + n]

    def json(self):
        return self._json

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


class FakeSession:
    """Answers Algolia queries, robots.txt and project pages from a list of Projects."""

    def __init__(self, projects: list[Project]):
        self.projects = projects
        self.calls: list[str] = []
        self.by_url = {p.url: p for p in projects if p.url}
        self.algolia_pages = 0

    def get(self, url: str, params=None, timeout=None, stream=False, allow_redirects=True, headers=None):
        self.calls.append(url)
        if url.startswith("https://hn.algolia.com/"):
            return self._algolia(params)
        if url.endswith("/robots.txt"):
            host = url.removesuffix("/robots.txt") + "/"
            blocked = any(p.robots_blocked and p.url == host for p in self.projects)
            return FakeResp(200, "User-agent: *\nDisallow: /", ctype="text/plain") if blocked else FakeResp(404)
        p = self.by_url.get(url)
        if p is None:
            return FakeResp(404, url=url)
        return FakeResp(p.status, p.html, url=url)

    def _algolia(self, params: dict) -> FakeResp:
        lo, hi = (int(x) for x in re.findall(r"created_at_i(?:>=|<)(\d+)", params["numericFilters"]))
        hits = sorted((p for p in self.projects if lo <= p.created_at_i < hi), key=lambda p: -p.created_at_i)
        per, page = params["hitsPerPage"], params["page"]
        self.algolia_pages += 1
        return FakeResp(200, json_data={
            "nbHits": len(hits), "nbPages": max(1, math.ceil(len(hits) / per)), "page": page,
            "hits": [p.hit() for p in hits[page * per:(page + 1) * per]],
        })


# ------------------------------------------------------------------ Claude

class FakeClient:
    """Stands in for the Anthropic API: answers from each project's hidden truth."""

    def __init__(self, projects: list[Project], bad_once: set[str] | None = None, always_bad: set[str] | None = None,
                 usage: tuple[int, int] = (900, 120)):
        self.by_title = {p.title: p for p in projects}
        self.bad_once, self.always_bad = bad_once or set(), always_bad or set()
        self.usage = {"input_tokens": usage[0], "output_tokens": usage[1]}
        self.calls = 0
        self.seen: dict[str, int] = {}
        self.last_user = ""

    def message(self, *, model, system, user, tool, max_tokens=700):
        self.calls += 1
        self.last_user = user
        title = re.search(r"^Title: (.+)$", user, re.M).group(1)
        n = self.seen[title] = self.seen.get(title, 0) + 1
        rec = dict(self.by_title[title].truth)
        if title in self.always_bad or (title in self.bad_once and n == 1):
            rec["blurb"] = "Too short."
        return rec, dict(self.usage)
