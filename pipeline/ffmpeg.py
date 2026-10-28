"""Thin FFmpeg/ffprobe helpers."""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

from pipeline import logs

log = logs.get(__name__)
VIDEO_OUT = ["-c:v", "libx264", "-preset", "medium", "-crf", "20", "-pix_fmt", "yuv420p", "-r", "30"]


class FFmpegError(RuntimeError):
    pass


def run(args: list[str], capture: bool = False) -> str:
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *map(str, args)]
    if capture:
        cmd[cmd.index("error")] = "info"
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        raise FFmpegError(f"ffmpeg failed ({proc.returncode}): {proc.stderr[-2000:]}")
    return proc.stderr


def duration(path: Path | str) -> float:
    proc = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", str(path)],
                          capture_output=True, text=True)
    if proc.returncode != 0:
        raise FFmpegError(f"ffprobe failed on {path}: {proc.stderr[-500:]}")
    return float(json.loads(proc.stdout)["format"]["duration"])


def loudness(path: Path | str) -> dict:
    """Measure integrated loudness (LUFS) and true peak with loudnorm's analysis pass."""
    err = run(["-i", path, "-af", "loudnorm=print_format=json", "-f", "null", "-"], capture=True)
    m = re.search(r"\{[^{}]*\"input_i\"[^{}]*\}", err, re.S)
    if not m:
        raise FFmpegError("could not parse loudnorm output")
    return json.loads(m.group(0))


def escape_text(text: str) -> str:
    """Escape text for the drawtext filter inside a filtergraph."""
    return (text.replace("\\", "\\\\\\\\").replace(":", "\\:").replace("'", "’")
            .replace("%", "\\%").replace(",", "\\,"))
