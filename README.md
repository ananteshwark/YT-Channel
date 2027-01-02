# The Why Ledger: content pipeline

A self-hosted pipeline for **The Why Ledger** (@TheWhyLedgerIn1), a money & economics explainer channel. It researches trending topics in the niche, writes fact-checked scripts from stored sources, takes your English voice-over, and assembles a 1080p video. Every step waits for your approval in Telegram.

**Public uploads require separate confirmation in Telegram.** Preview approval alone never uploads a file. Localization, Shorts, analytics and the dashboard are future work.

> Policy safety beats speed. The pipeline never auto-approves. If you don't answer within the deadline, the item expires and nothing happens.

## Your choices (saved in `config.yaml`)

| Q | Choice |
|---|---|
| 1 Niche | A: money & economics explainers (picked for you: highest RPM, evergreen, works with charts in any language) |
| 2 Languages | A: one channel; hi/es/de/fr audio tracks on every video and Short |
| 3 Brand | The Why Ledger, @TheWhyLedgerIn1 |
| 4 Voice | English recording or optional local Chatterbox Turbo with Telegram audio review |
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

## YouTube authorization and publication

Configure the Google Desktop OAuth client in local settings. Run `python -m pipeline.youtube_login` and choose the channel matching `brand.youtube_handle`. Only a matching Google grant is saved. Repeat if the testing grant expires.

After preview approval the worker checks the channel and sends a separate release card. Review the title, description, audience and disclosure. **Publish publicly** authorizes one immediate upload of the displayed release. **Hold** leaves the master local. Use `/release <video_id>` in Telegram to request a new card. A changed master, metadata or destination needs fresh approval. The upload includes the master and description credits. Custom thumbnail artwork and the SRT remain local.

If YouTube reports private visibility or the transfer outcome is uncertain, inspect YouTube Studio before retrying. Only a processed, public video on the matching channel is marked published.

On Windows run `./monitor-first.ps1 -VideoId <video_id>` in PowerShell with the worker and bot. It checks once per minute while this Windows session is active, restarts stopped processes, and exits after confirmed publication. Check `data/first-video-monitor.log` for status transitions. It never retries an interrupted upload automatically.

## Telegram progress

Keep both `python -m pipeline serve` and `python -m pipeline bot` running. The bot checks active jobs, model calls and new media files every four seconds. It sends progress to the configured Telegram chat, including automatic retry times and a reminder every 15 minutes while a stage is still running. Short steps can appear together in one update. The usual approval cards and failure alerts still apply.

The database stores the last delivered update per job so restarting the bot does not repeat it. If Telegram is temporarily unavailable, the bot retries with the latest state. Send `/status` for a summary anytime.

## Local language models

The default routes for ideas, scripts, fact-checking and translation use Ollama. Source discovery uses Wikipedia and optionally a configured SearXNG server. An Anthropic key is only needed if you select a Claude route or Claude web search. YouTube and Telegram still require their own credentials for their respective features.

On Windows, install and start Ollama, then run these commands in the repo folder to download the configured models.

```powershell
ollama pull qwen2.5:7b-instruct
ollama pull qwen3:14b
```

The host uses `OLLAMA_BASE_URL=http://localhost:11434` in `.env`. Docker Compose supplies `http://ollama:11434` to its containers. Change the model names under **Cost & providers** in the settings page if needed. Run `python -m pipeline setup` to check the configuration and model availability.

### Dedicated NVIDIA Ollama on Windows

For a Windows laptop with both integrated graphics and an NVIDIA GPU, set these two entries in the app's local `.env` and restart the worker.

```dotenv
OLLAMA_BASE_URL=http://127.0.0.1:11435
PIPELINE_NVIDIA_OLLAMA=1
```

On the first local model request the app starts a loopback-only Ollama server if needed. It selects CUDA device 0 and excludes ROCm and Vulkan in that process. The desktop Ollama service on port 11434 keeps its own configuration. Install Ollama on PATH and pull both models first. Check the processor column with `$env:OLLAMA_HOST='127.0.0.1:11435'` followed by `ollama ps` in a separate PowerShell window during generation.

Ollama replies stream into the app. Only a complete response goes to JSON validation. The default inactivity timeout is 3600 seconds and can be changed with `llm.local.read_timeout_seconds` in config.yaml.

## Local media processing

Install FFmpeg with ffprobe and drawtext, then run `python -m pip install -r requirements-gpu.txt` in the application environment. On Windows the worker loads the NVIDIA runtime libraries from that environment. Whisper large-v3 uses CUDA and float16 for captions. The first run downloads the model. Audio cleanup, mixing and AAC encoding run on the CPU.

With `assets.video_encoder: auto`, the worker tries one real 1080p NVENC frame before choosing H.264 encoding for shots, charts and previews. It falls back to libx264 if that probe fails. Set `h264_nvenc` to require hardware encoding or `libx264` to force software encoding. Restart the worker after changing this setting.

Pexels and Pixabay keys are optional. Openverse supplies licensed stills when available. If no usable result is found, the editor renders the scene's on-screen text.

## Optional English narration on Windows (RTX 5090)

Run `deploy/setup-chatterbox.ps1` from the repository root after creating the app's
Python 3.12 environment. This installs a separate CUDA runtime under `data/tts`
and downloads the English model under `data/chatterbox-turbo`. The CLI uses the
model's built-in voice with its watermark. Synthesis requires CUDA and runs offline.
Keep the bot and worker running. Once the English script is approved, use the
following commands **instead of** submitting a manual recording.

```powershell
.\.venv\Scripts\python.exe -m pipeline.stages.voice.chatterbox --video-id ID
# Check output/ID/en/chatterbox-vN/narration.mp3 and captions.en.srt first.
.\.venv\Scripts\python.exe -m pipeline.stages.voice.chatterbox --video-id ID --send
```

The first command caches scenes, normalizes the master and checks the transcript
with Whisper. Add `--redo 3 7 --take 2` to regenerate only scenes 3 and 7 with a
different seed. The second command requires a word match of at least 93%
overall and at least 80% similarity within each clip.
**Hold** pauses the video for another take. **Approve narration** queues only
the preview render and enables synthetic media disclosure. Preview and publication
each need separate approval. Expired requests can be restarted with `/revive ID`
followed by the send command.

## Quick start (NVIDIA GPU)

```bash
git clone https://github.com/ananteshwark/YT-Channel && cd YT-Channel
make setup            # venv, deps, .env from the template, DB, checks
make settings         # opens the settings page: paste your keys, press Test on each
make setup            # re-run: all ✔ means ready
make dry-run          # every stage on fixtures: no paid calls, nothing sent
make setup-docker     # build images and pull the local model (qwen2.5:7b-instruct)
make up               # worker + scheduler + Telegram bot + local LLM
make run-daily        # optional: get today's ideas now instead of waiting for 07:30
```

## Settings page

`make settings` starts a page on this machine for **every setting and key**, and prints its access link:

| Tab | What you set |
|---|---|
| API keys | every `.env` key with where to get it, a **Test** button, and **Find my chat ID** for Telegram |
| Your choices | Q1–Q11. Changing Q5, Q6 or Q7 also updates the cadence, length or budget it implies; conflicts are flagged |
| Channel & niche | name, handles, niche description and keywords, research regions per language |
| Schedule & cadence | timezone, research and publish times, approval timeout, videos per week, Shorts/Reels per day |
| Content format | length, speaking pace, hook timing, B-roll clip length, stock providers |
| Research & trends | source rules, credible domains, keywords, feeds, YouTube quota, scoring weights |
| Models & budget | Claude model and effort, spend cap and prices, embeddings, similarity threshold |
| Cost & providers | **free and low-cost options for every step**: live monthly cost estimate, one-click Zero cost / Hybrid / Best quality presets, model routing per task (Claude, local Qwen3, Gemini, Groq, OpenRouter, any OpenAI-compatible server), source discovery chain, B-roll providers, Phase 2 engines, and a table of every option with its licence |
| Voice & media | loudness, noise reduction, Whisper, music level |
| Advanced (YAML) | the whole `config.yaml`, including visual styles |
| Status & tests | missing keys, conflicts, spend, and one-click connection tests |

How it keeps your keys safe:
- Saved secrets are never sent back to the browser; you only see `set · ends …abcd`. Leave a box empty to keep the saved value.
- It listens on `127.0.0.1` only and needs the access link, which sets a cookie and then drops the token from the URL. Every save is CSRF-checked.
- To reach it from your laptop: `ssh -L 8787:127.0.0.1:8787 <the-box>`, then open the same link.
- Nothing is saved unless the whole config passes the hard-rule checks. Caps above 1 long-form / 2 Shorts a day, fewer than 5 sources, or a similarity limit above 0.85 are refused.
- `config.yaml` keeps its comments. Every save leaves a backup in `data/backups/`, and `.env` is written with owner-only permissions.
- Services read settings when they start, so apply changes with `make restart`.

In Docker, use `make settings-docker` instead. It runs the page as a service published on this machine's loopback address only.

## Every stage runs on its own

| Stage | Command | `--dry-run` does |
|---|---|---|
| Trend research | `python -m pipeline.stages.trends` | fixture signals, prints the ranked list, writes nothing |
| Approval bot | `python -m pipeline.stages.approval` | prints a sample ideas card |
| Research + script | `python -m pipeline.stages.script --video-id ID` | fixture sources and script, full fact-check path |
| Voice | `python -m pipeline.stages.voice --video-id ID [--file f]` | synthetic tone as the take, real cleaning and alignment |
| Edit | `python -m pipeline.stages.edit --video-id ID [--new-style]` | full render with placeholder B-roll |
| Similarity guard | `python -m pipeline.guards.similarity script.txt` | |

Other commands: `make settings` (settings page), `make settings-link` (print its link again), `make restart` (apply saved settings), `python -m pipeline status` (videos, queue, Claude spend, YouTube quota). Telegram: `/status` and `/revive <video_id>`.

## Layout

```
config.yaml              your choices + every tunable
pipeline/
  settings.py logs.py    config loading, secret-redacting logs
  keys.py choices.py     registry of every .env key; the Q1–Q11 questions, their effects and conflicts
  catalog.py             every free/low-cost tool and model: cost, licence, presets, monthly estimate
  settings_ui/           local settings page (store, connection checks, server, page)
  db.py jobqueue.py      SQLite/Postgres models, durable retrying job queue
  llm.py                 Claude (metered, monthly hard stop) + local Ollama
  youtube_api.py         read-only Data API client with a daily quota ledger
  guards/                policy rules, script similarity (rule 3)
  stages/trends/         signals (YouTube, Google Trends RSS, Reddit, news), outliers, scoring
  stages/approval/       approval state machine, Telegram cards, bot
  stages/script/         sources, writer, fact-checker, variation rotation
  stages/voice/          cleaning, Whisper, SRT, alignment
  stages/visuals/        stock (Pexels/Pixabay/Openverse), charts, kinetic text, shot list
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
- [docs/FREE_OPTIONS.md](docs/FREE_OPTIONS.md): free and low-cost alternatives for every step, and the presets
