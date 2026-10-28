# The Why Ledger: content pipeline

A self-hosted pipeline for **The Why Ledger** (@TheWhyLedgerIn), a money & economics explainer channel. It researches trending topics in the niche, writes fact-checked scripts from stored sources, takes your English voice-over, and assembles a 1080p video. Every step waits for your approval in Telegram.

**Phase 1 (this release) does not publish anything.** It ends with a local preview for you to approve. Publishing, localization, Shorts, analytics and the dashboard come in Phases 2 and 3.

> Policy safety beats speed. The pipeline never auto-approves. If you don't answer within the deadline, the item expires and nothing happens.

## Your choices (saved in `config.yaml`)

| Q | Choice |
|---|---|
| 1 Niche | A: money & economics explainers (picked for you: highest RPM, evergreen, works with charts in any language) |
| 2 Languages | A: one channel; hi/es/de/fr audio tracks on every video and Short |
| 3 Brand | The Why Ledger, @TheWhyLedgerIn |
| 4 Voice | C: you record English; native voice actors for the other four languages |
| 5 Cadence | A: 3 long-form a week, plus 1 Short and 1 Reel a day |
| 6 Length | A: 8–12 minutes |
| 7 Budget | A: under USD 25 a month |
| 8 Approvals | A: Telegram |
| 9 Translation review | B: automated checks only |
| 10 Dubs | A: dub files uploaded as audio tracks |
| 11 Instagram | A: the Reel is sent to your phone and you post it with Meta AI translation on |
| Regions | One per language: en: US/GB/IN, hi: IN, es: MX/ES/US, de: DE/AT, fr: FR/CA |

⚠️ **Q4=C conflicts with Q7=A.** See [docs/DECISIONS.md](docs/DECISIONS.md). Phase 2 is blocked until you resolve it; Phase 1 is unaffected.

## Daily flow

```
07:30  trend research ─► Telegram: top 10 ideas ─► you tap one
       sources (5+, credible domains only) ─► script ─► fact-check + policy review ─► similarity guard
       Telegram: script card (Approve / Edit / Regenerate / Reject; Approve hidden while anything blocks)
       Telegram: teleprompter ─► you record English, reply with the file (or drop it in inbox/<id>/en.wav)
       clean audio to -14 LUFS ─► Whisper captions ─► align scenes ─► shots ─► 1080p master
       Telegram: preview + 5 titles + 3 thumbnail concepts ─► you pick and approve
```

## Quick start (on the 3090 box)

```bash
git clone https://github.com/ananteshwark/YT-Channel && cd YT-Channel
make setup            # venv, deps, .env from the template, DB, checks
# fill in .env (docs/ACCOUNTS.md says where each key comes from), then:
make setup            # re-run: all ✔ means ready
make dry-run          # every stage on fixtures: no paid calls, nothing sent
make setup-docker     # build images and pull the local model (qwen2.5:7b-instruct)
make up               # worker + scheduler + Telegram bot + local LLM
make run-daily        # optional: get today's ideas now instead of waiting for 07:30
```

**Getting `TELEGRAM_CHAT_ID`:** create the bot with @BotFather, send it `/start` from your phone, then open `https://api.telegram.org/bot<TOKEN>/getUpdates` in a browser and copy `message.chat.id`. The bot ignores every other chat.

## Every stage runs on its own

| Stage | Command | `--dry-run` does |
|---|---|---|
| Trend research | `python -m pipeline.stages.trends` | fixture signals, prints the ranked list, writes nothing |
| Approval bot | `python -m pipeline.stages.approval` | prints a sample ideas card |
| Research + script | `python -m pipeline.stages.script --video-id ID` | fixture sources and script, full fact-check path |
| Voice | `python -m pipeline.stages.voice --video-id ID [--file f]` | synthetic tone as the take, real cleaning and alignment |
| Edit | `python -m pipeline.stages.edit --video-id ID [--new-style]` | full render with placeholder B-roll |
| Similarity guard | `python -m pipeline.guards.similarity script.txt` | |

Other commands: `python -m pipeline status` (videos, queue, Claude spend, YouTube quota). Telegram: `/status` and `/revive <video_id>`.

## Layout

```
config.yaml              your choices + every tunable
pipeline/
  settings.py logs.py    config loading, secret-redacting logs
  db.py jobqueue.py      SQLite/Postgres models, durable retrying job queue
  llm.py                 Claude (metered, monthly hard stop) + local Ollama
  youtube_api.py         read-only Data API client with a daily quota ledger
  guards/                policy rules, script similarity (rule 3)
  stages/trends/         signals (YouTube, Google Trends RSS, Reddit, news), outliers, scoring
  stages/approval/       approval state machine, Telegram cards, bot
  stages/script/         sources, writer, fact-checker, variation rotation
  stages/voice/          cleaning, Whisper, SRT, alignment
  stages/visuals/        stock (Pexels/Pixabay), charts, kinetic text, shot list
  stages/edit/           assembly, music mix, master + preview
  orchestrator.py        worker + APScheduler
output/<video_id>/en/    script.vN.json, claims.vN.json, voice.wav, captions.en.srt, master.mp4, preview.mp4, licenses.json
output/<video_id>/research/  S1.txt … the stored sources
```

## How the hard rules are enforced

| Rule | Where |
|---|---|
| 1 One niche | `guards/policy.niche_fit`: keyword + embedding gate on every idea; local LLM double-checks |
| 2 Research + human approval | ≥5 sources from ≥3 credible domains; every claim carries a verbatim quote that's checked in code; every stage waits on an Approval row |
| 3 Variation + similarity | structure/intro/pacing/style rotation; cosine > 0.85 against the last 30 same-language scripts blocks approval |
| 4 Licensed assets only | Pexels/Pixabay API clips logged with licence; music only from `assets/music/manifest.yaml`; visual-query blocklist |
| 5 No deepfakes / advice | fact-checker policy pass + regex rules for advice, medical claims, synthetic people |
| 6 Disclosure + not for kids | `made_for_kids: false` enforced in config; `uses_synthetic_media` tracked per video for Phase 2 upload |
| 7 Accurate titles | fact-checker grades each title and thumbnail against the script; clickbait rules |
| 8 Cadence cap | config validation refuses caps above 1 long-form / 2 Shorts per day (enforced at publish in Phase 2) |
| 9 Quotas | YouTube read budget ledger; no browser automation anywhere |
| 10 Secrets | `.env` only; log filter redacts registered secrets and token shapes |

## Docs

- [docs/ACCOUNTS.md](docs/ACCOUNTS.md): every account, key and approval, by phase
- [docs/MANUAL_CHECKLIST.md](docs/MANUAL_CHECKLIST.md): the one-page list of what only you can do
- [docs/RUNBOOK.md](docs/RUNBOOK.md): what to do when something fails
- [docs/DECISIONS.md](docs/DECISIONS.md): open decisions and assumptions
- [docs/COSTS.md](docs/COSTS.md): where the monthly budget goes
