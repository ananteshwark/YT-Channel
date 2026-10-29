"""Every tool and model the pipeline can use, with what it costs at this channel's volume and
whether its licence allows a monetised channel. The settings page, config validation and the cost
estimate all read this list.

Prices and free-tier limits change: each entry says what was checked in October 2026, and the
settings page's Test buttons confirm the current state of your own accounts.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Option:
    id: str
    component: str
    name: str
    cost: str                 # free | free tier | low cost | paid
    licence: str
    commercial_ok: bool       # False = can't be selected: a monetised channel is commercial use
    status: str               # built | phase2
    notes: str
    key: str = ""             # .env key it needs, if any
    url: str = ""
    recommended: bool = False


COMPONENTS = {
    "llm": "Writing models (script, fact-check, idea angles, translation)",
    "local_model": "Local models for Ollama on the RTX 3090",
    "search": "Source discovery (finding credible pages to research)",
    "stock": "B-roll and images",
    "transcription": "Captions and voice alignment",
    "embeddings": "Similarity guard and niche matching",
    "dubbing": "Dubbed voices for hi/es/de/fr (Phase 2)",
    "translation": "Translation (Phase 2)",
    "thumbnails": "Thumbnails (Phase 2)",
    "music": "Music",
}

OPTIONS: tuple[Option, ...] = (
    # ------------------------------------------------------------------ writing models
    Option("claude", "llm", "Claude (Anthropic API)", "paid", "Commercial API terms", True, "built",
           "Best at writing only from the sources and quoting them exactly. About $9–14/month for the "
           "script and fact-check at 3 videos a week.", "ANTHROPIC_API_KEY", "https://console.anthropic.com/",
           recommended=True),
    Option("local", "llm", "Local model on your 3090 (Ollama)", "free", "Depends on the model (see below)", True,
           "built", "No per-use cost and nothing leaves your machine. Scripts are weaker than Claude's; "
           "the quote and number checks still block anything unsupported. Long sources are trimmed to fit the "
           "model's context.", "", "https://ollama.com/library"),
    Option("gemini", "llm", "Google Gemini API, free tier", "free tier", "Gemini API terms", True, "built",
           "Rate-limited per project. On the free tier Google may use what you send to improve its products. "
           "That's acceptable here because the inputs are public sources and your own scripts. Which models are "
           "free changes; use Test to list them.", "GEMINI_API_KEY", "https://aistudio.google.com/apikey"),
    Option("groq", "llm", "Groq, free tier", "free tier", "GroqCloud terms", True, "built",
           "Very fast, but the free tier allows only a few thousand tokens per minute. Use it for idea angles, "
           "not for scripts (sources alone exceed that).", "GROQ_API_KEY", "https://console.groq.com/keys"),
    Option("openrouter", "llm", "OpenRouter :free models", "free tier", "Per-model terms", True, "built",
           "Model IDs ending in :free cost nothing: 50 requests a day, or 1,000 a day once you've bought $10 "
           "of credit. Each video needs about 4 requests. The free lineup rotates.", "OPENROUTER_API_KEY",
           "https://openrouter.ai/models?max_price=0"),
    Option("custom", "llm", "Any OpenAI-compatible server", "free", "Depends on the server and model", True, "built",
           "LM Studio, vLLM, llama.cpp server, or a paid provider you already use.", "OPENAI_COMPAT_API_KEY"),

    # ------------------------------------------------------------------ local models (Ollama tags)
    Option("qwen3:14b", "local_model", "Qwen3 14B", "free", "Apache-2.0", True, "built",
           "≈9 GB. Fits the 3090 with a 32k-token context: the best local choice for scripts and fact-checks.",
           recommended=True),
    Option("qwen3:30b", "local_model", "Qwen3 30B-A3B (mixture of experts)", "free", "Apache-2.0", True, "built",
           "≈19 GB. Fast for its size; leaves little room for long context on 24 GB."),
    Option("qwen3:32b", "local_model", "Qwen3 32B", "free", "Apache-2.0", True, "built",
           "≈20 GB. Strongest Qwen3 that fits, but only with a short context. Sources get trimmed hard."),
    Option("mistral-small3.2:24b", "local_model", "Mistral Small 3.2 24B", "free", "Apache-2.0", True, "built",
           "≈15 GB. Good multilingual writer; useful for Phase 2 translation."),
    Option("qwen2.5:14b", "local_model", "Qwen2.5 14B", "free", "Apache-2.0", True, "built", "≈9 GB."),
    Option("qwen2.5:7b-instruct", "local_model", "Qwen2.5 7B Instruct", "free", "Apache-2.0", True, "built",
           "≈5 GB. Default for light tasks (idea angles)."),
    Option("gemma3:27b", "local_model", "Gemma 3 27B", "free", "Gemma Terms of Use (commercial use allowed)", True,
           "built", "≈17 GB. Strong in Hindi and European languages."),
    Option("gemma3:12b", "local_model", "Gemma 3 12B", "free", "Gemma Terms of Use (commercial use allowed)", True,
           "built", "≈8 GB."),
    Option("llama3.1:8b", "local_model", "Llama 3.1 8B", "free", "Llama 3.1 Community License (commercial use "
           "allowed, attribution required)", True, "built", "≈5 GB."),

    # ------------------------------------------------------------------ source discovery
    Option("claude_web_search", "search", "Claude web search", "low cost", "Anthropic API terms", True, "built",
           "About $0.15–0.25 per video, including reading the results. Restricted to your credible domains.",
           "ANTHROPIC_API_KEY", recommended=True),
    Option("wikipedia", "search", "Wikipedia + its cited sources", "free", "Wikipedia API (no key)", True, "built",
           "Finds the Wikipedia articles on the topic, then follows their citations that point at your credible "
           "domains. Wikipedia itself counts only if en.wikipedia.org is on your credible list."),
    Option("tavily", "search", "Tavily search API", "free tier", "Tavily terms", True, "built",
           "1,000 free credits a month, no card needed; a basic search uses 1. About 80 a month at this "
           "cadence.", "TAVILY_API_KEY", "https://app.tavily.com/"),
    Option("brave", "search", "Brave Search API", "free tier", "Brave Search API terms", True, "built",
           "$5 of credit each month (about 1,000 searches), but a card is needed to activate it.",
           "BRAVE_SEARCH_API_KEY", "https://api-dashboard.search.brave.com/"),
    Option("searxng", "search", "SearXNG (self-hosted)", "free", "AGPL-3.0", True, "built",
           "Open-source metasearch you run yourself: `docker compose --profile searxng up -d searxng`.",
           "SEARXNG_URL", "https://docs.searxng.org/"),

    # ------------------------------------------------------------------ stock
    Option("pexels", "stock", "Pexels videos", "free", "Pexels License", True, "built",
           "Free API key; no attribution required.", "PEXELS_API_KEY", "https://www.pexels.com/api/", recommended=True),
    Option("pixabay", "stock", "Pixabay videos", "free", "Pixabay Content License", True, "built",
           "Free API key.", "PIXABAY_API_KEY", "https://pixabay.com/api/docs/", recommended=True),
    Option("openverse", "stock", "Openverse images (CC0 / public domain / CC BY)", "free",
           "Per image: CC0, Public Domain Mark or CC BY", True, "built",
           "No key needed. Still images get a slow zoom. Only licences that allow commercial use and "
           "modification are fetched; CC BY credits are saved for the description. Avoid queries for "
           "identifiable people.", "", "https://openverse.org/"),

    # ------------------------------------------------------------------ transcription / embeddings
    Option("faster_whisper", "transcription", "faster-whisper (Whisper large-v3 on the 3090)", "free", "MIT", True,
           "built", "large-v3-turbo is about 3× faster with similar accuracy for English.", recommended=True),
    Option("multilingual_minilm", "embeddings", "paraphrase-multilingual-MiniLM-L12-v2", "free", "Apache-2.0", True,
           "built", "Runs locally; covers all five languages.", recommended=True),

    # ------------------------------------------------------------------ Phase 2: dubbing
    Option("voice_actors", "dubbing", "Native voice actors", "paid", "Your contract with each actor", True, "phase2",
           "Your Q4 = C choice. About 52 recordings a month, far above a $25 budget."),
    Option("chatterbox_multilingual", "dubbing", "Chatterbox Multilingual (your cloned voice, local)", "free", "MIT",
           True, "phase2", "Voice cloning with Hindi, Spanish, German and French. Runs on the 3090 (6 GB+). "
           "Cloned voice = altered/synthetic disclosure on upload (rule 6).", "",
           "https://huggingface.co/ResembleAI/chatterbox", recommended=True),
    Option("kokoro", "dubbing", "Kokoro 82M (stock voices, local)", "free", "Apache-2.0", True, "phase2",
           "No voice cloning and no German. Stock voices are the highest demonetisation risk (Q4 = D)."),
    Option("elevenlabs", "dubbing", "ElevenLabs (your cloned voice)", "paid", "ElevenLabs terms", True, "phase2",
           "Best quality; about $99/month at this volume."),
    Option("youtube_autodub", "dubbing", "YouTube auto-dubbing", "free", "YouTube terms", True, "phase2",
           "Automatic once the channel is eligible; labelled “auto-dubbed”, lower quality (Q10 = B)."),
    Option("xtts_v2", "dubbing", "Coqui XTTS-v2", "free", "Coqui Public Model License (non-commercial)", False,
           "phase2", "Not allowed: non-commercial licence, and Coqui no longer sells commercial licences."),
    Option("f5_tts", "dubbing", "F5-TTS", "free", "CC BY-NC 4.0 weights", False, "phase2",
           "Not allowed: the pretrained weights are non-commercial."),

    # ------------------------------------------------------------------ Phase 2: translation
    Option("script_llm", "translation", "Same model as the script (see routing)", "free", "As chosen", True, "phase2",
           "Localises idioms rather than translating word for word; back-translation check included.",
           recommended=True),
    Option("opus_mt", "translation", "OPUS-MT (Helsinki-NLP, local)", "free", "CC BY 4.0", True, "phase2",
           "Small and fast; literal, so better as the back-translation checker."),
    Option("libretranslate", "translation", "LibreTranslate (self-hosted)", "free", "AGPL-3.0", True, "phase2",
           "Self-hosted API; quality below an LLM for idiomatic scripts."),
    Option("nllb", "translation", "Meta NLLB-200", "free", "CC BY-NC 4.0", False, "phase2",
           "Not allowed: non-commercial licence."),

    # ------------------------------------------------------------------ Phase 2: thumbnails
    Option("templates", "thumbnails", "Built-in graphic templates (Pillow)", "free", "Generated", True, "phase2",
           "High-contrast text-and-shape designs from the approved concept; no AI imagery, no disclosure.",
           recommended=True),
    Option("flux_schnell", "thumbnails", "FLUX.1 [schnell] (local)", "free", "Apache-2.0", True, "phase2",
           "Fits the 3090. Realistic AI imagery needs the synthetic-content disclosure (rule 6)."),
    Option("sdxl", "thumbnails", "Stable Diffusion XL (local)", "free", "CreativeML OpenRAIL++-M", True, "phase2",
           "Fits the 3090. Same disclosure rule."),
    Option("flux_dev", "thumbnails", "FLUX.1 [dev]", "free", "FLUX.1-dev Non-Commercial License", False, "phase2",
           "Not allowed: non-commercial licence."),

    # ------------------------------------------------------------------ music
    Option("youtube_audio_library", "music", "YouTube Audio Library", "free", "Per track (shown in Studio)", True,
           "built", "Download in YouTube Studio; list each file in assets/music/manifest.yaml.", recommended=True),
    Option("incompetech", "music", "Incompetech (Kevin MacLeod)", "free", "CC BY 4.0", True, "built",
           "Attribution required: put it in the manifest and it goes into the description credits.",
           "", "https://incompetech.com/music/"),
    Option("free_music_archive", "music", "Free Music Archive", "free", "Per track (many are NC: don't use those)",
           True, "built", "Only use tracks licensed CC0 or CC BY.", "", "https://freemusicarchive.org/"),
)

BY_ID = {(o.component, o.id): o for o in OPTIONS}


def options(component: str, include_excluded: bool = True) -> list[Option]:
    return [o for o in OPTIONS if o.component == component and (include_excluded or o.commercial_ok)]


def get(component: str, option_id: str) -> Option | None:
    return BY_ID.get((component, option_id))


def ids(component: str) -> set[str]:
    return {o.id for o in OPTIONS if o.component == component}


# Per-video Claude cost at Opus-class prices (docs/COSTS.md); scaled by the configured input price.
CLAUDE_PER_VIDEO = {"script": 0.45, "factcheck": 0.15, "revision": 0.15, "claude_web_search": 0.20}
BASE_INPUT_PRICE = 4.00


def videos_per_month(cfg) -> float:
    return cfg["cadence"]["long_form_per_week"] * 52 / 12


def estimate(cfg) -> dict:
    """Monthly cost by component for the current config: {'rows': [(component, choice, usd|None, note)], 'total'}."""
    n = videos_per_month(cfg)
    scale = cfg["llm"]["claude"]["price_per_mtok"]["input"] / BASE_INPUT_PRICE
    routing = cfg["llm"]["routing"]
    rows: list[tuple[str, str, float | None, str]] = []

    def llm_row(task: str, label: str, per_video: float):
        provider = routing.get(task, "claude")
        opt = get("llm", provider)
        usd = per_video * n * scale if provider == "claude" else 0.0
        note = opt.cost if opt and opt.cost == "free tier" else ""
        rows.append((label, opt.name if opt else provider, usd, note))

    llm_row("script", "Script writing", CLAUDE_PER_VIDEO["script"] + CLAUDE_PER_VIDEO["revision"])
    llm_row("factcheck", "Fact-check", CLAUDE_PER_VIDEO["factcheck"])
    llm_row("angles", "Idea angles", 0.0)
    discovery = cfg["research"].get("discovery", ["claude_web_search"])
    first = discovery[0] if discovery else "wikipedia"
    rows.append(("Source discovery", " → ".join(get("search", d).name if get("search", d) else d for d in discovery),
                 CLAUDE_PER_VIDEO["claude_web_search"] * n * scale if first == "claude_web_search" else 0.0, ""))
    rows.append(("B-roll", ", ".join(get("stock", x).name if get("stock", x) else x
                                     for x in cfg["assets"]["stock_providers"]), 0.0, ""))
    rows.append(("Captions, embeddings, editing", "Local on the 3090", 0.0, "electricity only"))
    p2 = cfg.get("phase2", {})
    dub = get("dubbing", p2.get("dubbing_engine", "voice_actors"))
    dub_usd = {"elevenlabs": 99.0}.get(dub.id if dub else "", 0.0)
    rows.append(("Dubbing (Phase 2)", dub.name if dub else "?", None if dub and dub.id == "voice_actors" else dub_usd,
                 "far above budget" if dub and dub.id == "voice_actors" else ""))
    tr = p2.get("translation_engine", "script_llm")
    tr_usd = 0.5 * n * scale if tr == "script_llm" and routing.get("translation", "claude") == "claude" else 0.0
    rows.append(("Translation (Phase 2)", get("translation", tr).name if get("translation", tr) else tr, tr_usd, ""))
    known = [r[2] for r in rows if r[2] is not None]
    return {"rows": rows, "total": round(sum(known), 2), "has_unknown": any(r[2] is None for r in rows),
            "videos_per_month": round(n, 1)}


def problems(cfg) -> list[str]:
    """Config references to unknown options, or to options whose licence forbids commercial use."""
    out: list[str] = []

    def check(component: str, value: str, where: str):
        opt = get(component, value)
        if opt is None:
            out.append(f"{where}: unknown option {value!r}")
        elif not opt.commercial_ok:
            out.append(f"{where}: {opt.name} can't be used on a monetised channel ({opt.licence})")

    for task, provider in cfg["llm"]["routing"].items():
        check("llm", provider, f"llm.routing.{task}")
    for d in cfg["research"].get("discovery", []):
        check("search", d, "research.discovery")
    if not cfg["research"].get("discovery"):
        out.append("research.discovery needs at least one source-discovery option")
    for s in cfg["assets"]["stock_providers"]:
        check("stock", s, "assets.stock_providers")
    p2 = cfg.get("phase2", {})
    for key, component in (("dubbing_engine", "dubbing"), ("translation_engine", "translation"),
                           ("thumbnail_engine", "thumbnails")):
        if key in p2:
            check(component, p2[key], f"phase2.{key}")
    for task in ("script", "factcheck"):
        if cfg["llm"]["routing"].get(task) == "groq":
            out.append(f"llm.routing.{task}: Groq's free tier can't take a script's sources in one request; "
                       "use Claude, a local model, Gemini or OpenRouter")
    return out


# Presets the settings page can apply in one click. Paths into config.yaml -> value.
PRESETS: dict[str, dict] = {
    "zero_cost": {
        "label": "Zero cost",
        "summary": "Every step on free options: Qwen3 14B on your 3090 writes and fact-checks, sources "
                   "come from Wikipedia citations (plus Tavily if you add a free key), and B-roll from "
                   "Pexels, Pixabay and Openverse.",
        "set": {
            ("llm", "routing", "script"): "local", ("llm", "routing", "factcheck"): "local",
            ("llm", "routing", "angles"): "local", ("llm", "routing", "translation"): "local",
            ("llm", "local", "heavy_model"): "qwen3:14b",
            ("research", "discovery"): ["wikipedia", "tavily"],
            ("assets", "stock_providers"): ["pexels", "pixabay", "openverse"],
            ("phase2", "dubbing_engine"): "chatterbox_multilingual",
            ("phase2", "translation_engine"): "script_llm", ("phase2", "thumbnail_engine"): "templates",
        },
    },
    "hybrid": {
        "label": "Hybrid (recommended)",
        "summary": "Claude writes and fact-checks (about $9–14/month), but finds sources for free; "
                   "everything else stays free. Phase 2 dubbing uses your cloned voice via Chatterbox.",
        "set": {
            ("llm", "routing", "script"): "claude", ("llm", "routing", "factcheck"): "claude",
            ("llm", "routing", "angles"): "local", ("llm", "routing", "translation"): "claude",
            ("research", "discovery"): ["wikipedia", "tavily", "claude_web_search"],
            ("assets", "stock_providers"): ["pexels", "pixabay"],
            ("phase2", "dubbing_engine"): "chatterbox_multilingual",
            ("phase2", "translation_engine"): "script_llm", ("phase2", "thumbnail_engine"): "templates",
        },
    },
    "best_quality": {
        "label": "Best quality",
        "summary": "Claude for writing, checking and source search, as Phase 1 shipped.",
        "set": {
            ("llm", "routing", "script"): "claude", ("llm", "routing", "factcheck"): "claude",
            ("llm", "routing", "angles"): "local", ("llm", "routing", "translation"): "claude",
            ("research", "discovery"): ["claude_web_search", "wikipedia"],
            ("assets", "stock_providers"): ["pexels", "pixabay"],
        },
    },
}
