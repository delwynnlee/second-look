# Second Look: a Show HN discovery engine

Second Look collects Show HN posts, tags what each project is, and ranks posts on merit instead
of upvotes. About 150 Show HN posts arrive per day (1,027 in the week to 28 Nov 2026), and most
never reach the front page. The point is to surface the good ones that got missed.

The owner is a single user on iPhone. Build it as a personal tool: no server, no accounts, no
secrets in the client.

## Status

The code for every stage, the site, the tests and the nightly workflow is written. All of it was
verified offline: `pytest` passes against synthetic posts with fake HTTP and Claude clients, and the
site was checked in a headless browser at 390px in light and dark mode. **Nothing has been run
against the real Algolia API or the real Claude API yet**, because the workspace it was built in
could reach neither. The next step is the M0 spike below, run from a machine with network access and
`ANTHROPIC_API_KEY`. Expect to fix small surprises in real responses (Algolia fields, odd pages).
The `user_agent` in `config/pipeline.json` already names the repo (`delwynnlee/second-look`).

## How to work in this repo

- Build in milestones. Finish and verify one before you start the next. Don't skip M0.
- Build only what this file describes. Everything under "Not now" waits until the owner asks.
- Stages communicate only through the data files below. Each stage writes only its own section
  of an item.
- Keep it simple: Python 3.12 with few dependencies for the pipeline; plain HTML, CSS and ES
  modules for the site, with no framework and no build step. Explain any new dependency in the
  commit message.
- Every stage is a command-line tool that can be re-run safely and resumes where it stopped:
  `python -m pipeline.<stage> [--since DATE] [--until DATE] [--ids ...] [--dry-run]`.
- Tests run offline against the invented posts and the fake HTTP and Claude clients in
  `tests/fakes.py`. Never hit the network in tests.
- Before calling something done: run `pytest`, run `python -m tests.demo` (builds `site/data` from
  invented posts), and check the site in a headless browser at 390px wide, in light and dark mode.
- The only secret is `ANTHROPIC_API_KEY`, read from the environment. Never commit it.
- Ask the owner before you change the schema, domains, themes or weights, harvest further back
  than 6 months, or run anything estimated to cost more than US$5.

## Repo layout

```
CLAUDE.md
pipeline/
  common.py     paths, config, item storage, HTTP session
  harvest.py    Algolia -> data/items
  fetch.py      landing page -> cache/, page section
  classify.py   Claude: tags, themes, flags, blurb, quality
  rank.py       gem score, duplicates, underdogs
  publish.py    data/ -> site/data/
  run.py        nightly run with a cost guard and rollback
  calibrate.py  label sheet and the underdog pass mark (M1)
config/         domains.json, themes.json, weights.json, pipeline.json
prompts/        classify.md, quality_anchors.jsonl
data/           committed: items/YYYY-MM.jsonl.gz, runs.jsonl, labels.csv
cache/          gitignored: fetched pages and raw API responses
site/           index.html, js/, css/ (site/data/ is generated and gitignored)
tests/          pytest, fakes.py (invented posts, fake clients), demo.py
docs/m0.md      the M0 report, filled in after the spike
.github/workflows/nightly.yml
```

## Data contract

One record per HN item, keyed by `id`, in `data/items/YYYY-MM.jsonl.gz` by posting month. A field
a stage has nothing for is `null`.

```json
{
  "id": 46012345,
  "hn":      {"title": "...", "url": "...", "domain": "...", "by": "...",
              "created_at": "2026-11-28T09:14:00Z", "points": 4, "comments": 2, "text": "..."},
  "page":    {"fetched_at": "...", "status": 200, "final_url": "...", "title": "...",
              "description": "...", "readable": true, "dead": false, "parked": false,
              "error": null, "attempts": 1},
  "tags":    {"kind": "toy", "domains": ["music-audio"], "themes": ["webaudio"],
              "price": "free", "flags": ["oss", "playable"], "blurb": "..."},
  "quality": {"novelty": 4, "craft": 4, "substance": 5, "delight": 4, "prompt_v": 1},
  "score":   {"Q": 0.81, "E": 0.52, "gem": 89, "underdog": true, "theme_underdog": ["webaudio"],
              "duplicate": false, "scored_at": "..."}
}
```

A post that fails validation twice gets `tags: {"needs_review": true, "errors": [...]}`. Rank and
publish skip it until `python -m pipeline.classify --retry` fixes it. The `dead` flag is not in
`tags`: it comes from `page.dead`, and rank treats it as a flag.

- **`kind`** (one): tool, library, app, game, toy, hardware, dataset, writing, other.
- **`domains`** (1 or 2, from `config/domains.json`): dev-tools, ai-ml, data, design, music-audio,
  games, education, productivity, finance, health-fitness, home-family, science, hardware-iot,
  security, writing-publishing, social, maps-travel.
- **`themes`** (0 to 3, from `config/themes.json`): finer topics that cut across domains, such as
  `llm`, `agents`, `rag`, `local-models`, `image-gen`, `wasm`, `rust`, `terminal`, `self-hosted`,
  `local-first`, `privacy`, `retro-computing`. Start with about 30. Each has an `id`, a `label`
  and `aliases` ("GPT", "chatbot" → `llm`). Tag a theme only when the project is about it, not when
  it merely mentions it. The list changes only when the owner edits it.
- **`flags`**: oss, playable (works in the browser), signup (needed to try it), wrapper (a thin AI
  wrapper), waitlist (nothing to use yet), dead (broken or parked link).
- **`price`**: free, freemium, paid, unknown.

Never publish fetched page text. The site shows only Second Look's own blurb, the tags and the
numbers, and links to the project and the HN thread.

## Pipeline

**Harvest.** Use `https://hn.algolia.com/api/v1/search_by_date?tags=story,show_hn` with
`numericFilters=created_at_i>X,created_at_i<Y`, one day per request because Algolia stops paging
at about 1,000 hits (a day that still reports more is split in half). Pause 0.2 s between
requests. Each run starts 3 days before the newest post it holds, and Algolia returns current
points and comments, so that refreshes recent posts without a second API.

**Fetch.** Fetch each URL once and cache it by URL. Respect robots.txt, use a 10 s timeout and a
1 MB cap, and send a User-Agent that names the project and gives a contact URL. Keep the title,
meta description and up to 4,000 characters of visible text, in `cache/` only. A page that needs
JavaScript to show content is `readable: false`. A 4xx or 5xx response or a parked page sets the
`dead` flag. GitHub links are fetched as ordinary pages, so the README text comes with them.

**Classify.** Use the Claude API; the model is set in `config/pipeline.json` (default
`claude-haiku-5-5`). One call per item returns `tags` and `quality` as JSON. Validate it against the
schema, retry once, then mark the item `needs_review`. The prompt includes the domain and theme
lists with their aliases.
- **Blurb:** 12 to 28 words in the model's own words, saying what the project is and who it's for,
  based only on the fetched text. If the page is unreadable, describe only what the title makes
  clear. Never invent features, numbers or names. No quotations, no exclamation marks.
- **Quality:** novelty, craft, substance (something usable today) and delight, each scored 1 to 5.
  `prompts/quality_anchors.jsonl` holds two anchor examples per score level. Bump `prompt_v`
  whenever the prompt changes.

## Gem score

```
Q    = (novelty + craft + substance + delight − 4) / 16
E    = 0.5 + (p − 0.5) × n / (n + 10)      p = points percentile in the quarter, n = points + comments
gem  = min(100, round(100 × (0.65·Q + 0.35·E) × multipliers))
```

Until a post is 6 hours old, E is missing and gem uses Q alone. E is pulled toward 0.5 when there's
little data, so three votes can't make or break a post.

| Flag | Multiplier |
|---|---|
| oss, playable, or kind = hardware | ×1.10 each, at most ×1.20 together |
| signup | ×0.90 |
| wrapper | ×0.75 |
| waitlist | ×0.30 |
| dead | ×0.20 |

If the same URL was posted more than once, keep only the higher-scoring item.

**Underdog:** gem in the top 20% of its quarter, and points in the bottom 75% of its quarter
(`underdog_points_pct` in `config/weights.json`). Each theme also gets its own underdogs, using the
same test among that theme's posts, so a good `llm` post isn't buried among hundreds of similar ones.

**Rescore.** Scores are recomputed every run until a post is 72 hours old, then frozen
(`--all` forces a full rescore). Duplicates and underdogs are re-evaluated every run, because they
depend on the other posts in the quarter. All weights live in `config/weights.json`.

**Calibration (M1).** `python -m pipeline.calibrate sample` writes 100 random scored posts to
`data/labels.csv`; the owner fills the `label` column with gem, fine or skip. `python -m
pipeline.calibrate check` reports how many of the top 10 labelled underdogs are gems. The pass mark
is at least 7. If it fails, change either the weights or the quality anchors, not both at once.

## Site

One page, mobile-first (390px), in light and dark mode, with tap targets of at least 44px and colour
never the only signal.
- **Feeds:** Today's unsung (underdogs under 48 hours old, sorted by gem) and Playable now (playable,
  no sign-up).
- **Browse:** filter by kind, domain, theme and flags. When a theme is selected, its own underdogs
  come first.
- **Search:** a plain text filter over title, blurb and themes in the loaded index.
- **Card:** blurb, kind, themes, flags, gem, points, comments, age, and links to the HN thread and
  the project.

`publish.py` writes `site/data/index.json` (compact rows for the last 6 months, under 1 MB gzipped)
and `site/data/feeds.json`.

## Milestones

| | Goal | Done when |
|---|---|---|
| M0 Spike | Harvest 30 days, classify a random 200, lock the domains and themes, and write `docs/m0.md` with the counts and cost per item | 95% of the 200 fit the domains without `other`; the owner agrees with the themes on at least 80% |
| M1 Catalogue | The last 6 months through every stage, the gem score, and the site | "Local LLM tools" and "browser games, no sign-up" can each be found in two taps; the calibration pass mark is met |
| M2 Nightly | `nightly.yml` runs every stage, commits `data/` and deploys Pages with `actions/deploy-pages` | 7 nights in a row run without anyone touching them; cost is logged per run |

## Operations

The nightly cron runs at 18:47 UTC (02:47 Singapore time), in this order: harvest → fetch →
classify → rank → publish → commit `data/` → deploy. `max_run_usd` in `config/pipeline.json`
(default 1.00, overridden by the `MAX_RUN_USD` environment variable) caps classification: the stage
estimates each batch before sending it and stops cleanly at the cap, and the posts left over are
classified on the next run, newest first. At Haiku 5.5 prices (US$0.10 / US$0.50 per million tokens)
a post costs roughly US$0.0003 to US$0.0005, so about 27,000 posts (6 months) cost around US$12 in
total. That is over the US$5 approval line, so ask the owner before raising `window_days` to 180.
Each run appends to `data/runs.jsonl` (items, cost, errors, duration). A failed stage stops the
run and puts `data/items` back exactly as it was.

## Not now

These were cut to keep the first version small. Don't build them unless the owner asks:
- Backfilling the archive beyond 6 months.
- Liveness re-checks, GitHub repo stats, maker replies, and the longevity and maker signals.
- Embeddings and "More like this".
- Automatic theme discovery, and a Themes page with trends.
- Saves, hides, and a learned For you feed.
- Ask mode, and any server component.
