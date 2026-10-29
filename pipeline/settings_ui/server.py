"""Local settings page: http://127.0.0.1:8787

Security model (this page handles your API keys):
- binds to 127.0.0.1 by default; reach it from another device with an SSH tunnel
  (`ssh -L 8787:127.0.0.1:8787 your-box`) rather than opening it to the network;
- needs the access link printed at start-up (random token in data/settings_ui.token, 0600);
  the link sets an HttpOnly, SameSite=Strict cookie and the token leaves the URL;
- every POST carries a CSRF token; the Host header must be one we expect (blocks DNS rebinding);
- saved secrets are never sent back to the browser, only "set · ends …abcd".
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import stat
import sys
import uuid
from http import HTTPStatus
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlparse

from pipeline import keys, logs, settings
from pipeline.settings_ui import checks, page, store

log = logs.get(__name__)
COOKIE = "wl_settings"
MAX_BODY = 2 * 1024 * 1024
TABS = {t for t, _ in page.NAV}


def token_path() -> Path:
    return settings.path(settings.read()["paths"]["data_dir"], "settings_ui.token")


def load_or_create_token() -> str:
    p = token_path()
    if p.exists():
        return p.read_text().strip()
    p.parent.mkdir(parents=True, exist_ok=True)
    tok = secrets.token_urlsafe(32)
    fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, stat.S_IRUSR | stat.S_IWUSR)
    with os.fdopen(fd, "w") as fh:
        fh.write(tok)
    return tok


class App:
    def __init__(self, token: str, allowed_hosts: set[str]):
        self.token = token
        self.allowed_hosts = allowed_hosts
        self.csrf = hmac.new(token.encode(), b"csrf", hashlib.sha256).hexdigest()
        self.flashes: dict[str, dict] = {}

    def flash(self, data: dict) -> str:
        fid = uuid.uuid4().hex
        self.flashes[fid] = data
        if len(self.flashes) > 50:
            self.flashes.pop(next(iter(self.flashes)))
        return fid


def _spend() -> str:
    try:
        from pipeline import db, llm

        db.init()
        cap = settings.read()["llm"]["claude_hard_stop_usd"]
        return f"${llm.month_to_date_usd():.2f} this month (stops at ${cap:g})"
    except Exception as exc:  # noqa: BLE001 - status is informational
        return f"unavailable ({exc.__class__.__name__})"


def make_handler(app: App):
    class Handler(BaseHTTPRequestHandler):
        server_version = "WhyLedgerSettings"
        sys_version = ""

        def log_message(self, fmt, *args):  # keep tokens out of access logs
            log.info("%s %s", self.command, urlparse(self.path).path)

        # ---------------------------------------------------------------- helpers
        def _security_headers(self, nonce: str = ""):
            csp = ("default-src 'none'; img-src 'self'; connect-src 'self'; form-action 'self'; "
                   "frame-ancestors 'none'; base-uri 'none'")
            if nonce:
                csp += f"; script-src 'nonce-{nonce}'; style-src 'nonce-{nonce}'"
            self.send_header("Content-Security-Policy", csp)
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Cache-Control", "no-store")

        def _send(self, status: int, body: str, ctype="text/html; charset=utf-8", nonce="", headers=None):
            data = body.encode()
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            self._security_headers(nonce)
            self.end_headers()
            self.wfile.write(data)

        def _json(self, obj: dict, status: int = 200):
            self._send(status, json.dumps(obj), "application/json")

        def _redirect(self, location: str, cookie: str | None = None):
            self.send_response(HTTPStatus.SEE_OTHER)
            self.send_header("Location", location)
            if cookie:
                self.send_header("Set-Cookie", cookie)
            self._security_headers()
            self.send_header("Content-Length", "0")
            self.end_headers()

        def _host_ok(self) -> bool:
            return self.headers.get("Host", "") in app.allowed_hosts

        def _authed(self) -> bool:
            c = SimpleCookie(self.headers.get("Cookie", ""))
            return COOKIE in c and hmac.compare_digest(c[COOKIE].value, app.token)

        def _form(self) -> dict[str, list[str]] | None:
            length = int(self.headers.get("Content-Length") or 0)
            if length > MAX_BODY:
                return None
            return parse_qs(self.rfile.read(length).decode("utf-8", "replace"), keep_blank_values=True)

        def _csrf_ok(self, form: dict) -> bool:
            sent = self.headers.get("X-CSRF") or (form.get("csrf") or [""])[0]
            return hmac.compare_digest(sent, app.csrf)

        def _deny(self, status: int, text: str):
            nonce = secrets.token_urlsafe(16)
            self._send(status, f"<!doctype html><meta charset=utf-8><title>Pipeline Settings</title>"
                               f"<style nonce='{nonce}'>body{{font:16px system-ui;margin:40px}}</style><p>{text}</p>",
                       nonce=nonce)

        # ---------------------------------------------------------------- GET
        def do_GET(self):
            if not self._host_ok():
                return self._deny(HTTPStatus.MISDIRECTED_REQUEST, "Unexpected Host header. Start the page with "
                                  "--allow-host if you use a tunnel or a different name.")
            url = urlparse(self.path)
            q = parse_qs(url.query)
            if "token" in q:
                if hmac.compare_digest(q["token"][0], app.token):
                    cookie = f"{COOKIE}={app.token}; HttpOnly; SameSite=Strict; Path=/"
                    return self._redirect("/", cookie)
                return self._deny(HTTPStatus.FORBIDDEN, "That access link is wrong or out of date.")
            if url.path != "/":
                return self._deny(HTTPStatus.NOT_FOUND, "Not found.")
            if not self._authed():
                return self._deny(HTTPStatus.UNAUTHORIZED, "Open the access link printed in the terminal "
                                  "(run <code>make settings</code> again to see it).")
            tab = q.get("tab", ["keys"])[0]
            tab = tab if tab in TABS else "keys"
            flash = app.flashes.pop(q.get("flash", [""])[0], None)
            env = store.read_env()
            logs.register_secrets(env.get(n) for n in keys.secret_names())
            nonce = secrets.token_urlsafe(16)
            html = page.render(doc=store.load_doc(), cfg=settings.read(), env=env, raw_yaml=store.raw_yaml(),
                               csrf=app.csrf, nonce=nonce, tab=tab, flash=flash, spend=_spend())
            self._send(HTTPStatus.OK, html, nonce=nonce)

        # ---------------------------------------------------------------- POST
        def do_POST(self):
            if not self._host_ok():
                return self._json({"ok": False, "message": "unexpected Host"}, HTTPStatus.MISDIRECTED_REQUEST)
            if not self._authed():
                return self._json({"ok": False, "message": "not signed in"}, HTTPStatus.UNAUTHORIZED)
            form = self._form()
            if form is None:
                return self._json({"ok": False, "message": "request too large"}, HTTPStatus.REQUEST_ENTITY_TOO_LARGE)
            if not self._csrf_ok(form):
                return self._json({"ok": False, "message": "stale page: reload and try again"}, HTTPStatus.FORBIDDEN)
            path = urlparse(self.path).path
            env_before = store.read_env()
            logs.register_secrets(env_before.get(n) for n in keys.secret_names())

            if path.startswith("/api/check/"):
                return self._json(checks.run(path.removeprefix("/api/check/")))
            if path == "/api/telegram/chats":
                return self._json(checks.telegram_find_chats())
            if path == "/api/telegram/use-chat":
                chat = (form.get("chat_id") or [""])[0]
                r = store.update_env({"TELEGRAM_CHAT_ID": chat})
                ok = r.ok and not r.warnings
                return self._json({"ok": ok, "message": "Saved. Restart the services to apply." if ok
                                   else "; ".join(r.errors + r.warnings)})

            if path == "/save/keys":
                updates: dict[str, str | None] = {}
                for k in keys.KEYS:
                    if f"clear.{k.name}" in form:
                        updates[k.name] = None
                        continue
                    raw = (form.get(f"key.{k.name}") or [""])[0].strip()
                    if k.secret and not raw:
                        continue                      # empty secret box = keep
                    if not k.secret and raw == env_before.get(k.name, ""):
                        continue
                    updates[k.name] = raw
                r = store.update_env(updates)
                flash = {"err": r.errors, "warn": r.warnings,
                         "ok": ([f"Saved: {', '.join(r.changed)}.", "Restart the services to apply: make restart"]
                                if r.ok and r.changed else (["Nothing changed."] if r.ok else []))}
                return self._redirect("/?" + urlencode({"tab": "keys", "flash": app.flash(flash)}))

            if path.startswith("/save/section/"):
                section = path.removeprefix("/save/section/")
                if section not in store.SECTIONS:
                    return self._json({"ok": False, "message": "unknown section"}, HTTPStatus.NOT_FOUND)
                r = store.apply_form(section, form)
                return self._redirect("/?" + urlencode({"tab": section, "flash": app.flash(_cfg_flash(r))}))

            if path.startswith("/preset/"):
                r = store.apply_preset(path.removeprefix("/preset/"))
                return self._redirect("/?" + urlencode({"tab": "providers", "flash": app.flash(_cfg_flash(r))}))

            if path == "/save/yaml":
                r = store.apply_yaml((form.get("yaml") or [""])[0])
                return self._redirect("/?" + urlencode({"tab": "advanced", "flash": app.flash(_cfg_flash(r))}))

            return self._json({"ok": False, "message": "not found"}, HTTPStatus.NOT_FOUND)

    return Handler


def _cfg_flash(r: store.Result) -> dict:
    if not r.ok:
        return {"err": r.errors}
    if not r.changed:
        return {"ok": ["Nothing changed."]}
    return {"ok": [f"Saved: {', '.join(r.changed)}.", *r.notes, "Restart the services to apply: make restart"]}


def build(host: str, port: int, extra_hosts: list[str] | None = None, token: str | None = None):
    allowed = {f"127.0.0.1:{port}", f"localhost:{port}", f"[::1]:{port}", *(extra_hosts or [])}
    app = App(token or load_or_create_token(), allowed)
    return ThreadingHTTPServer((host, port), make_handler(app)), app


def access_link(port: int = 8787, token: str | None = None) -> str:
    return f"http://127.0.0.1:{port}/?token={token or load_or_create_token()}"


def serve(host: str = "127.0.0.1", port: int = 8787, extra_hosts: list[str] | None = None) -> None:
    if not settings.env_path().exists():
        store.write_in_place(settings.env_path(), store.render_env({}), private=True)
    httpd, app = build(host, port, extra_hosts)
    if host not in {"127.0.0.1", "localhost", "::1"}:
        log.warning("settings page is listening on %s: anyone who can reach it and has the link can change keys", host)
    # The link is a credential: show it on an interactive terminal only, never in service logs (rule 10).
    if sys.stdout.isatty():
        print(f"\nThe Why Ledger settings page\n  open: {access_link(port, app.token)}\n"
              f"  (from another computer: ssh -L {port}:127.0.0.1:{port} <this-box>, then open the same link)\n"
              "  Ctrl+C to stop.\n", flush=True)
    else:
        log.info("settings page on port %s; get the access link with `make settings-link`", port)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
