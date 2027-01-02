"""Clean your recording, transcribe it, and align it to the approved script.

Cleaning: high-pass, FFT noise reduction, two-pass loudness normalisation to -14 LUFS / -1 dBTP.
Transcription: faster-whisper with word timestamps -> captions.en.srt.
Alignment: scene start/end times, so visuals cut on the right words.
"""
from __future__ import annotations

import difflib
import json
import os
import sys
from functools import lru_cache
import re
from dataclasses import dataclass
from pathlib import Path

from pipeline import ffmpeg, llm, logs, settings

log = logs.get(__name__)
AUDIO_EXT = (".wav", ".flac", ".mp3", ".m4a", ".ogg", ".oga", ".opus", ".aac")


@dataclass
class Word:
    text: str
    start: float
    end: float


def find_input(video_id: str, explicit: str | None = None) -> Path:
    if explicit and Path(explicit).exists():
        return Path(explicit)
    inbox = settings.path(settings.load()["voice"]["inbox_dir"], video_id)
    files = sorted(p for p in inbox.glob("en.*") if p.suffix.lower() in AUDIO_EXT) if inbox.exists() else []
    if not files:
        raise FileNotFoundError(f"no recording found in {inbox} (expected en.wav / en.mp3 / ...)")
    return files[0]


def clean(src: Path, dst: Path, *, synthetic=False) -> dict:
    v = settings.load()["voice"]
    pre = f"highpass=f={v['highpass_hz']}"
    if not synthetic:
        pre += f",afftdn=nr={v['noise_reduction_db']}:nf=-40"
    tmp = dst.with_suffix(".pre.wav")
    ffmpeg.run(["-i", src, "-af", pre, "-ac", "1", "-ar", "48000", tmp])
    m = ffmpeg.loudness(tmp)
    target = (f"loudnorm=I={v['target_lufs']}:TP={v['true_peak_db']}:LRA=11:"
              f"measured_I={m['input_i']}:measured_TP={m['input_tp']}:measured_LRA={m['input_lra']}:"
              f"measured_thresh={m['input_thresh']}:offset={m['target_offset']}:linear=true")
    ffmpeg.run(["-i", tmp, "-af", target, "-ar", "48000", "-c:a", "pcm_s16le", dst])
    tmp.unlink(missing_ok=True)
    after = ffmpeg.loudness(dst)
    log.info("voice cleaned: %s LUFS -> %s LUFS", m["input_i"], after["input_i"])
    return {"before_lufs": float(m["input_i"]), "after_lufs": float(after["input_i"]),
            "true_peak": float(after["input_tp"])}


@lru_cache(maxsize=1)
def _cuda_dirs():
    # Keep DLL registrations alive for lazy loading by CTranslate2 on Windows.
    root = Path(sys.prefix) / "Lib" / "site-packages" / "nvidia"
    dirs = [str(p) for p in root.glob("*/bin") if p.is_dir()]
    os.environ["PATH"] = os.pathsep.join([*dirs, os.environ.get("PATH", "")])
    return [os.add_dll_directory(p) for p in dirs]


def transcribe(path: Path) -> list[Word]:
    v = settings.load()["voice"]
    if os.name == "nt" and v["whisper_device"] == "cuda":
        _cuda_dirs()
    from faster_whisper import WhisperModel

    model = WhisperModel(v["whisper_model"], device=v["whisper_device"], compute_type=v["whisper_compute_type"])
    segments, _ = model.transcribe(str(path), language="en", word_timestamps=True, vad_filter=True)
    return [Word(w.word.strip(), w.start, w.end) for seg in segments for w in seg.words if w.word.strip()]


def fake_transcript(script: dict, total_seconds: float) -> list[Word]:
    """Dry-run stand-in for Whisper: spread the script's words evenly over the audio."""
    words = [w for sc in script["scenes"] for w in sc["narration"].split()]
    step = total_seconds / max(len(words), 1)
    return [Word(w, i * step, (i + 0.9) * step) for i, w in enumerate(words)]


def _norm(w: str) -> str:
    return re.sub(r"[^\w]", "", w.lower())


def align(script: dict, words: list[Word], total_seconds: float) -> dict:
    """Map each scene to [start, end] seconds. Also reports how closely the take matched the script."""
    script_words, owner = [], []
    for i, sc in enumerate(script["scenes"]):
        for w in sc["narration"].split():
            script_words.append(_norm(w))
            owner.append(i)
    spoken = [_norm(w.text) for w in words]
    sm = difflib.SequenceMatcher(None, script_words, spoken, autojunk=False)
    mapping: dict[int, int] = {}
    for block in sm.get_matching_blocks():
        for k in range(block.size):
            mapping[block.a + k] = block.b + k
    match_ratio = len(mapping) / max(len(script_words), 1)

    n = len(script["scenes"])
    starts: list[float | None] = [None] * n
    for si in range(len(script_words)):
        sc = owner[si]
        if starts[sc] is None and si in mapping:
            starts[sc] = words[mapping[si]].start
    # Interpolate scenes whose words were never matched.
    starts[0] = 0.0
    for i in range(1, n):
        if starts[i] is None or starts[i] < starts[i - 1]:
            nxt = next((j for j in range(i + 1, n) if starts[j] is not None and starts[j] >= starts[i - 1]), None)
            hi = starts[nxt] if nxt is not None else total_seconds
            span = nxt - (i - 1) if nxt is not None else n - (i - 1)
            starts[i] = starts[i - 1] + (hi - starts[i - 1]) / span
    scenes = []
    for i, sc in enumerate(script["scenes"]):
        end = starts[i + 1] if i + 1 < n else total_seconds
        scenes.append({"id": sc["id"], "start": round(starts[i], 3), "end": round(end, 3)})
    return {"scenes": scenes, "match_ratio": round(match_ratio, 3), "total": round(total_seconds, 3)}


def _ts(t: float) -> str:
    ms = int(round(t * 1000))
    h, ms = divmod(ms, 3600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def to_srt(words: list[Word], max_chars: int = 42, max_lines: int = 2, max_seconds: float = 6.0) -> str:
    cues: list[tuple[float, float, str]] = []
    lines: list[list[Word]] = [[]]

    def flush():
        ws = [w for line in lines for w in line]
        if ws:
            text = "\n".join(" ".join(w.text for w in line) for line in lines if line)
            cues.append((ws[0].start, ws[-1].end, text))
        lines[:] = [[]]

    for w in words:
        first = lines[0][0] if lines[0] else None
        if first and w.end - first.start > max_seconds:
            flush()
        line = lines[-1]
        if line and len(" ".join(x.text for x in line + [w])) > max_chars:
            if len(lines) >= max_lines:
                flush()
            else:
                lines.append([])
        lines[-1].append(w)
        chars = sum(len(x.text) + 1 for line in lines for x in line)
        if re.search(r"[.!?]$", w.text) and chars > max_chars * 0.6:
            flush()
    flush()
    return "\n".join(f"{i}\n{_ts(a)} --> {_ts(b)}\n{t}\n" for i, (a, b, t) in enumerate(cues, 1))


def ingest(video_id: str, script: dict, explicit_file: str | None = None, *,
           out=None, synthetic=False) -> dict:
    out = out or settings.output_dir(video_id, "en")
    src = find_input(video_id, explicit_file)
    voice = out / "voice.wav"
    levels = clean(src, voice, synthetic=synthetic)
    total = ffmpeg.duration(voice)
    words = fake_transcript(script, total) if llm.dry_run() else transcribe(voice)
    (out / "captions.en.srt").write_text(to_srt(words), encoding="utf-8")
    (out / "words.json").write_text(json.dumps([w.__dict__ for w in words]), encoding="utf-8")
    timing = align(script, words, total)
    timing["levels"] = levels
    (out / "timing.json").write_text(json.dumps(timing, indent=2), encoding="utf-8")
    return timing
