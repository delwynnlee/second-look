# Second Look

A personal discovery engine for Show HN. It collects Show HN posts, fetches each project's page,
asks Claude what it is (kind, domains, themes, a short blurb, and a quality rubric), scores each post
on merit instead of upvotes, and publishes a small static site that surfaces the good posts that few
people voted for.

`CLAUDE.md` is the full spec (data format, gem score, milestones). This file is just how to run it.

## Set up

```
pip install -r requirements-dev.txt
python -m pytest -q              # offline; uses invented posts and fake clients
python -m tests.demo             # builds site/data from invented posts
python -m http.server --directory site 8000   # then open http://localhost:8000
```

Before the first real run:

1. `export ANTHROPIC_API_KEY=...` (locally), or add it as a repository secret (for the nightly job).

## M0: the spike (30 days, 200 posts)

```
python -m pipeline.harvest                 # last 30 days (config: window_days)
python -m pipeline.fetch
python -m pipeline.classify --sample --limit 200 --dry-run   # cost estimate
python -m pipeline.classify --sample --limit 200             # prints the summary: cost per item, kinds, themes, no_theme
python -m pipeline.rank
python -m pipeline.publish
```

Fill in `docs/m0.md` with the numbers it prints. M0 passes when 95% of the 200 fit the domains
without `other`, and you agree with the themes on at least 80%.

## Commands

| Stage | Command | Notes |
|---|---|---|
| Harvest | `python -m pipeline.harvest [--since D] [--until D] [--dry-run]` | Resumes from the newest post held, minus 3 days |
| Fetch | `python -m pipeline.fetch [--ids ...] [--limit N] [--force]` | One fetch per URL; dead pages are retried up to 3 times |
| Classify | `python -m pipeline.classify [--limit N] [--sample] [--retry] [--budget USD] [--dry-run]` | Stops at the spending cap |
| Rank | `python -m pipeline.rank [--all]` | Scores freeze after 72 hours |
| Publish | `python -m pipeline.publish` | Writes `site/data/` |
| Everything | `python -m pipeline.run` | What the nightly job runs; rolls back on failure |
| Calibrate | `python -m pipeline.calibrate sample` then `check` | M1 pass mark |

## Nightly job and hosting

`.github/workflows/nightly.yml` runs every night at 02:47 Singapore time: tests, the pipeline,
commit `data/`, deploy `site/` to GitHub Pages. To turn it on:

1. Push this repo to GitHub.
2. Settings → Pages → Source: GitHub Actions.
2. Settings → Secrets and variables → Actions → add `ANTHROPIC_API_KEY`.
4. Actions → nightly → Run workflow (optionally with a spending cap).

Classification is capped at `max_run_usd` per run (US$1 by default). A first harvest of 30 days is
about 4,500 posts, which is roughly US$2 at Haiku 5.5 prices and takes a few nights at the cap.
Going to 6 months (`window_days: 180`) is roughly US$12 in total: decide that deliberately.

## Layout

```
pipeline/   harvest, fetch, classify, rank, publish, run, calibrate
config/     domains, themes, weights, pipeline settings
prompts/    the classification prompt and its quality anchors
data/       committed state (items/YYYY-MM.jsonl.gz, runs.jsonl)
site/       static viewer (index.html, js/, css/); site/data/ is generated
tests/      pytest, plus invented posts and fake clients
```
