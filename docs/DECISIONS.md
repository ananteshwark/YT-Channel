# Open decisions and assumptions

## 1. Voice actors (Q4=C) vs. the under-$25 budget (Q7=A): blocks Phase 2

Q2=A puts four dubbed tracks on every video. At Q5=A (3 long-form a week, ~13 a month) and Q6=A (8–12 min), that is roughly **52 actor recordings, or about 520 finished minutes a month**. No voice-actor market prices that inside $25 a month. Q10=A ("my own cloned voice") also conflicts with Q4=C.

Options:
1. **Keep actors, raise the budget** to cover them. Best quality; costs far more than Q7 allows.
2. **Q4=B / Q10=A**: your disclosed cloned voice for all four languages, generated locally on the 3090. Fits the budget. It needs a commercially licensed local model; Chatterbox Multilingual (MIT) covers hi/es/de/fr. XTTS-v2 can't be used: its licence is non-commercial.
3. **Q2=B (staggered)**: actor for Hindi only now; add es/de/fr later.
4. **Q10=B**: YouTube's own auto-dubbing once the channel is eligible. Free, labelled "auto-dubbed", lower quality.

**Recommendation: option 2**, with option 3 as a fallback if you specifically want a human Hindi voice.
You can choose it now on the settings page: **Cost & providers → Dubbed voices (Phase 2) → Chatterbox Multilingual**.
The Zero cost and Hybrid presets both select it. Its model card lists an MIT licence, and Hindi, Spanish, German
and French among its 23 languages. A cloned voice needs YouTube's altered/synthetic disclosure (rule 6).

## 2. Assumptions made in Phase 1
- **Niche (Q1):** you asked me to choose. I picked A (money & economics): ad rates are high, topics stay relevant, charts and numbers work in every language, and it fits the brand name.
- **"Target region as per the language"** is in `languages.markets`. Each language's research uses its own regions. A single master video gets one publish slot, so the default is 19:00 IST (13:30 UTC), which lands in the afternoon in Europe and the morning in the Americas. The Phase 3 analytics loop will tune it.
- **Pipeline timezone:** Asia/Kolkata, since the handle ends in "In". Change `schedule.timezone` if that's wrong.
- **Claude for quality-critical steps by default:** script and fact-check go to Claude (about $9–14 a month, see COSTS.md) because it follows sources most faithfully. Every step can be switched to a free option (local Qwen3 14B, Gemini or OpenRouter free tiers, free source search); see FREE_OPTIONS.md. The quote and number checks apply whichever model writes.
- **Diagrams and maps** render as kinetic-text cards in Phase 1. Proper diagram/map rendering comes later.
- **Google Trends:** the pipeline uses the public daily-trends RSS. `pytrends` (unofficial scraping) is not used.

## 3. To verify before building Phase 2
- Whether the YouTube Data API can attach dubbed audio tracks. If not: send you a Telegram task to add them in Studio (≈2 min/video).
- Whether the Instagram Graph API can turn on Meta AI translation. It's moot with Q11=A.
- The current YPP thresholds. `config.yaml` has 500 subs + 3,000 h or 3M Shorts views, and 1,000 subs + 4,000 h or 10M Shorts views. The "post-Feb-2027" tier from your brief (1,000 + 8,000 h / 20M) is off until YouTube publishes it.
- The current quota cost of `videos.insert` and `captions.insert`.
