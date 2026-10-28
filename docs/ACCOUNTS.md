# Accounts, keys and approvals

Enter every key on the settings page (`make settings`): each one has a "get it" link and a **Test** button.
For the Telegram chat ID, send `/start` to your bot, then press **Find my chat ID**.

## Phase 1 (needed now)

| # | What | Where | Goes in |
|---|---|---|---|
| 1 | **Anthropic API key** + a monthly spend limit at or under your budget | console.anthropic.com > API keys; Billing > limits | `ANTHROPIC_API_KEY` |
| 2 | **Telegram bot** | @BotFather > /newbot | `TELEGRAM_BOT_TOKEN` |
| 3 | Your **Telegram chat id** | send /start to the bot, then press **Find my chat ID** on the settings page | `TELEGRAM_CHAT_ID` |
| 4 | **Google Cloud project** with **YouTube Data API v3** enabled, plus an **API key** restricted to that API | console.cloud.google.com > APIs & Services | `YOUTUBE_API_KEY` |
| 5 | **Pexels API key** (free) | pexels.com/api | `PEXELS_API_KEY` |
| 6 | **Pixabay API key** (free) | pixabay.com/api/docs | `PIXABAY_API_KEY` |
| 7 | **Music** from the YouTube Audio Library | YouTube Studio > Audio Library; list each file in `assets/music/manifest.yaml` | files |
| 8 | **Box setup**: Docker, NVIDIA driver + Container Toolkit, ~100 GB free | your Linux box | n/a |

## Phase 2 (start the slow ones now)

| # | What | Why it's slow | Goes in |
|---|---|---|---|
| 9 | **YouTube channel** @TheWhyLedgerIn as a Brand Account, **phone-verified** | verification unlocks custom thumbnails | n/a |
| 10 | **OAuth consent screen + Desktop OAuth client** in the same Google project; add the YouTube Analytics API | n/a | `YOUTUBE_CLIENT_ID`, `YOUTUBE_CLIENT_SECRET` |
| 11 | **YouTube API Services audit** (the quota / compliance form) | Until the project passes, videos uploaded through the API from an unverified project are locked to private. Apply as soon as the channel exists; it can take weeks. | n/a |
| 12 | **Voice actors** for hi/es/de/fr *or* a changed Q4/Q7 choice | see DECISIONS.md | n/a |
| 13 | **Instagram Professional (Creator) account** @thewhyledgerin | Q11=A means you post Reels yourself: no Meta app, token or R2 bucket needed | n/a |

Not needed with your choices: Twilio (Q8≠B), Instagram Graph API + Cloudflare R2 (Q11≠B), ElevenLabs (Q4≠A/B), native reviewers (Q9=B), Reddit API app (the pipeline reads public RSS instead).

## Things you must check yourself

- **Instagram handle `thewhyledgerin`**: I couldn't check Instagram from the build machine. Open the app and try to claim it.
- **`@TheWhyLedger` on YouTube is taken** by an existing channel called "The Why Ledger". If it isn't yours, consider whether the name collision matters before you invest in branding.
