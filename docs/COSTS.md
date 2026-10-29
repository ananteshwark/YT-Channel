# Monthly cost (Q7=A: under USD 25)

This is the default setup (Claude writes and fact-checks). **Every step can run free instead**: see
[FREE_OPTIONS.md](FREE_OPTIONS.md), or apply the "Zero cost" or "Hybrid" preset on the settings page
(**Cost & providers**). That tab also shows a live estimate for whatever you've chosen.

| Item | Estimate | Notes |
|---|---|---|
| Claude: source search (≤6 web searches + reading results) | ~$0.15–0.25 / video | searches cost $10 per 1,000 |
| Claude: script (sources ~50k tokens in, ~12k out incl. thinking) | ~$0.40–0.50 / video | the sources are cached for the fact-check |
| Claude: fact-check | ~$0.15 / video | reads the cached sources at the cache rate |
| Claude: one automatic revision (about half of videos) | ~$0.30 / revised video | |
| **Claude subtotal at ~13 videos/month** | **≈ $9–14** | hard stop at $20 (`llm.claude_hard_stop_usd`) |
| Local LLM, Whisper, embeddings, FFmpeg | $0 | electricity on the 3090 |
| Pexels, Pixabay, YouTube Data API, Telegram | $0 | free tiers |
| **Phase 2 translation (4 languages)** | **≈ $5–8** | brings the total near the $25 ceiling |
| Voice actors (Q4=C) | far above budget | see DECISIONS.md §1; Chatterbox (free, your cloned voice) is the alternative |

Track actual spend with `make status`; every call is logged in the `llm_usage` table with its request id.
Prices come from `llm.claude.price_per_mtok` in config.yaml; update them if Anthropic's pricing changes.
