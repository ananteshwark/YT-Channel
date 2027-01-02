import copy
import logging

import pytest

from pipeline import db, jobqueue, llm, logs, notify, settings
from pipeline.db import Job, LlmUsage


def test_config_is_valid_and_records_choices():
    cfg = settings.load()
    assert settings.validate(cfg) == []
    assert cfg["brand"]["youtube_handle"] == "@TheWhyLedgerIn1"
    assert cfg["choices"]["q4_voice"] == "C"
    assert cfg["niche"]["made_for_kids"] is False


@pytest.mark.parametrize("path,value,expect", [
    (("cadence", "shorts_per_day"), 3, "hard cap"),
    (("cadence", "hard_cap_long_form_per_day"), 2, "may not be raised"),
    (("research", "min_sources"), 3, "min_sources"),
    (("embeddings", "similarity_reject_threshold"), 0.9, "looser than 0.85"),
    (("niche", "made_for_kids"), True, "made_for_kids"),
])
def test_config_validation_enforces_hard_rules(path, value, expect):
    cfg = settings.Cfg(copy.deepcopy(dict(settings.load())))
    cfg[path[0]][path[1]] = value
    assert any(expect in p for p in settings.validate(cfg))


def test_logs_redact_registered_secrets_and_token_shapes(caplog):
    logs.register_secrets(["supersecretvalue123"])
    assert "supersecretvalue123" not in logs.redact("key is supersecretvalue123")
    assert "sk-ant-" not in logs.redact("auth sk-ant-api03-abcdefghijklmnop")
    assert "***" in logs.redact("https://x.test/?api_key=abc123def&x=1")
    assert "AAH" not in logs.redact("bot 123456789:AAHfakefakefakefakefakefakefakefake1 call")


def test_logging_filter_applies_to_records():
    rec = logging.LogRecord("x", logging.INFO, __file__, 1, "token=%s", ("abcdef123456",), None)
    logs.RedactingFilter().filter(rec)
    assert "abcdef123456" not in rec.getMessage()


def test_jobqueue_runs_retries_and_alerts():
    calls = {"ok": 0, "bad": 0}
    failed = []

    @jobqueue.handler("ok")
    def ok(p):
        calls["ok"] += 1

    @jobqueue.handler("bad")
    def bad(p):
        calls["bad"] += 1
        raise RuntimeError("boom token=abcdef123456")

    jobqueue.on_failure(failed.append)
    jobqueue.enqueue("ok")
    bad_id = jobqueue.enqueue("bad", max_attempts=2)
    assert jobqueue.run_one() and jobqueue.run_one()
    with db.session() as s:
        j = s.get(Job, bad_id)
        assert j.status == "queued" and j.attempts == 1
        assert "abcdef123456" not in j.last_error
        j.run_after = db.utcnow()  # skip the backoff wait
    assert jobqueue.run_one()
    with db.session() as s:
        assert s.get(Job, bad_id).status == "failed"
    assert calls == {"ok": 1, "bad": 2}
    assert len(failed) == 1


def test_backoff_grows_and_caps():
    assert jobqueue.backoff_seconds(1) == 60
    assert jobqueue.backoff_seconds(3) == 240
    assert jobqueue.backoff_seconds(30) == 6 * 3600


def test_claude_budget_hard_stop(monkeypatch):
    monkeypatch.setenv("PIPELINE_DRY_RUN", "0")
    cap = settings.load()["llm"]["claude_hard_stop_usd"]
    with db.session() as s:
        s.add(LlmUsage(task="script", provider="claude", model="m", cost_usd=cap + 1))
    with pytest.raises(llm.BudgetExceeded):
        llm.claude("script", system="s", content="c", effort="low")


def test_cost_calculation_uses_configured_prices():
    usage = {"input_tokens": 1_000_000, "output_tokens": 100_000, "cache_read_input_tokens": 0,
             "cache_creation_input_tokens": 0}
    p = settings.load()["llm"]["claude"]["price_per_mtok"]
    assert llm.cost_usd(usage, web_searches=10) == pytest.approx(p["input"] + p["output"] / 10 + 0.1)


def test_dry_run_llm_returns_fixture():
    assert "scenes" in llm.claude("script", system="s", content="c", effort="low")


def test_telegram_keyboard_rejects_long_callback_data():
    with pytest.raises(ValueError):
        notify.keyboard([[("x", "y" * 70)]])


def test_notify_dry_run_sends_nothing(capsys):
    notify.send("hello", [[("A", "a:1")]])
    assert "[telegram dry-run]" in capsys.readouterr().out


def test_telegram_token_inside_bot_url_is_redacted():
    url = "https://api.telegram.org/bot123456789:AAHfakefakefakefakefakefakefakefake1/getMe"
    assert "AAHfake" not in logs.redact(url)
