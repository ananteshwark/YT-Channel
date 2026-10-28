"""Load config.yaml + .env. Secrets come only from the environment (rule 10)."""
from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent

VALID_CHOICES = {
    "q1_niche": {"A", "B", "C", "D"},
    "q2_languages": {"A", "B", "C", "D"},
    "q3_brand": {"A", "B", "C", "D", "custom"},
    "q4_voice": {"A", "B", "C", "D"},
    "q5_cadence": {"A", "B", "C"},
    "q6_length": {"A", "B"},
    "q7_budget": {"A", "B", "C"},
    "q8_approvals": {"A", "B", "C"},
    "q9_translation_review": {"A", "B", "C"},
    "q10_dubs": {"A", "B", "C"},
    "q11_instagram": {"A", "B"},
}

# Every secret the pipeline may read. Values are registered for log redaction.
SECRET_NAMES = (
    "ANTHROPIC_API_KEY",
    "YOUTUBE_API_KEY",
    "YOUTUBE_CLIENT_SECRET",
    "YOUTUBE_REFRESH_TOKEN",
    "TELEGRAM_BOT_TOKEN",
    "PEXELS_API_KEY",
    "PIXABAY_API_KEY",
    "INSTAGRAM_ACCESS_TOKEN",
    "R2_SECRET_ACCESS_KEY",
    "DATABASE_URL",
)


class Cfg(dict):
    """dict with attribute access for nested config sections."""

    def __getattr__(self, item: str) -> Any:
        try:
            value = self[item]
        except KeyError as exc:
            raise AttributeError(item) from exc
        return Cfg(value) if isinstance(value, dict) else value


class ConfigError(ValueError):
    pass


def validate(cfg: Cfg) -> list[str]:
    """Return a list of problems; empty means valid."""
    problems: list[str] = []
    choices = cfg.get("choices", {})
    for key, allowed in VALID_CHOICES.items():
        if choices.get(key) not in allowed:
            problems.append(f"choices.{key}={choices.get(key)!r} not in {sorted(allowed)}")
    cad = cfg["cadence"]
    if cad["shorts_per_day"] > cad["hard_cap_shorts_per_day"]:
        problems.append("cadence.shorts_per_day exceeds the 2/day hard cap (rule 8)")
    if cad["reels_per_day"] > cad["hard_cap_shorts_per_day"]:
        problems.append("cadence.reels_per_day exceeds the 2/day hard cap (rule 8)")
    if cad["hard_cap_long_form_per_day"] > 1 or cad["hard_cap_shorts_per_day"] > 2:
        problems.append("hard caps may not be raised above 1 long-form / 2 Shorts per day (rule 8)")
    if len(cad["long_form_days"]) != cad["long_form_per_week"]:
        problems.append("cadence.long_form_days must list one day per long-form video")
    if len(cfg["visual_styles"]) < 4:
        problems.append("at least 4 visual_styles are required (rule 3)")
    if cfg["research"]["min_sources"] < 5:
        problems.append("research.min_sources must be >= 5 (rule 2)")
    if cfg["niche"].get("made_for_kids") is not False:
        problems.append("niche.made_for_kids must be false unless you say otherwise (rule 6)")
    if cfg["schedule"]["approval_timeout_hours"] <= 0:
        problems.append("schedule.approval_timeout_hours must be positive")
    if cfg["embeddings"]["similarity_reject_threshold"] > 0.85:
        problems.append("similarity_reject_threshold may not be looser than 0.85 (rule 3)")
    for task, provider in cfg["llm"]["routing"].items():
        if provider not in {"claude", "local"}:
            problems.append(f"llm.routing.{task} must be claude or local")
    return problems


@lru_cache(maxsize=1)
def load(path: str | None = None) -> Cfg:
    load_dotenv(ROOT / ".env", override=False)
    cfg_path = Path(path or os.environ.get("PIPELINE_CONFIG", ROOT / "config.yaml"))
    with open(cfg_path, encoding="utf-8") as fh:
        cfg = Cfg(yaml.safe_load(fh))
    problems = validate(cfg)
    if problems:
        raise ConfigError("config.yaml is invalid:\n  - " + "\n  - ".join(problems))
    from pipeline import logs

    logs.register_secrets(os.environ.get(n) for n in SECRET_NAMES)
    return cfg


def secret(name: str, required: bool = True) -> str | None:
    value = os.environ.get(name)
    if required and not value:
        raise ConfigError(f"{name} is missing from .env")
    return value


def path(*parts: str) -> Path:
    p = Path(*parts)
    return p if p.is_absolute() else ROOT / p


def output_dir(video_id: str, lang: str = "en") -> Path:
    d = path(load()["paths"]["output_dir"], video_id, lang)
    d.mkdir(parents=True, exist_ok=True)
    return d
