# Channel Comments Parser — Audience-Comment Analytics Dashboard

Turn a creator's YouTube comments into one shareable, AI-classified dashboard a client can read at
a glance. Static, zero-backend, file-first. v1 is YouTube-only and scraper-free.

**Client:** Основатели (`@osnovately`) — Russian-language founder/business interview podcast.
Live dashboard: https://osnovately-dashboard.vercel.app

This repository was split out of the original `osnovately-comments` pipeline so the Основатели
project is fully self-contained: its own client config (`clients/osnovately/`), its own deploy
workflows (`.github/workflows/*-osnovately.yml` → the `osnovately-dashboard` Vercel project), and a
copy of the shared collect/classify/build machinery.

## What it does

```
01_collect  →  02_classify  →  03_validate  →  04_build_data  →  dashboard/index.html  →  Vercel
  YouTube       Haiku 4.5        eval + kappa     DATA.json          D3 + Chart.js
  comments      structured       VADER + Gemini   schema-valid       static deliverable
  (pseudonym.)  outputs          cross-check
```

Plus `00_preflight.py` — a Stage-0 go/no-go: pull ~100 real comments, classify them, and decide
whether the corpus holds decision-grade signal before committing to the full build.

## Design principles (the constitution)

1. **Raw data is sacred and write-once.** `data/<slug>/raw/` is the system of record. Nothing
   downstream mutates it. Back it up to Drive, not git.
2. **Content-hash cache.** Every classification is keyed by `hash(comment + prompt_version +
   model_id)`. Re-runs are free; wiping the sandbox never costs the (paid) classification pass.
3. **Pseudonymous always.** Author identity is dropped at ingestion. We keep text, likes,
   timestamp, video_id, language — never the author name or channel.
4. **Observable end-to-end.** Every tool here is one Nastia + Claude can see through MCP: YouTube
   API, Anthropic, Gemini, Google Drive, Vercel, GitHub. No black-box scrapers, no hidden DB.
5. **Honest about non-determinism.** Figures reproduce to a tolerance, not the decimal. Headline
   numbers ship only above the kappa gate (see RUNBOOK).

## Layout

```
README.md  RUNBOOK.md  requirements.txt  .env.example
prompts/classify_v1.md            versioned taxonomy + system prompt (enum tags)
clients/coin-bureau/config.json   per-client params (channel, videos, display name)
scripts/00_preflight.py           Stage-0 go/no-go on ~100 comments
scripts/01_collect.py             YouTube Data API v3 -> raw (write-once, pseudonymised)
scripts/02_classify.py            cache-aware Haiku batch classification
scripts/03_validate.py            eval-scorer harness + kappa + VADER + Gemini cross-check
scripts/04_build_data.py          aggregate -> schema-valid DATA.json -> bake into dashboard
data/<slug>/raw|cache|derived     raw write-once; cache by hash; derived regenerable
validation/spotcheck.ipynb        confusion matrix, kappa, human-labelled sample
dashboard/index.html              single-file D3 + Chart.js viewer; reads DATA.json
```

## Quick start

```bash
cp .env.example .env          # fill YOUTUBE_API_KEY, ANTHROPIC_API_KEY, GEMINI_API_KEY
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
# edit clients/coin-bureau/config.json: add 1-2 recent video_ids
python scripts/00_preflight.py coin-bureau   # Stage-0 go/no-go
```

Full operating procedure (every stage, the kappa gate, adding a new client) lives in
[RUNBOOK.md](RUNBOOK.md).

## Status

Walking skeleton, Stage 0. See the build plan at
`~/.claude/plans/full-reverse-engineering-of-woolly-curry.md`.
