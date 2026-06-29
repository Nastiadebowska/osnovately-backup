# RUNBOOK — operating the comment-analytics pipeline

Written for a non-engineer operator (Nastia) + Claude Code. Each stage is one numbered script you
run from the project root with a client slug. Stages are idempotent: safe to re-run.

## 0. One-time setup

```bash
cp .env.example .env                       # fill the 3 API keys
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
```

Keys (all free tiers are enough for the pre-flight):
- `YOUTUBE_API_KEY` — Google Cloud console, enable "YouTube Data API v3", make an API key.
- `ANTHROPIC_API_KEY` — console.anthropic.com.
- `GEMINI_API_KEY` — aistudio.google.com/apikey (validation cross-check only).

## 1. Stage-0 pre-flight (go / no-go)  ← we are here

Goal: decide if the corpus holds decision-grade signal BEFORE the full build, finalize the
taxonomy, and pick the hero chart from real data.

```bash
# 1. put 1-2 recent CB video_ids in clients/coin-bureau/config.json
python scripts/00_preflight.py coin-bureau
```

It collects ~100 comments, classifies them, and prints a summary: sentiment split, tag
distribution, the highest-priority comments, and any `other` notes (= missing taxonomy slots).

**Go/no-go question:** does the classified sample surface something non-obvious and
decision-relevant? If yes → continue to Stage 1. If no → fix the taxonomy in
`prompts/classify_v1.md` (bump to `_v2`) and re-run, or stop and rethink. Do NOT proceed to the
full build on a sample that only confirms what CB already knows.

## 2. Collect (full corpus)

```bash
python scripts/01_collect.py coin-bureau
```
- Writes `data/coin-bureau/raw/<video_id>.json`, write-once (refuses to overwrite).
- Drops author identity at ingestion. Verify: `raw` rows == Σ per-video counts; no author fields.

## 3. Classify

```bash
python scripts/02_classify.py coin-bureau
```
- Hashes each comment → skips if cached → batches the rest to Anthropic (Haiku 4.5).
- Re-run is a no-op if nothing changed (idempotency). Spot-read 10 labels by eye.
- Cost logged per run. ~$22.50 / 20K comments. Stop if a run logs > $30.

## 4. Validate (the gate)

```bash
python scripts/03_validate.py coin-bureau
```
- Runs the eval-scorer harness (golden / edge / adversarial), VADER baseline, Gemini cross-check,
  and Cohen's kappa per tag/sentiment against the human-labelled sample in `validation/`.
- **Kappa gate:** no headline figure ships below **kappa 0.6**. Headline target ≥ 0.7. Anything
  below 0.6 is flagged in the report and must NOT appear as a headline number on the dashboard.
- **Adversarial gate:** an injection comment must not steer its own label. If any adversarial case
  flips, fix the prompt before shipping.

## 5. Build data + dashboard

```bash
python scripts/04_build_data.py coin-bureau
```
- Aggregates to the dashboard schema → `data/coin-bureau/derived/DATA.json` → bakes into
  `dashboard/index.html`. Validate `DATA.json` against the documented schema; counts trace to raw.

## 6. Deploy

Deploy `dashboard/index.html` to Vercel (via MCP). Preview URL for review; single self-contained
file for the client deliverable.

---

## Adding a new client

1. `clients/<slug>/config.json` (copy coin-bureau's).
2. `mkdir -p data/<slug>/{raw,cache,derived}`.
3. Run stages 1→6 with the new slug. Same scripts, same dashboard shell.

## Troubleshooting

- **YouTube 403 quota** — 10k units/day; `commentThreads.list` is 1 unit/call (100 comments).
  Wait for the daily reset or use a second key.
- **Comments disabled on a video** — API returns an error; that video is skipped, logged.
- **Re-run cost not zero** — the cache key changed: you bumped `prompt_version` or `model_id`.
  That's correct behaviour (stale labels invalidated), just not free.
