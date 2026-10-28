import os
import shutil

import pytest

os.environ["EMBEDDINGS_BACKEND"] = "hashing"
os.environ["PIPELINE_DRY_RUN"] = "1"
os.environ.setdefault("TELEGRAM_CHAT_ID", "12345")

from pipeline import db, jobqueue, settings  # noqa: E402

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")


@pytest.fixture(autouse=True)
def fresh_env(tmp_path, monkeypatch):
    """Each test gets an empty in-memory database and its own output/inbox folders."""
    monkeypatch.setenv("PIPELINE_DRY_RUN", "1")
    cfg = settings.load()
    saved = (cfg["paths"]["output_dir"], cfg["voice"]["inbox_dir"], cfg["paths"]["data_dir"])
    cfg["paths"]["output_dir"] = str(tmp_path / "output")
    cfg["voice"]["inbox_dir"] = str(tmp_path / "inbox")
    cfg["paths"]["data_dir"] = str(tmp_path / "data")
    db.init("sqlite://")
    handlers = dict(jobqueue._HANDLERS)
    failures = list(jobqueue._ON_FAILURE)
    yield tmp_path
    jobqueue._HANDLERS.clear()
    jobqueue._HANDLERS.update(handlers)
    jobqueue._ON_FAILURE[:] = failures
    cfg["paths"]["output_dir"], cfg["voice"]["inbox_dir"], cfg["paths"]["data_dir"] = saved


def drain() -> list[str]:
    """Run every due job; return the kinds that ran."""
    from pipeline.db import Job, select

    ran = []
    while True:
        with db.session() as s:
            nxt = s.scalars(select(Job).where(Job.status == "queued").order_by(Job.id)).first()
            kind = nxt.kind if nxt else None
        if not jobqueue.run_one():
            return ran
        ran.append(kind)
