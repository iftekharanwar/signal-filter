# signal-filter

A daily AI news digest pipeline. It ingests ~100 sources (RSS + scrapers + APIs), filters the noise with deterministic rules and a Gemini 2.5 Flash pass, and ships a MarkdownV2 summary to Telegram subscribers.

## How it works

- `probe.py` — pulls every RSS feed in `sources.yaml` into `raw/YYYY-MM-DD.jsonl`.
- `probe_scrape.py` — appends non-RSS sources (Anthropic, Meta AI, Reddit, HN comments, HF papers, DeepSeek) to the same file.
- `filter.py` — applies rules (age, dedup, per-source caps), LLM-scores against an editorial policy, and clusters near-duplicates into `digest/YYYY-MM-DD.jsonl`.
- `format_digest.py` — renders the jsonl into `digest/YYYY-MM-DD.md` grouped by age bucket, dedups against `sent.json`, and bumps `issue_counter.txt`.
- `bot.py --send` — splits the markdown under Telegram's 4096-char limit and posts to every chat in `subscribers.json`.

## Run locally

```
pip install -r requirements.txt
python probe.py && python probe_scrape.py && python filter.py && python format_digest.py
python bot.py --send --dry-run   # previews chunks without hitting Telegram
```

## Environment

| Variable | Used by | Purpose |
|---|---|---|
| `GOOGLE_API_KEY` | `filter.py` | Gemini 2.5 Flash scoring. Without it, falls back to a tier-based heuristic. |
| `TELEGRAM_BOT_TOKEN` | `bot.py` | Posts digest + handles `/start` /`/stop` in `--poll` mode. |

Put them in `.env` for local runs; set them as repo secrets for the GitHub Action.

## Subscribers

`subscribers.json` is a JSON array of Telegram chat IDs. Run `python bot.py --poll` to let users subscribe via `/start` and unsubscribe via `/stop`. The GitHub Action commits this file back to the repo so state persists.

## Adding sources

Edit `sources.yaml`. RSS feeds go under the matching section (`newsletters`, `lab_blogs`, `chinese_labs`, `academic_labs`, `subreddits`, `hackernews`, `arxiv`, `github_trending`). Non-RSS sources need a scraper in `probe_scrape.py`.

## Schedule

`.github/workflows/daily-digest.yml` runs the full pipeline at 05:00 UTC (07:00 Rome CET, 08:00 CEST) and commits state (`sent.json`, `issue_counter.txt`, `subscribers.json`) back to `main`.
