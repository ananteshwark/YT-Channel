"""Read and write config.yaml and .env for the settings page.

- config.yaml is edited with ruamel's round-trip mode, so your comments and layout survive.
- Nothing is written unless the whole result passes settings.validate (the hard rules).
- Files are rewritten in place, not replaced: docker bind-mounts single files by inode, and a
  rename would leave running containers reading the old copy.
- Every write keeps a timestamped backup in data/backups/ (the .env copies are 0600).
"""
from __future__ import annotations

import io
import json
import os
import re
import stat
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from dotenv import dotenv_values
from ruamel.yaml import YAML
from ruamel.yaml.comments import CommentedSeq
from ruamel.yaml.error import YAMLError

from pipeline import choices, keys, settings

DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
EFFORTS = ["low", "medium", "high", "xhigh", "max"]
MAX_BACKUPS = 10


class FieldError(ValueError):
    pass


@dataclass(frozen=True)
class Field:
    path: tuple[str, ...]
    label: str
    kind: str                 # text|textarea|int|float|bool|select|lines|csv|days|multi|time
    section: str
    help: str = ""
    options: tuple = ()       # select/multi: ((value, label), ...)
    min: float | None = None
    max: float | None = None
    readonly: bool = False
    upper: bool = False       # csv of region codes

    @property
    def key(self) -> str:
        return ".".join(self.path)


def _opts(*values: str) -> tuple:
    return tuple((v, v) for v in values)


def _choice_fields() -> list[Field]:
    return [Field(("choices", q), spec["label"], "select", "choices",
                  options=tuple((k, f"{k}: {v}") for k, v in spec["options"].items()))
            for q, spec in choices.QUESTIONS.items()]


SECTIONS = {
    "choices": "Your choices",
    "channel": "Channel & niche",
    "schedule": "Schedule & cadence",
    "content": "Content format",
    "research": "Research & trends",
    "models": "Models & budget",
    "media": "Voice & media",
}

FIELDS: list[Field] = _choice_fields() + [
    # Channel & niche
    Field(("brand", "name"), "Channel name", "text", "channel"),
    Field(("brand", "youtube_handle"), "YouTube handle", "text", "channel", "Starts with @"),
    Field(("brand", "instagram_handle"), "Instagram handle", "text", "channel"),
    Field(("brand", "tagline"), "Tagline", "text", "channel"),
    Field(("niche", "description"), "Niche description", "textarea", "channel",
          "Ideas are scored by how close they are to this description."),
    Field(("niche", "include_keywords"), "Niche keywords (one per line)", "lines", "channel",
          "An idea needs one of these, or a close embedding match."),
    Field(("niche", "exclude_keywords"), "Excluded keywords (one per line)", "lines", "channel",
          "Any of these drops the idea."),
    Field(("niche", "embedding_fit_threshold"), "Niche fit threshold", "float", "channel",
          "0–1. Higher = stricter.", min=0, max=1),
    Field(("niche", "youtube_category_id"), "YouTube category", "select", "channel",
          options=(("27", "27: Education"), ("28", "28: Science & Technology"), ("25", "25: News & Politics"),
                   ("22", "22: People & Blogs"))),
    Field(("niche", "made_for_kids"), "Made for kids", "bool", "channel",
          "Locked off (rule 6). Ask for a change only if your content is for children.", readonly=True),
    *[Field(("languages", "markets", lang, "regions"), f"Research regions: {lang}", "csv", "channel",
            "Comma-separated ISO country codes.", upper=True)
      for lang in ("en", "hi", "es", "de", "fr")],
    # Schedule & cadence
    Field(("schedule", "timezone"), "Pipeline timezone", "text", "schedule", "IANA name, e.g. Asia/Kolkata"),
    Field(("schedule", "trend_research_at"), "Daily research time", "time", "schedule",
          "Local time in the pipeline timezone; the ideas card follows."),
    Field(("schedule", "initial_publish_time_utc"), "Publish time (UTC)", "time", "schedule",
          "Starting slot; Phase 3 analytics tunes it."),
    Field(("schedule", "approval_timeout_hours"), "Approval timeout (hours)", "int", "schedule",
          "No answer by then = the item expires. Nothing is ever auto-approved.", min=1, max=168),
    Field(("cadence", "long_form_per_week"), "Long-form videos per week", "int", "schedule", min=1, max=7),
    Field(("cadence", "long_form_days"), "Long-form days", "days", "schedule", "Tick one day per weekly video."),
    Field(("cadence", "shorts_per_day"), "Shorts per day", "int", "schedule", "Hard cap 2 (rule 8).", min=0, max=2),
    Field(("cadence", "reels_per_day"), "Reels per day", "int", "schedule", "Hard cap 2 (rule 8).", min=0, max=2),
    # Content format
    Field(("long_form", "min_minutes"), "Minimum minutes", "int", "content", min=1, max=60),
    Field(("long_form", "max_minutes"), "Maximum minutes", "int", "content", min=2, max=60),
    Field(("long_form", "words_per_minute"), "Your speaking pace (words/min)", "int", "content", min=90, max=220),
    Field(("long_form", "hook_seconds"), "Hook + promise within (seconds)", "int", "content", min=10, max=60),
    Field(("variation", "avoid_repeat_within"), "Don't reuse a structure within N videos", "int", "content",
          min=1, max=5),
    Field(("assets", "max_clip_seconds"), "Longest single B-roll clip (s)", "int", "content", min=3, max=20),
    Field(("assets", "stock_providers"), "Stock providers", "multi", "content", options=_opts("pexels", "pixabay")),
    # Research & trends
    Field(("research", "min_sources"), "Minimum sources per video", "int", "research", "At least 5 (rule 2).",
          min=5, max=20),
    Field(("research", "min_distinct_domains"), "Minimum distinct domains", "int", "research", min=2, max=10),
    Field(("research", "web_search_max_uses"), "Web searches per video", "int", "research",
          "Each costs about $0.01.", min=1, max=20),
    Field(("research", "max_source_chars"), "Max characters kept per source", "int", "research",
          min=5000, max=200000),
    Field(("research", "credible_domains"), "Credible domains (one per line)", "lines", "research",
          "Only these count as sources. Subdomains are included."),
    Field(("trends", "lookback_days"), "Trend lookback (days)", "int", "research", min=1, max=30),
    Field(("trends", "top_n"), "Ideas per morning", "int", "research", min=3, max=10),
    Field(("trends", "outlier_views_vs_median"), "Outlier = views × channel median", "float", "research",
          min=1.5, max=20),
    Field(("trends", "youtube_daily_unit_budget"), "YouTube read budget (units/day)", "int", "research",
          "Daily quota is 10,000; a search costs 100.", min=100, max=10000),
    Field(("trends", "max_searches_per_day"), "YouTube searches per day", "int", "research", min=0, max=90),
    Field(("trends", "search_keywords"), "Search keywords (one per line)", "lines", "research",
          "Any language; rotated daily."),
    Field(("trends", "google_trends_rss_geos"), "Google Trends regions", "csv", "research", upper=True),
    Field(("trends", "reddit_subreddits"), "Subreddits", "csv", "research"),
    Field(("trends", "news_rss"), "News RSS feeds (one per line)", "lines", "research"),
    *[Field(("trends", "weights", w), f"Weight: {w.replace('_', ' ')}", "float", "research",
            "All weights must add up to 1.", min=0, max=1)
      for w in ("demand", "competition", "recency", "niche_fit", "evergreen", "past_performance")],
    # Models & budget
    Field(("llm", "monthly_budget_usd"), "Monthly tool budget (USD)", "float", "models", min=0, max=10000),
    Field(("llm", "claude_hard_stop_usd"), "Claude hard stop (USD / month)", "float", "models",
          "Claude calls refuse to run past this.", min=0, max=10000),
    Field(("llm", "claude", "model"), "Claude model", "select", "models",
          options=(("claude-opus-5-5", "Claude Opus 5.5 (best quality)"), ("claude-sonnet-5-5", "Claude Sonnet 5.5 (cheaper)"),
                   ("claude-haiku-5-5", "Claude Haiku 5.5 (cheapest; weaker at long scripts)"))),
    Field(("llm", "claude", "effort_script"), "Effort: script", "select", "models", options=_opts(*EFFORTS)),
    Field(("llm", "claude", "effort_factcheck"), "Effort: fact-check", "select", "models", options=_opts(*EFFORTS)),
    Field(("llm", "claude", "effort_light"), "Effort: source search", "select", "models", options=_opts(*EFFORTS)),
    Field(("llm", "claude", "use_server_fallbacks"), "Retry on another model if Claude declines", "bool", "models"),
    *[Field(("llm", "claude", "price_per_mtok", p), f"Price per million tokens: {p.replace('_', ' ')} (USD)",
            "float", "models", "Used for spend tracking; update if Anthropic's prices change.", min=0, max=1000)
      for p in ("input", "output", "cache_read", "cache_write")],
    Field(("llm", "local", "model"), "Local model (Ollama)", "text", "models"),
    Field(("llm", "local", "base_url"), "Local model URL", "text", "models"),
    *[Field(("llm", "routing", t), f"Run “{t.replace('_', ' ')}” on", "select", "models",
            options=(("claude", "Claude"), ("local", "Local model")))
      for t in ("angles", "script", "factcheck", "titles", "source_discovery")],
    Field(("embeddings", "backend"), "Embeddings backend", "select", "models",
          options=(("sentence_transformers", "Multilingual model on the GPU"), ("hashing", "Hashing (tests only)"))),
    Field(("embeddings", "model"), "Embeddings model", "text", "models"),
    Field(("embeddings", "similarity_reject_threshold"), "Reject scripts more similar than", "float", "models",
          "0.85 or stricter (rule 3).", min=0.5, max=0.85),
    Field(("embeddings", "similarity_window"), "Compare against the last N scripts", "int", "models", min=5, max=200),
    # Voice & media
    Field(("voice", "target_lufs"), "Loudness target (LUFS)", "float", "media", "YouTube normalises to about -14.",
          min=-24, max=-9),
    Field(("voice", "true_peak_db"), "True peak ceiling (dBTP)", "float", "media", min=-6, max=0),
    Field(("voice", "highpass_hz"), "High-pass filter (Hz)", "int", "media", min=20, max=200),
    Field(("voice", "noise_reduction_db"), "Noise reduction (dB)", "int", "media", min=0, max=40),
    Field(("voice", "whisper_model"), "Whisper model", "select", "media",
          options=_opts("large-v3", "large-v3-turbo", "medium", "small")),
    Field(("voice", "whisper_device"), "Whisper device", "select", "media", options=_opts("cuda", "cpu")),
    Field(("voice", "whisper_compute_type"), "Whisper precision", "select", "media",
          options=_opts("float16", "int8_float16", "int8")),
    Field(("voice", "inbox_dir"), "Recording inbox folder", "text", "media"),
    Field(("music", "bed_db"), "Music bed level (dB)", "float", "media", min=-40, max=-10),
    Field(("music", "duck"), "Duck music under the voice", "bool", "media"),
]
BY_KEY = {f.key: f for f in FIELDS}


# --------------------------------------------------------------------------- config.yaml

def _yaml() -> YAML:
    y = YAML()
    y.preserve_quotes = True
    y.width = 4096
    y.indent(mapping=2, sequence=4, offset=2)
    return y


def load_doc(path: Path | None = None):
    with open(path or settings.config_path(), encoding="utf-8") as fh:
        return _yaml().load(fh)


def to_plain(doc) -> dict:
    return json.loads(json.dumps(doc, default=str))


def get(doc, path: tuple[str, ...]) -> Any:
    cur = doc
    for p in path:
        cur = cur[p]
    return cur


def set_value(doc, path: tuple[str, ...], value: Any) -> None:
    parent = get(doc, path[:-1])
    old = parent.get(path[-1])
    if isinstance(value, list):
        seq = CommentedSeq(value)
        if isinstance(old, CommentedSeq) and old.fa.flow_style():
            seq.fa.set_flow_style()
        value = seq
    parent[path[-1]] = value


def display(doc, f: Field) -> Any:
    v = get(doc, f.path)
    if f.kind in {"lines"}:
        return "\n".join(str(x) for x in v)
    if f.kind == "csv":
        return ", ".join(str(x) for x in v)
    return v


def parse(f: Field, raw: list[str]) -> Any:
    """raw: every value the form sent for this field (several for checkboxes)."""
    s = (raw[-1] if raw else "").strip()
    if f.kind == "bool":
        return bool(raw) and raw[-1] in {"on", "true", "1"}
    if f.kind in {"days", "multi"}:
        allowed = DAYS if f.kind == "days" else [v for v, _ in f.options]
        bad = [x for x in raw if x not in allowed]
        if bad:
            raise FieldError(f"{f.label}: unknown value {bad[0]!r}")
        return [x for x in allowed if x in raw]
    if f.kind == "lines":
        return [ln.strip() for ln in s.splitlines() if ln.strip()]
    if f.kind == "csv":
        items = [x.strip() for x in s.split(",") if x.strip()]
        return [x.upper() for x in items] if f.upper else items
    if f.kind in {"int", "float"}:
        try:
            num = int(s) if f.kind == "int" else float(s)
        except ValueError:
            raise FieldError(f"{f.label}: “{s}” is not a {'whole ' if f.kind == 'int' else ''}number") from None
        if f.min is not None and num < f.min or f.max is not None and num > f.max:
            raise FieldError(f"{f.label}: must be between {f.min:g} and {f.max:g}")
        return num
    if f.kind == "select":
        if s not in {v for v, _ in f.options}:
            raise FieldError(f"{f.label}: choose one of the listed options")
        return s
    if f.kind == "time":
        if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", s):
            raise FieldError(f"{f.label}: use HH:MM, 24-hour")
        return s
    if not s and f.kind == "text":
        raise FieldError(f"{f.label}: can't be empty")
    return s


@dataclass
class Result:
    ok: bool
    changed: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def apply_form(section: str, form: dict[str, list[str]], path: Path | None = None) -> Result:
    doc = load_doc(path)
    res = Result(ok=False)
    for f in (x for x in FIELDS if x.section == section and not x.readonly):
        raw = form.get(f.key, [])
        if f.kind not in {"bool", "days", "multi"} and not raw:
            continue  # field not on the submitted form
        try:
            value = parse(f, raw)
        except FieldError as exc:
            res.errors.append(str(exc))
            continue
        if to_plain({"v": get(doc, f.path)})["v"] != value:
            set_value(doc, f.path, value)
            res.changed.append(f.label)
            if f.path[0] == "choices":
                label = choices.QUESTIONS[f.path[1]]["options"].get(value, "")
                get(doc, f.path[:-1]).yaml_add_eol_comment(label, f.path[1], column=25)
                for p, implied in choices.EFFECTS.get(f.path[1], {}).get(value, {}).items():
                    if to_plain({"v": get(doc, p)})["v"] != implied:
                        set_value(doc, p, implied)
                        res.notes.append(f"{f.label} = {value} also set {'.'.join(p)} to {implied}")
    if res.errors:
        return res
    return _finish(doc, res, path)


def apply_yaml(text: str, path: Path | None = None) -> Result:
    res = Result(ok=False)
    try:
        doc = _yaml().load(text)
    except YAMLError as exc:
        res.errors.append(f"YAML syntax error: {exc}")
        return res
    if not isinstance(doc, dict):
        res.errors.append("config.yaml must be a mapping at the top level")
        return res
    res.changed.append("config.yaml (raw edit)")
    return _finish(doc, res, path)


def _finish(doc, res: Result, path: Path | None) -> Result:
    try:
        problems = settings.validate(settings.Cfg(to_plain(doc)))
    except (KeyError, TypeError) as exc:
        problems = [f"missing or malformed setting: {exc}"]
    if problems:
        res.errors += problems
        return res
    if res.changed:
        buf = io.StringIO()
        _yaml().dump(doc, buf)
        write_in_place(path or settings.config_path(), buf.getvalue())
        settings.load.cache_clear()
    res.ok = True
    return res


def raw_yaml(path: Path | None = None) -> str:
    return Path(path or settings.config_path()).read_text(encoding="utf-8")


# --------------------------------------------------------------------------- .env

def read_env(path: Path | None = None) -> dict[str, str]:
    p = Path(path or settings.env_path())
    return {k: (v or "") for k, v in dotenv_values(p).items()} if p.exists() else {}


def _quote(value: str) -> str:
    if value == "" or re.fullmatch(r"[A-Za-z0-9_\-.:/@+=,]+", value):
        return value
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def render_env(values: dict[str, str], example: bool = False) -> str:
    lines = ["# The Why Ledger pipeline: keys and secrets. Edit with `make settings` or by hand.",
             "# This file is git-ignored; secrets live nowhere else (rule 10)." if not example else
             "# Copy to .env (or use `make settings`). .env is git-ignored; secrets live nowhere else (rule 10).",
             "# docs/ACCOUNTS.md explains where each value comes from.", ""]
    for group, ks in keys.groups():
        lines.append(f"# --- {group} " + "-" * max(3, 60 - len(group)))
        for k in ks:
            tag = {1: "Phase 1", 2: "Phase 2", 0: "infrastructure"}[k.phase]
            lines.append(f"# {k.label} ({tag}{', required' if k.required else ''}).{' ' + k.help if k.help else ''}")
            value = k.default if example else values.get(k.name, k.default if k.name not in values else "")
            lines.append(f"{k.name}={_quote(value)}")
        lines.append("")
    extra = {k: v for k, v in values.items() if k not in keys.BY_NAME}
    if extra and not example:
        lines.append("# --- Other (not used by the pipeline) " + "-" * 23)
        lines += [f"{k}={_quote(v)}" for k, v in extra.items()]
        lines.append("")
    return "\n".join(lines)


@dataclass
class EnvResult:
    ok: bool
    changed: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


def update_env(updates: dict[str, str | None], path: Path | None = None) -> EnvResult:
    """updates: name -> new value; None clears it; names not listed keep their value."""
    p = Path(path or settings.env_path())
    current = read_env(p)
    res = EnvResult(ok=False)
    for name, value in updates.items():
        if name not in keys.BY_NAME:
            res.errors.append(f"unknown key {name}")
            continue
        if value is not None and ("\n" in value or "\r" in value):
            res.errors.append(f"{keys.BY_NAME[name].label}: must be a single line")
            continue
        new = "" if value is None else value.strip()
        if new and not keys.looks_valid(name, new):
            res.warnings.append(f"{keys.BY_NAME[name].label} doesn't look like the usual format; saved anyway")
        if current.get(name, "") != new:
            current[name] = new
            res.changed.append(keys.BY_NAME[name].label)
    if res.errors:
        return res
    if res.changed or not p.exists():
        write_in_place(p, render_env(current), private=True)
        for name in updates:
            os.environ.pop(name, None)  # this process re-reads the file; services need a restart
    res.ok = True
    return res


# --------------------------------------------------------------------------- files

def backups_dir() -> Path:
    d = settings.path(settings.read()["paths"]["data_dir"], "backups")
    d.mkdir(parents=True, exist_ok=True)
    return d


def write_in_place(path: Path, text: str, private: bool = False) -> None:
    path = Path(path)
    if path.exists():
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        bak = backups_dir() / f"{path.name}.{stamp}"
        bak.write_bytes(path.read_bytes())
        if private:
            os.chmod(bak, stat.S_IRUSR | stat.S_IWUSR)
        old = sorted(backups_dir().glob(f"{path.name}.*"))
        for stale in old[:-MAX_BACKUPS]:
            stale.unlink(missing_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600 if private else 0o644)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(text)
        fh.flush()
        os.fsync(fh.fileno())
    if private:
        os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)
