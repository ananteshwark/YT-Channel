# Runbook

First stops for any problem: the Telegram ⚠️ alert, `make status`, `make logs`.
Jobs retry with exponential backoff (1, 2, 4… min, max 6 h, 4 attempts) before alerting you.

| Symptom | Likely cause | Fix |
|---|---|---|
| No ideas card at 07:30 | `pipeline` container down, or every idea was off-niche | `docker compose ps`; `make logs`; `make run-daily` to run it now |
| "YouTube read budget … reached" | daily read budget (`trends.youtube_daily_unit_budget`) used up | waits for midnight Pacific; lower `max_searches_per_day` (each search = 100 units) |
| "found N usable sources" alert | topic too niche or pages blocked fetching | pick another idea, or add credible domains to `research.credible_domains`; restart with `/revive <id>` |
| Script card has ⛔ and no Approve | a claim's quote wasn't found in its source, a sentence is unsupported, a policy flag, or similarity > 0.85 | ✏️ Edit with notes, or 🔁 Regenerate. Never bypass: the block is the policy guard. |
| "Claude month-to-date spend … hard stop" | `llm.claude_hard_stop_usd` reached | wait for the 1st, or raise the cap in config.yaml *if* your budget allows |
| "model declined" | Claude's safety system refused (rare in this niche) | rephrase the topic/angle; the server-side fallback already retried once |
| Local model errors / angles are plain headlines | Ollama not running or model not pulled | `docker compose up -d ollama`; `docker compose exec ollama ollama pull qwen2.5:7b-instruct` |
| "recording only matches X% of the approved script" | ad-libbed or wrong take | re-record following the teleprompter (every line was fact-checked) |
| Bot says it can't download (>20 MB) | Telegram bot download limit | copy the file to `inbox/<video_id>/en.wav`; picked up within 5 minutes |
| Whisper very slow / CUDA errors | GPU not visible in container | `docker compose run --rm pipeline nvidia-smi`; install NVIDIA Container Toolkit; check `voice.whisper_device` |
| Placeholder "STOCK: …" cards in the video | no Pexels/Pixabay key or no unused clip found | add keys; or choose 🎨 Re-render after editing the scene's query |
| No music in the mix | no `assets/music/manifest.yaml` or files missing | add licensed tracks to the manifest |
| Preview won't send | file > 49 MB (unusual: preview bitrate is capped) | open `output/<id>/en/preview.mp4` locally |
| Item expired | no answer before the deadline | `/revive <video_id>` in Telegram |
| Database locked (SQLite) | heavy concurrent use | move to Postgres: `docker compose --profile postgres up -d db`, set `DATABASE_URL` |

**Re-run one stage by hand:** see the stage table in README; each accepts `--video-id`.

**Inspect a failed job:**
```bash
sqlite3 data/pipeline.db "select id, kind, attempts, substr(last_error,1,300) from jobs where status='failed' order by id desc limit 5;"
# re-queue it:
sqlite3 data/pipeline.db "update jobs set status='queued', attempts=0, run_after=datetime('now') where id=<ID>;"
```

**Rotate a leaked key:** revoke it at the provider, update `.env`, `docker compose up -d --force-recreate`. Logs are redacted, but check `make logs` for anything that slipped through and report it as a bug.
