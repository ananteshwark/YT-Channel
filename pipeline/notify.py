"""Outbound Telegram messages from the worker (sync, via the Bot API over HTTPS).

The interactive side (buttons, replies, file uploads) lives in stages/approval/bot.py.
In dry-run mode nothing is sent; the message is printed instead.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import httpx

from pipeline import llm, logs, settings

log = logs.get(__name__)
MAX_TEXT = 4000
MAX_UPLOAD_BYTES = 49 * 1024 * 1024   # Bot API upload limit is 50 MB


def _url(method: str) -> str:
    return f"https://api.telegram.org/bot{settings.secret('TELEGRAM_BOT_TOKEN')}/{method}"


def chat_id() -> str:
    cid = os.environ.get("TELEGRAM_CHAT_ID")
    if not cid:
        raise settings.ConfigError("TELEGRAM_CHAT_ID is missing from .env")
    return cid


def keyboard(rows: list[list[tuple[str, str]]]) -> dict:
    """rows of (label, callback_data). callback_data must be <= 64 bytes."""
    for row in rows:
        for _, data in row:
            if len(data.encode()) > 64:
                raise ValueError(f"callback_data too long: {data}")
    return {"inline_keyboard": [[{"text": t, "callback_data": d} for t, d in row] for row in rows]}


def _call(method: str, data: dict, files: dict | None = None) -> dict:
    if llm.dry_run():
        print(f"[telegram dry-run] {method}: {json.dumps(data, ensure_ascii=False, default=str)[:3000]}")
        return {"message_id": 0}
    if not files:
        resp = httpx.post(_url(method), json=data, timeout=60)
    else:
        if "reply_markup" in data:
            data = {**data, "reply_markup": json.dumps(data["reply_markup"])}
        resp = httpx.post(_url(method), data=data, files=files, timeout=300)
    body = resp.json()
    if not body.get("ok"):
        raise RuntimeError(f"telegram {method} failed: {body.get('description')}")
    return body["result"]


def send(text: str, buttons: list[list[tuple[str, str]]] | None = None) -> int:
    chunks = [text[i:i + MAX_TEXT] for i in range(0, len(text), MAX_TEXT)] or [""]
    msg_id = 0
    for n, chunk in enumerate(chunks):
        data: dict = {"chat_id": chat_id() if not llm.dry_run() else "dry", "text": chunk,
                      "disable_web_page_preview": True}
        if buttons and n == len(chunks) - 1:
            data["reply_markup"] = keyboard(buttons)
        msg_id = _call("sendMessage", data).get("message_id", 0)
    return msg_id


def send_file(path: Path, caption: str = "", buttons=None, as_video: bool = False) -> int:
    if not llm.dry_run() and path.stat().st_size > MAX_UPLOAD_BYTES:
        return send(f"{caption}\n\n(file too large for Telegram: {path})", buttons)
    method, field = ("sendVideo", "video") if as_video else ("sendDocument", "document")
    data: dict = {"chat_id": chat_id() if not llm.dry_run() else "dry", "caption": caption[:1024]}
    if buttons:
        data["reply_markup"] = keyboard(buttons)
    if llm.dry_run():
        return _call(method, {**data, field: str(path)}).get("message_id", 0)
    with open(path, "rb") as fh:
        return _call(method, data, files={field: (path.name, fh)}).get("message_id", 0)


def alert(text: str) -> None:
    """Failure alerts. Never raises: alerting must not crash the caller."""
    try:
        send("⚠️ " + logs.redact(text))
    except Exception as exc:  # noqa: BLE001
        log.error("could not send alert: %s", exc)
