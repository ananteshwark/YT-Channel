# Free and low-cost options

Every step of the pipeline can run at no cost. Pick options on the settings page (**Cost & providers** tab), where you'll also find one-click presets and a live monthly cost estimate. The same list lives in `pipeline/catalog.py`, which the settings page and config validation both read.

**Rule:** a monetised channel counts as commercial use. Anything with a non-commercial licence is listed as "not allowed" and can't be selected.

Checked October 2026. Free tiers change often, so the **Test** buttons on the settings page check what your own accounts get today.

## Presets

| Preset | Writing & fact-check | Sources | B-roll | Est. per month* |
|---|---|---|---|---|
| **Zero cost** | Qwen3 14B on your 3090 | Wikipedia citations → Tavily (free key) | Pexels → Pixabay → Openverse | **$0** |
| **Hybrid** (recommended) | Claude | Wikipedia → Tavily → Claude search only if still short | Pexels → Pixabay | **≈ $10–16** |
| **Best quality** | Claude | Claude web search → Wikipedia | Pexels → Pixabay | **≈ $12–19** |

\*At 3 long-form videos a week (about 13 a month), Phase 1 plus Phase 2 translation. Dubbing is extra unless you use Chatterbox.

**What you give up with Zero cost:** a 14B local model follows the sources less faithfully than Claude, and long sources are trimmed to fit its 32k-token context. The safety net doesn't change: every claim must still quote a source word for word (checked in code), chart numbers must appear in the cited source, and the fact-check, similarity and policy gates still block approval. So you'll see more blocked drafts and regenerations, not weaker scripts getting through.

## By step

### Writing models (script, fact-check, idea angles, Phase 2 translation)
Each task is routed separately (`llm.routing`), so you can mix providers. For example: Claude for the script, a local model for angles.

| Option | Cost | Notes |
|---|---|---|
| Claude | ≈ $9–14/month | Best at writing strictly from sources. |
| **Local model via Ollama** | free | Runs on the 3090; nothing leaves your machine. |
| Google Gemini API, free tier | free | Rate-limited per project. On the free tier, Google may use what you send to improve its products; that's fine here (public sources, your own scripts). |
| OpenRouter `:free` models | free | 50 requests a day, or 1,000 a day after a one-off $10 top-up. A video needs about 4. The free lineup rotates. |
| Groq, free tier | free | Fast, but only a few thousand tokens per minute. Fine for angles; it can't take a script's sources, so the config refuses it for script and fact-check. |
| Any OpenAI-compatible server | free | LM Studio, vLLM, llama.cpp server. |

### Local models for the RTX 3090 (24 GB)
| Model (Ollama tag) | Licence | Approx. size | Use it for |
|---|---|---|---|
| **`qwen3:14b`** | Apache-2.0 | ≈ 9 GB | Scripts and fact-checks with a 32k context (recommended) |
| `qwen3:30b` | Apache-2.0 | ≈ 19 GB | Faster mixture-of-experts model; little room for long context |
| `qwen3:32b` | Apache-2.0 | ≈ 20 GB | Strongest that fits, but only with short context |
| `mistral-small3.2:24b` | Apache-2.0 | ≈ 15 GB | Multilingual writing (Phase 2 translation) |
| `gemma3:27b` / `gemma3:12b` | Gemma Terms of Use | ≈ 17 / 8 GB | Strong in Hindi and European languages |
| `qwen2.5:7b-instruct` | Apache-2.0 | ≈ 5 GB | Light tasks (default for idea angles) |
| `llama3.1:8b` | Llama 3.1 Community License | ≈ 5 GB | Commercial use allowed with attribution |

`make pull-models` downloads whichever models `config.yaml` names. The pipeline unloads the model after `keep_alive`, which frees the GPU for Whisper.

### Source discovery
Providers are tried in order until there are enough credible pages, so a paid provider at the end of the list runs only when the free ones fall short.

| Option | Cost | Notes |
|---|---|---|
| **Wikipedia + its citations** | free | Finds the topic's articles, then keeps only the cited links on your credible domains. |
| **Tavily** | free | 1,000 credits a month, no card; about 80 needed at this cadence. |
| Brave Search API | free credit | $5 a month of credit (about 1,000 searches); a card is needed to activate it. |
| SearXNG (self-hosted) | free | `make searxng`, then set `SEARXNG_URL=http://searxng:8080`. |
| Claude web search | ≈ $0.15–0.25/video | Restricted to your credible domains. |

### B-roll and images
| Option | Cost | Notes |
|---|---|---|
| Pexels, Pixabay | free | Video clips; free API keys. |
| **Openverse** | free, no key | CC0, Public Domain Mark and CC BY stills only (licences that allow commercial use and changes), shown with a slow zoom. CC BY credits are stored for the video description. The anonymous rate limit is low, so it's used as the last fallback. Avoid queries for identifiable people (rule 5). |

### Already free in Phase 1
- Captions and alignment: faster-whisper (MIT).
- Similarity and niche embeddings: multilingual MiniLM (Apache-2.0).
- Editing: FFmpeg and Matplotlib.
- Approvals: Telegram.
- Database: SQLite or Postgres.

### Phase 2 choices (saved now so the cost estimate is honest)
| Step | Free option (licence) | Not allowed (non-commercial) |
|---|---|---|
| Dubbing | **Chatterbox Multilingual** (MIT): clones your voice in Hindi, Spanish, German and French on the 3090. Kokoro (Apache-2.0) has stock voices only and no German. YouTube auto-dubbing. | Coqui XTTS-v2 (CPML), F5-TTS (CC BY-NC weights) |
| Translation | Your script model; OPUS-MT (CC BY 4.0); LibreTranslate (AGPL, self-hosted) | Meta NLLB-200 (CC BY-NC) |
| Thumbnails | Built-in templates; FLUX.1 [schnell] (Apache-2.0); SDXL (OpenRAIL++-M). AI imagery needs the disclosure (rule 6). | FLUX.1 [dev] |
| Music | YouTube Audio Library; Incompetech (CC BY, credit it); Free Music Archive, but only its CC0/CC BY tracks | Anything NC |

## Sources checked
- Chatterbox licence and languages: [Hugging Face model card](https://huggingface.co/ResembleAI/chatterbox/blob/main/README.md), [Resemble AI](https://resemble.ai/learn/models/chatterbox-multilingual)
- OpenRouter free limits: [OpenRouter docs](https://openrouter.ai/docs/api-reference/limits)
- Tavily free credits: [Tavily docs](https://docs.tavily.com/documentation/api-credits.md)
- Brave credit model: [Firecrawl overview](https://www.firecrawl.dev/blog/brave-search-api-alternatives), [apiserpent](https://apiserpent.com/blog/free-brave-search-api)
- Groq free tier and structured outputs: [Groq community](https://community.groq.com/t/is-there-a-free-tier-and-what-are-its-limits/790), [AI SDK Groq provider](https://ai-sdk.dev/providers/ai-sdk-providers/groq)
- Gemini free tier and data use: [apidog](https://apidog.com/blog/gemini-api-free-tier/). Third-party, and sources disagree on limits; check AI Studio.
- Kokoro languages: [tts.ai listing](https://tts.ai/voices/kokoro/?lang=ja). Third-party; confirm on the model card.
- Openverse API: tested live (licence fields, `license_type=commercial,modification`).
- Ollama tags: checked on [ollama.com/library](https://ollama.com/library).
