"""LLM access: Claude for quality-critical steps, a local Ollama model for cheap ones.

Every Claude call is metered into llm_usage and refused once the month-to-date spend
reaches llm.claude_hard_stop_usd. In dry-run mode, calls return fixtures from
pipeline/fixtures/<task>.json and cost nothing.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import func

from pipeline import db, logs, settings
from pipeline.db import LlmUsage, select

log = logs.get(__name__)
FIXTURES = Path(__file__).parent / "fixtures"


class BudgetExceeded(RuntimeError):
    pass


class LlmError(RuntimeError):
    pass


def dry_run() -> bool:
    return os.environ.get("PIPELINE_DRY_RUN") == "1"


def set_dry_run(on: bool) -> None:
    os.environ["PIPELINE_DRY_RUN"] = "1" if on else "0"


def fixture(task: str) -> Any:
    with open(FIXTURES / f"{task}.json", encoding="utf-8") as fh:
        return json.load(fh)


def month_to_date_usd() -> float:
    start = db.utcnow().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    with db.session() as s:
        total = s.scalar(select(func.coalesce(func.sum(LlmUsage.cost_usd), 0.0)).where(LlmUsage.ts >= start))
    return float(total or 0.0)


def cost_usd(usage: dict, web_searches: int = 0) -> float:
    p = settings.load()["llm"]["claude"]["price_per_mtok"]
    per_search = settings.load()["llm"]["claude"]["web_search_price_per_1k"] / 1000
    return (
        usage.get("input_tokens", 0) * p["input"]
        + usage.get("output_tokens", 0) * p["output"]
        + usage.get("cache_read_input_tokens", 0) * p["cache_read"]
        + usage.get("cache_creation_input_tokens", 0) * p["cache_write"]
    ) / 1_000_000 + web_searches * per_search


def _record(task: str, provider: str, model: str, usage: dict, video_id: str | None,
            web_searches: int = 0, request_id: str = "") -> float:
    cost = cost_usd(usage, web_searches) if provider == "claude" else 0.0
    with db.session() as s:
        s.add(LlmUsage(
            task=task, provider=provider, model=model, video_id=video_id,
            input_tokens=usage.get("input_tokens", 0), output_tokens=usage.get("output_tokens", 0),
            cache_read_tokens=usage.get("cache_read_input_tokens", 0),
            cache_write_tokens=usage.get("cache_creation_input_tokens", 0),
            web_searches=web_searches, cost_usd=cost, request_id=request_id,
        ))
    return cost


def _client():
    import anthropic

    return anthropic.Anthropic(api_key=settings.secret("ANTHROPIC_API_KEY"), max_retries=4)


def _usage_dict(usage: Any) -> dict:
    return {k: getattr(usage, k, 0) or 0 for k in
            ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")}


def _web_searches(usage: Any) -> int:
    stu = getattr(usage, "server_tool_use", None)
    return int(getattr(stu, "web_search_requests", 0) or 0) if stu else 0


def _has_cache_breakpoint(content: list | str) -> bool:
    return isinstance(content, list) and any(isinstance(b, dict) and "cache_control" in b for b in content)


def _check_budget() -> None:
    cap = settings.load()["llm"]["claude_hard_stop_usd"]
    spent = month_to_date_usd()
    if spent >= cap:
        raise BudgetExceeded(f"Claude month-to-date spend ${spent:.2f} reached the ${cap} hard stop")


def claude(task: str, *, system: str | list, content: list | str, effort: str,
           schema: dict | None = None, tools: list | None = None, video_id: str | None = None,
           max_tokens: int = 64000) -> Any:
    """One Claude request. Returns parsed JSON when `schema` is given, else the final message."""
    if dry_run():
        return fixture(task)
    _check_budget()
    cfg = settings.load()["llm"]["claude"]
    kwargs: dict[str, Any] = dict(
        model=cfg["model"],
        max_tokens=max_tokens,
        system=system,
        messages=[{"role": "user", "content": content}],
        output_config={"effort": effort},
    )
    if not _has_cache_breakpoint(content):
        kwargs["cache_control"] = {"type": "ephemeral"}
    if schema is not None:
        kwargs["output_config"]["format"] = {"type": "json_schema", "schema": schema}
    if tools:
        kwargs["tools"] = tools
    if cfg.get("use_server_fallbacks", True):
        kwargs["betas"] = ["server-side-fallback-2026-07-01"]
        kwargs["fallbacks"] = "default"

    import anthropic

    try:
        with _client().beta.messages.stream(**kwargs) as stream:
            msg = stream.get_final_message()
    except anthropic.BadRequestError as exc:
        raise LlmError(f"{task}: request rejected: {exc.message}") from exc
    except (anthropic.RateLimitError, anthropic.APIConnectionError, anthropic.InternalServerError) as exc:
        raise LlmError(f"{task}: transient API failure, will retry: {exc}") from exc

    cost = _record(task, "claude", msg.model, _usage_dict(msg.usage), video_id,
                   _web_searches(msg.usage), getattr(msg, "_request_id", "") or "")
    log.info("claude %s: %s in / %s out, $%.4f", task, msg.usage.input_tokens, msg.usage.output_tokens, cost)

    if msg.stop_reason == "refusal":
        cat = getattr(msg.stop_details, "category", None) if msg.stop_details else None
        raise LlmError(f"{task}: model declined (category={cat}); flagged for human review")
    if msg.stop_reason == "max_tokens":
        raise LlmError(f"{task}: output truncated at max_tokens")
    if schema is None:
        return msg
    text = next((b.text for b in msg.content if b.type == "text"), "")
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise LlmError(f"{task}: response was not valid JSON") from exc


def local(task: str, *, prompt: str, schema: dict, video_id: str | None = None, timeout: float = 180) -> Any:
    """Local Ollama model with JSON-schema constrained output."""
    if dry_run():
        return fixture(task)
    cfg = settings.load()["llm"]["local"]
    base = os.environ.get("OLLAMA_BASE_URL", cfg["base_url"])
    resp = httpx.post(f"{base}/api/chat", timeout=timeout, json={
        "model": cfg["model"],
        "messages": [{"role": "user", "content": prompt}],
        "format": schema,
        "stream": False,
        "options": {"temperature": 0.4},
    })
    resp.raise_for_status()
    data = resp.json()
    _record(task, "local", cfg["model"], {"input_tokens": data.get("prompt_eval_count", 0),
                                          "output_tokens": data.get("eval_count", 0)}, video_id)
    try:
        return json.loads(data["message"]["content"])
    except (KeyError, json.JSONDecodeError) as exc:
        raise LlmError(f"{task}: local model returned invalid JSON") from exc


def route(task: str) -> str:
    return settings.load()["llm"]["routing"].get(task, "claude")
