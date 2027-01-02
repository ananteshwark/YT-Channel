"""LLM access. Each task (script, fact-check, angles, translation) goes to the provider named in
llm.routing: Claude, a local Ollama model on the 3090, or a free/low-cost OpenAI-compatible API
(Gemini, Groq, OpenRouter, or your own server). Options and costs: docs/FREE_OPTIONS.md.

Every call is logged in llm_usage; Claude calls are refused once the month-to-date spend reaches
llm.claude_hard_stop_usd. In dry-run mode, calls return fixtures from pipeline/fixtures/<task>.json.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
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


# ------------------------------------------------------------------------------------------
# Provider routing: every task goes to the provider set in llm.routing (Claude, the local
# model, or a free/low-cost OpenAI-compatible API). Non-Claude answers are validated against
# the same JSON schema, so a weaker model can't slip a malformed script past the checks.

HEAVY_TASKS = {"script", "factcheck", "translation"}
KEY_ENV = {"gemini": "GEMINI_API_KEY", "groq": "GROQ_API_KEY", "openrouter": "OPENROUTER_API_KEY",
           "custom": "OPENAI_COMPAT_API_KEY"}
CHARS_PER_TOKEN = 3.2      # conservative for English prose + JSON


def route(task: str) -> str:
    return settings.load()["llm"]["routing"].get(task, "local")


def complete(task: str, *, system: str, content: list | str, schema: dict, effort: str = "medium",
             video_id: str | None = None, max_tokens: int = 64000) -> dict:
    """Structured (JSON) completion on whichever provider llm.routing names for this task."""
    if dry_run():
        return fixture(task)
    provider = route(task)
    if provider == "claude":
        return claude(task, system=system, content=content, effort=effort, schema=schema, video_id=video_id,
                      max_tokens=max_tokens)
    cfg = settings.load()["llm"]
    if provider == "local":
        context = cfg["local"]["num_ctx"]
        out_tokens = min(max_tokens, 12000 if task in HEAVY_TASKS else 2000)
    else:
        context = cfg["hosted"][provider]["context_tokens"]
        out_tokens = min(max_tokens, 16000)
    user = flatten(content, budget_chars=int((context - out_tokens - 2500) * CHARS_PER_TOKEN), task=task)
    if provider == "local":
        result = _ollama(task, system, user, schema, out_tokens, video_id)
    else:
        result = _openai_compatible(provider, task, system, user, schema, out_tokens, video_id)
    validate_output(task, result, schema)
    return result


def flatten(content: list | str, budget_chars: int, task: str = "") -> str:
    """Claude-style content blocks -> one text prompt. Source documents are trimmed evenly to fit."""
    if isinstance(content, str):
        return content
    docs = [b for b in content if b.get("type") == "document"]
    texts = [b["text"] for b in content if b.get("type") == "text"]
    fixed = sum(len(t) for t in texts) + 200 * len(docs)
    room = max(budget_chars - fixed, 2000 * max(len(docs), 1))
    total = sum(len(d["source"]["data"]) for d in docs)
    share = room // max(len(docs), 1)
    if total > room:
        log.warning("%s: sources trimmed from %d to ~%d characters to fit the model's context", task, total, room)
    parts = []
    for d in docs:
        data = d["source"]["data"]
        if total > room and len(data) > share:
            data = data[:share] + " […]"
        parts.append(f'<document title="{d.get("title", "")}" {d.get("context", "")}>\n{data}\n</document>')
    return "\n\n".join(parts + texts)


def validate_output(task: str, result: Any, schema: dict) -> None:
    import jsonschema

    try:
        jsonschema.validate(result, schema)
    except jsonschema.ValidationError as exc:
        where = "/".join(str(p) for p in exc.absolute_path) or "top level"
        raise LlmError(f"{task}: model output didn't match the schema at {where}: {exc.message[:200]}") from exc


def _parse_json(task: str, text: str) -> Any:
    text = text.strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[1] if "\n" in text else text
        text = text.rsplit("```", 1)[0]
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise LlmError(f"{task}: response was not valid JSON") from exc


def _ensure_nvidia_server(base: str) -> None:
    """Start the optional Windows loopback instance without changing desktop Ollama."""
    if (os.name != "nt" or base != "http://127.0.0.1:11435"
            or os.environ.get("PIPELINE_NVIDIA_OLLAMA") != "1"):
        return
    with httpx.Client(timeout=15, trust_env=False) as client:
        try:
            client.get(base + "/api/version").raise_for_status()
            return
        except httpx.ConnectError:
            pass
        exe = shutil.which("ollama.exe")
        if not exe:
            raise LlmError("Cannot find ollama.exe on PATH")
        env = dict(os.environ, OLLAMA_HOST="127.0.0.1:11435", CUDA_VISIBLE_DEVICES="0",
                   HIP_VISIBLE_DEVICES="-1", ROCR_VISIBLE_DEVICES="-1", OLLAMA_VULKAN="0")
        for key in settings.SECRET_NAMES:
            env.pop(key, None)
        server = subprocess.Popen([exe, "serve"], env=env, creationflags=subprocess.CREATE_NO_WINDOW,
                                  stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(60):
            time.sleep(0.5)
            try:
                client.get(base + "/api/version").raise_for_status()
                return
            except (httpx.ConnectError, httpx.ReadTimeout):
                if server.poll() is not None:
                    break
        raise LlmError("Dedicated NVIDIA Ollama server did not start on port 11435")


def _ollama(task: str, system: str, user: str, schema: dict, out_tokens: int, video_id: str | None) -> Any:
    cfg = settings.load()["llm"]["local"]
    base = (os.environ.get("OLLAMA_BASE_URL") or cfg["base_url"]).rstrip("/")
    _ensure_nvidia_server(base)
    model = cfg["heavy_model"] if task in HEAVY_TASKS else cfg["model"]
    body: dict[str, Any] = {
        "model": model,
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        "format": schema,
        "stream": True,
        "keep_alive": cfg.get("keep_alive", "5m"),
        "options": {"temperature": 0.3, "num_ctx": cfg["num_ctx"], "num_predict": out_tokens},
    }
    if cfg.get("think") or model.lower().startswith("qwen3"):
        body["think"] = bool(cfg.get("think"))
    # HTTPX read timeout applies to inactivity between chunks, not total generation time.
    timeout = httpx.Timeout(60, connect=15, read=float(cfg.get("read_timeout_seconds", 3600)))
    parts = []
    try:
        with httpx.stream("POST", f"{base}/api/chat", timeout=timeout, json=body) as resp:
            if resp.status_code == 404:
                raise LlmError(f"{task}: model {model} isn't pulled; run `ollama pull {model}`")
            if resp.is_error:
                raise LlmError(f"{task}: local model server returned {resp.status_code}")
            for line in resp.iter_lines():
                if not line.strip():
                    continue
                data = json.loads(line)
                if data.get("error"):
                    raise LlmError(f"{task}: Ollama error: {str(data['error'])[:300]}")
                parts.append(data.get("message", {}).get("content", ""))
                if data.get("done"):
                    break
            else:
                raise LlmError(f"{task}: Ollama stream ended before completion")
    except httpx.ReadTimeout as exc:
        raise LlmError(f"{task}: no data from Ollama for {timeout.read:g} seconds") from exc
    except httpx.HTTPError as exc:
        raise LlmError(f"{task}: Ollama connection failed: {type(exc).__name__}") from exc
    except (json.JSONDecodeError, AttributeError) as exc:
        raise LlmError(f"{task}: invalid Ollama stream") from exc
    _record(task, "local", model, {"input_tokens": data.get("prompt_eval_count", 0),
                                   "output_tokens": data.get("eval_count", 0)}, video_id)
    if data.get("done_reason") == "length":
        raise LlmError(f"{task}: local model ran out of room (num_ctx/num_predict); raise llm.local.num_ctx")
    return _parse_json(task, "".join(parts))


def _openai_compatible(provider: str, task: str, system: str, user: str, schema: dict, out_tokens: int,
                       video_id: str | None) -> Any:
    cfg = settings.load()["llm"]["hosted"][provider]
    key = settings.secret(KEY_ENV[provider], required=provider != "custom") or ""
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    if provider == "openrouter":
        headers["X-Title"] = "The Why Ledger pipeline"
    messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
    body: dict[str, Any] = {"model": cfg["model"], "messages": messages, "max_tokens": out_tokens, "temperature": 0.3,
                            "response_format": {"type": "json_schema",
                                                "json_schema": {"name": task, "schema": schema, "strict": True}}}
    url = cfg["base_url"].rstrip("/") + "/chat/completions"
    try:
        resp = httpx.post(url, headers=headers, json=body, timeout=600)
        if resp.status_code == 400 and "response_format" in resp.text:
            # Some models only do JSON mode: ask for the schema in the prompt instead.
            body["response_format"] = {"type": "json_object"}
            body["messages"] = messages + [{"role": "user", "content": "Reply with JSON only, matching this JSON "
                                            "schema exactly:\n" + json.dumps(schema)}]
            resp = httpx.post(url, headers=headers, json=body, timeout=600)
    except httpx.HTTPError as exc:
        raise LlmError(f"{task}: {provider} unreachable: {exc}") from exc
    if resp.status_code == 429:
        raise LlmError(f"{task}: {provider} free-tier rate limit reached; will retry later")
    if resp.status_code >= 400:
        raise LlmError(f"{task}: {provider} returned {resp.status_code}: {resp.text[:300]}")
    data = resp.json()
    usage = data.get("usage") or {}
    _record(task, provider, data.get("model") or cfg["model"],
            {"input_tokens": usage.get("prompt_tokens", 0), "output_tokens": usage.get("completion_tokens", 0)},
            video_id)
    choice = (data.get("choices") or [{}])[0]
    if choice.get("finish_reason") == "length":
        raise LlmError(f"{task}: {provider} output was cut off at max_tokens")
    return _parse_json(task, (choice.get("message") or {}).get("content") or "")
