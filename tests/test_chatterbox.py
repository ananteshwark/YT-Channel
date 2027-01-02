import json

import pytest

from pipeline import db, notify, settings
from pipeline.db import Job, Script, Video, select
from pipeline.stages.approval import approvals
from pipeline.stages.voice import chatterbox as cb
from pipeline.stages.voice.synthesize import chunks


@pytest.fixture
def ready(monkeypatch):
    script = settings.output_dir("vid") / "script.v2.json"
    script.write_text("{}")
    with db.session() as s:
        s.add(Video(id="vid", topic="Test", status="awaiting_voice"))
        s.flush()
        sc = Script(video_id="vid", version=2, text="test", json_path=str(script), status="approved")
        s.add(sc)
    approvals.create("voice", video_id="vid")
    path = cb.folder(sc)
    path.mkdir()
    for name in (*cb.MASTER, cb.AUDIO):
        (path / name).write_bytes(b"recording")
    (path / "timing.json").write_text(json.dumps({"match_ratio": 0.99, "total": 500, "tempo": 0.9}))
    (path / "scenes.json").write_text(json.dumps([{"scene": 1, "text": "Hello", "start": 0, "end": 1}]))
    (path / "words.json").write_text(json.dumps([{"text": "Hello.", "start": 0.1, "end": 0.9}]))
    (path / "review.json").write_text(json.dumps(cb.fingerprint(sc)))

    def telegram(method, data, files):
        assert method == "sendAudio"
        assert files["audio"][1].read() == b"recording"
        assert "narration:" in str(data["reply_markup"])
        return {"message_id": 45}

    monkeypatch.setattr(notify, "_call", telegram)
    return path


def test_review(ready):
    assert cb.send("vid") == 45
    assert not approvals.open_approval("voice")
    aid = approvals.open_approval("narration").id
    with pytest.raises(approvals.ApprovalError):
        cb.send("vid")
    with pytest.raises(approvals.ApprovalError):
        cb.decide(aid, "approved", 46)
    with db.session() as s:
        assert not s.scalar(select(Job))
    cb.decide(aid, "approved", 45)
    with pytest.raises(approvals.ApprovalError):
        cb.decide(aid, "approved", 45)
    with db.session() as s:
        assert [job.kind for job in s.scalars(select(Job))] == ["render"]
        assert s.get(Video, "vid").uses_synthetic_media
        assert s.get(Video, "vid").status == "voice_ready"
    assert (ready.parent / "voice.wav").read_bytes() == b"recording"


def test_changed_audio_and_hold(ready):
    cb.send("vid")
    aid = approvals.open_approval("narration").id
    (ready / "voice.wav").write_bytes(b"different")
    with pytest.raises(approvals.ApprovalError):
        cb.decide(aid, "approved", 45)
    cb.decide(aid, "hold", 45)
    with db.session() as s:
        assert s.get(Video, "vid").status == "narration_hold"
        assert not s.scalar(select(Job))


def test_failed_upload(ready, monkeypatch):
    def fail(*args, **kwargs):
        raise RuntimeError("offline")

    monkeypatch.setattr(notify, "_call", fail)
    with pytest.raises(RuntimeError):
        cb.send("vid")
    assert approvals.open_approval("voice")
    assert not approvals.open_approval("narration")
    with db.session() as s:
        assert s.get(Video, "vid").status == "awaiting_voice"


def test_use_script_for_captions(ready):
    (ready / "scenes.json").write_text(json.dumps([
        {"text": "Hello again.", "start": 0, "end": 1},
        {"text": "Scene two.", "start": 1.2, "end": 2},
    ]))
    timing = {"scenes": [{}, {}], "tempo": 0.8, "total": 2.6}
    cb.sync_captions(ready, timing)
    captions = (ready / "captions.en.srt").read_text()
    assert "Hello again." in captions and "Scene two." in captions
    assert timing["scenes"] == [{"start": 0, "end": 1.5}, {"start": 1.5, "end": 2.6}]


def test_missing_scene(ready):
    (ready / "scenes.json").write_text(json.dumps([{"scene": 2, "text": "Late", "start": 3, "end": 6}]))
    with pytest.raises(approvals.ApprovalError, match="retake scenes"):
        cb.send("vid")
    assert approvals.open_approval("voice")


def test_chunks():
    text = "One two. Three four five six seven. Eight nine."
    parts = list(chunks(text, limit=3))
    assert " ".join(parts) == text
    assert max(len(part.split()) for part in parts) <= 3
