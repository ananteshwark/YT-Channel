import copy

import pytest

from pipeline import ffmpeg, llm, settings
from pipeline.stages.visuals import graphics, shotlist
from pipeline.stages.voice import ingest
from tests.conftest import needs_ffmpeg

SCRIPT = llm.fixture("script")


def test_srt_cues_respect_length_and_timing():
    words = ingest.fake_transcript(SCRIPT, 68.0)
    srt = ingest.to_srt(words)
    blocks = [b for b in srt.strip().split("\n\n") if b]
    assert blocks[0].startswith("1\n00:00:00,000 --> ")
    for b in blocks:
        for line in b.split("\n")[2:]:
            assert len(line) <= 42


def test_alignment_follows_spoken_words_and_reports_deviation():
    words = ingest.fake_transcript(SCRIPT, 68.0)
    t = ingest.align(SCRIPT, words, 68.0)
    assert t["match_ratio"] == 1.0
    starts = [s["start"] for s in t["scenes"]]
    assert starts == sorted(starts) and starts[0] == 0 and t["scenes"][-1]["end"] == 68.0
    adlib = [w for i, w in enumerate(words) if i % 2] + ingest.fake_transcript(
        {"scenes": [{"narration": "completely different words " * 30}]}, 10)
    assert ingest.align(SCRIPT, adlib, 78.0)["match_ratio"] < 0.7


def test_shotlist_splits_long_broll_and_keeps_charts_whole():
    timing = {"scenes": [{"id": sc["id"], "start": i * 20.0, "end": (i + 1) * 20.0}
                         for i, sc in enumerate(SCRIPT["scenes"])]}
    style = settings.load()["visual_styles"]["clean_slate"]
    shots = shotlist.build(SCRIPT, timing, style)
    stock = [s for s in shots if s.scene_id == "s03"]
    assert len(stock) == 3 and all(s.kind == "stock" for s in stock)
    assert stock[0].overlay == "43M hens" and stock[1].overlay == ""
    assert sum(s.seconds for s in stock) == pytest.approx(20.0, abs=1 / 30)
    assert sum(s.seconds for s in shots) == pytest.approx(20.0 * len(SCRIPT["scenes"]), abs=1 / 30)
    assert [s.kind for s in shots if s.scene_id == "s06"] == ["chart"]
    graphic = settings.load()["visual_styles"]["midnight_chart"]
    s02 = [s.kind for s in shotlist.build(SCRIPT, timing, graphic) if s.scene_id == "s02"]
    assert s02[0] == "text" and s02[1:] == ["stock"] * (len(s02) - 1)   # graphic-heavy style opens on words


def test_screenshot_used_when_supplied(tmp_path):
    script = copy.deepcopy(SCRIPT)
    script["scenes"][1]["visual"]["type"] = "screenshot"
    (tmp_path / "s02.png").write_bytes(b"\x89PNG")
    timing = {"scenes": [{"id": sc["id"], "start": i, "end": i + 1.0} for i, sc in enumerate(script["scenes"])]}
    shots = shotlist.build(script, timing, settings.load()["visual_styles"]["clean_slate"], tmp_path)
    assert shots[1].kind == "screenshot"


def test_number_formatting():
    assert graphics.fmt_number(100) == "100"
    assert graphics.fmt_number(6.23) == "6.23"
    assert graphics.fmt_number(1200000) == "1,200,000"


def test_drawtext_escaping():
    assert ffmpeg.escape_text("50%: it's") == "50\\%\\: it’s"


@pytest.mark.parametrize("available,expected", [(True, "h264_nvenc"), (False, "libx264")])
def test_encoder_probe(monkeypatch, available, expected):
    def probe(args):
        assert "h264_nvenc" in args
        if not available:
            raise ffmpeg.FFmpegError("no device")

    monkeypatch.setitem(settings.load()["assets"], "video_encoder", "auto")
    monkeypatch.setattr(ffmpeg, "run", probe)
    ffmpeg.encoder.cache_clear()
    try:
        assert ffmpeg.video_out()[1] == expected
        assert ffmpeg.video_out(500)[1] == expected
        assert "500k" in ffmpeg.video_out(500)
    finally:
        ffmpeg.encoder.cache_clear()


@needs_ffmpeg
def test_voice_cleaning_hits_target_loudness(tmp_path):
    from pipeline.stages.voice.__main__ import synth_recording

    raw = tmp_path / "raw.wav"
    synth_recording(raw, 6)
    levels = ingest.clean(raw, tmp_path / "clean.wav")
    assert levels["after_lufs"] == pytest.approx(-14, abs=1.0)
    assert levels["true_peak"] <= -0.9


@needs_ffmpeg
def test_text_card_renders_exact_duration(tmp_path):
    style = settings.load()["visual_styles"]["bold_block"]
    out = graphics.text_card("$6.23", style, 1.5, tmp_path / "card.mp4")
    assert ffmpeg.duration(out) == pytest.approx(1.5, abs=0.05)
