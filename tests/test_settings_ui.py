import json
import os
import stat
import threading
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import httpx
import pytest
import respx

from pipeline import choices, keys, settings
from pipeline.settings_ui import checks, server, store

FAKE_ANTHROPIC = "sk-ant-api03-FAKEFAKEFAKEFAKEFAKE1234"


@pytest.fixture
def files(tmp_path, monkeypatch):
    cfg = tmp_path / "config.yaml"
    text = (settings.ROOT / "config.yaml").read_text(encoding="utf-8")
    cfg.write_text(text.replace('data_dir: "data"', f'data_dir: "{(tmp_path / "data").as_posix()}"'), encoding="utf-8")
    env = tmp_path / ".env"
    env.write_text(f"ANTHROPIC_API_KEY={FAKE_ANTHROPIC}\nMY_OWN_VAR=keepme\n", encoding="utf-8")
    monkeypatch.setenv("PIPELINE_CONFIG", str(cfg))
    monkeypatch.setenv("PIPELINE_ENV", str(env))
    return cfg, env


# ------------------------------------------------------------------ registries

def test_env_example_is_generated_from_the_registry():
    assert (settings.ROOT / ".env.example").read_text(encoding="utf-8") == store.render_env({}, example=True)


def test_every_secret_is_redacted_and_every_key_documented():
    assert set(settings.SECRET_NAMES) == {k.name for k in keys.KEYS if k.secret}
    assert "TELEGRAM_CHAT_ID" not in settings.SECRET_NAMES
    assert all(k.help or k.group.startswith("Instagram") for k in keys.KEYS)


def test_every_field_path_exists_in_config():
    doc = store.load_doc(settings.ROOT / "config.yaml")
    for f in store.FIELDS:
        store.get(doc, f.path)  # KeyError = a field pointing at nothing


def test_choice_conflicts_for_current_answers():
    found = choices.conflicts(settings.load()["choices"])
    assert any("Q4 = C" in c for c in found)
    assert not choices.conflicts({"q1_niche": "A", "q4_voice": "B", "q7_budget": "A", "q10_dubs": "A",
                                  "q8_approvals": "A", "q6_length": "A", "q5_cadence": "A"})


# ------------------------------------------------------------------ .env

def test_update_env_keeps_unknown_and_unchanged_keys(files):
    _, env = files
    r = store.update_env({"TELEGRAM_CHAT_ID": "987654321"})
    assert r.ok and r.changed == ["Your Telegram chat ID"]
    values = store.read_env()
    assert values["ANTHROPIC_API_KEY"] == FAKE_ANTHROPIC
    assert values["MY_OWN_VAR"] == "keepme"
    assert values["TELEGRAM_CHAT_ID"] == "987654321"
    if os.name == "posix":
        assert stat.S_IMODE(os.stat(env).st_mode) == 0o600


def test_update_env_clear_warn_and_reject(files):
    assert store.update_env({"ANTHROPIC_API_KEY": None}).ok
    assert store.read_env()["ANTHROPIC_API_KEY"] == ""
    r = store.update_env({"YOUTUBE_API_KEY": "not-a-google-key"})
    assert r.ok and r.warnings
    assert not store.update_env({"YOUTUBE_API_KEY": "a\nEVIL=1"}).ok
    assert "EVIL" not in store.read_env()
    assert not store.update_env({"NOT_A_KEY": "x"}).ok


def test_values_with_spaces_round_trip(files):
    store.update_env({"POSTGRES_PASSWORD": 'pa ss"#word'})
    assert store.read_env()["POSTGRES_PASSWORD"] == 'pa ss"#word'


def test_writes_keep_backups(files, tmp_path):
    store.update_env({"TELEGRAM_CHAT_ID": "1"})
    store.update_env({"TELEGRAM_CHAT_ID": "2"})
    baks = list((tmp_path / "data" / "backups").glob(".env.*"))
    assert len(baks) == 2
    if os.name == "posix":
        assert all(stat.S_IMODE(os.stat(b).st_mode) == 0o600 for b in baks)


# ------------------------------------------------------------------ config.yaml

def _schedule_form(**over):
    form = {"schedule.timezone": ["Asia/Kolkata"], "schedule.trend_research_at": ["07:30"],
            "schedule.initial_publish_time_utc": ["13:30"], "schedule.approval_timeout_hours": ["24"],
            "cadence.long_form_per_week": ["3"], "cadence.long_form_days": ["mon", "wed", "fri"],
            "cadence.shorts_per_day": ["1"], "cadence.reels_per_day": ["1"]}
    form.update({k: v if isinstance(v, list) else [v] for k, v in over.items()})
    return form


def test_form_save_preserves_comments(files):
    cfg, _ = files
    r = store.apply_form("schedule", _schedule_form(**{"schedule.trend_research_at": "06:15"}))
    assert r.ok and r.changed == ["Daily research time"]
    text = cfg.read_text(encoding="utf-8")
    assert 'trend_research_at: "06:15"' in text
    assert "# the ideas card follows as soon as research finishes" in text
    assert "long_form_days: [mon, wed, fri]" in text   # flow style kept


def test_hard_rules_block_saving(files):
    cfg, _ = files
    before = cfg.read_text(encoding="utf-8")
    assert not store.apply_form("schedule", _schedule_form(**{"cadence.shorts_per_day": "3"})).ok
    assert not store.apply_form("schedule", _schedule_form(**{"cadence.long_form_days": ["mon"]})).ok
    assert not store.apply_form("schedule", _schedule_form(**{"schedule.timezone": "Mars/Olympus"})).ok
    r = store.apply_form("models", {"embeddings.similarity_reject_threshold": ["0.95"]})
    assert not r.ok
    assert cfg.read_text(encoding="utf-8") == before


def test_choice_change_applies_its_effects(files):
    cfg, _ = files
    current = store.to_plain(store.load_doc())["choices"]
    form = {f"choices.{q}": [v] for q, v in current.items()}
    form["choices.q6_length"] = ["B"]
    r = store.apply_form("choices", form)
    assert r.ok and any("min_minutes" in n for n in r.notes)
    text = cfg.read_text(encoding="utf-8")
    assert "min_minutes: 15" in text and "15–20 minutes" in text


def test_raw_yaml_is_validated(files):
    cfg, _ = files
    before = cfg.read_text(encoding="utf-8")
    assert not store.apply_yaml("choices: [unclosed").ok
    assert not store.apply_yaml(before.replace("min_sources: 5", "min_sources: 2")).ok
    assert cfg.read_text(encoding="utf-8") == before
    assert store.apply_yaml(before.replace("top_n: 10", "top_n: 8")).ok
    assert "top_n: 8" in cfg.read_text(encoding="utf-8")


# ------------------------------------------------------------------ HTTP server

class Client:
    def __init__(self, base):
        self.base = base
        self.cookie = ""

    def req(self, method, path, data=None, headers=None, host=None):
        body = urllib.parse.urlencode(data, doseq=True).encode() if data is not None else None
        r = urllib.request.Request(self.base + path, data=body, method=method)
        if self.cookie:
            r.add_header("Cookie", self.cookie)
        if host:
            r.add_header("Host", host)
        for k, v in (headers or {}).items():
            r.add_header(k, v)

        class NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, *a, **k):
                return None

        opener = urllib.request.build_opener(NoRedirect)
        try:
            resp = opener.open(r, timeout=10)
        except urllib.error.HTTPError as exc:
            resp = exc
        set_cookie = resp.headers.get("Set-Cookie")
        if set_cookie:
            self.cookie = set_cookie.split(";")[0]
        return resp.status, resp.headers, resp.read().decode()


@pytest.fixture
def live(files):
    httpd, app = server.build("127.0.0.1", 0, token="test-token-123456789")
    port = httpd.server_address[1]
    app.allowed_hosts |= {f"127.0.0.1:{port}"}
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    yield Client(f"http://127.0.0.1:{port}"), app
    httpd.shutdown()
    httpd.server_close()


def test_page_requires_the_access_link(live):
    c, _ = live
    assert c.req("GET", "/")[0] == 401
    assert c.req("GET", "/?token=wrong")[0] == 403
    status, headers, _ = c.req("GET", "/?token=test-token-123456789")
    assert status == 303 and headers["Location"] == "/"
    assert "HttpOnly" in headers["Set-Cookie"] and "SameSite=Strict" in headers["Set-Cookie"]
    status, headers, html = c.req("GET", "/")
    assert status == 200 and "API keys" in html
    assert FAKE_ANTHROPIC not in html and "ends …1234" in html
    assert "frame-ancestors 'none'" in headers["Content-Security-Policy"]


def test_unexpected_host_is_refused(live):
    c, _ = live
    c.req("GET", "/?token=test-token-123456789")
    assert c.req("GET", "/", host="evil.example")[0] == 421


def test_posts_need_csrf(live, files):
    c, app = live
    c.req("GET", "/?token=test-token-123456789")
    assert c.req("POST", "/save/keys", {"key.TELEGRAM_CHAT_ID": "1"})[0] == 403
    status, headers, _ = c.req("POST", "/save/keys", {"csrf": app.csrf, "key.TELEGRAM_CHAT_ID": "555",
                                                      "key.ANTHROPIC_API_KEY": ""})
    assert status == 303
    env = store.read_env()
    assert env["TELEGRAM_CHAT_ID"] == "555" and env["ANTHROPIC_API_KEY"] == FAKE_ANTHROPIC
    _, _, html = c.req("GET", headers["Location"])
    assert "Saved: Your Telegram chat ID." in html


def test_section_save_reports_errors(live, files):
    c, app = live
    c.req("GET", "/?token=test-token-123456789")
    _, headers, _ = c.req("POST", "/save/section/schedule", {"csrf": app.csrf, **_schedule_form(
        **{"cadence.shorts_per_day": "9"})})
    _, _, html = c.req("GET", headers["Location"])
    assert "Not saved" in html and "between 0 and 2" in html


@respx.mock
def test_youtube_check_reports_reason(files):
    store.update_env({"YOUTUBE_API_KEY": "AIza" + "x" * 35})
    respx.get("https://www.googleapis.com/youtube/v3/videos").mock(return_value=httpx.Response(
        403, json={"error": {"errors": [{"reason": "accessNotConfigured"}]}}))
    r = checks.run("youtube")
    assert not r["ok"] and "enable YouTube Data API v3" in r["message"]


@respx.mock
def test_telegram_check_never_leaks_the_token(files):
    token = "123456789:AAH" + "f" * 32
    store.update_env({"TELEGRAM_BOT_TOKEN": token})
    respx.post(f"https://api.telegram.org/bot{token}/getMe").mock(side_effect=httpx.ConnectError(
        f"failed for https://api.telegram.org/bot{token}/getMe"))
    r = checks.run("telegram")
    assert not r["ok"] and token not in json.dumps(r)


def test_missing_key_check_is_friendly(files):
    r = checks.run("pexels")
    assert not r["ok"] and "isn't saved" in r["message"]


def test_token_file_is_private(files, tmp_path):
    tok = server.load_or_create_token()
    p = Path(tmp_path / "data" / "settings_ui.token")
    assert p.read_text() == tok
    if os.name == "posix":
        assert stat.S_IMODE(os.stat(p).st_mode) == 0o600
    assert server.load_or_create_token() == tok


# ------------------------------------------------------------------ Cost & providers

def test_providers_tab_shows_costs_presets_and_blocked_options(live):
    c, _ = live
    c.req("GET", "/?token=test-token-123456789")
    _, _, html = c.req("GET", "/?tab=providers")
    assert "Estimated monthly cost" in html and "Zero cost" in html
    assert "Chatterbox Multilingual" in html and "not allowed" in html
    assert 'value="xtts_v2" disabled' in html


def test_zero_cost_preset_applies_and_keeps_comments(live, files):
    c, app = live
    cfg, _ = files
    c.req("GET", "/?token=test-token-123456789")
    status, headers, _ = c.req("POST", "/preset/zero_cost", {"csrf": app.csrf})
    assert status == 303
    _, _, html = c.req("GET", headers["Location"])
    assert "Applied the “Zero cost” preset." in html
    text = cfg.read_text(encoding="utf-8")
    assert "script: local" in text and "discovery: [wikipedia, tavily]" in text
    assert "# Phase 2" in text            # comments survive
    from pipeline import catalog
    assert catalog.estimate(settings.read(cfg))["total"] == 0


def test_non_commercial_engine_cannot_be_saved(files):
    form = {f.key: [str(store.display(store.load_doc(), f))] for f in store.FIELDS
            if f.section == "providers" and f.kind not in {"multi", "bool"}}
    form["assets.stock_providers"] = ["pexels", "pixabay"]
    form["phase2.dubbing_engine"] = ["xtts_v2"]
    r = store.apply_form("providers", form)
    assert not r.ok and any("monetised channel" in e for e in r.errors)


@respx.mock
def test_openrouter_check_lists_only_free_models(files):
    store.update_env({"OPENROUTER_API_KEY": "sk-or-abc123"})
    respx.get("https://openrouter.ai/api/v1/models").mock(return_value=httpx.Response(200, json={
        "data": [{"id": "big/model"}, {"id": "small/model:free"}]}))
    r = checks.run("openrouter")
    assert r["ok"] and "small/model:free" in r["message"] and "big/model," not in r["message"]
