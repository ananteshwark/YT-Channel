"""Thin FFmpeg/ffprobe helpers."""
from __future__ import annotations

import json
import re
import subprocess
from functools import lru_cache
from pathlib import Path

from pipeline import logs, settings

log = logs.get(__name__)

@lru_cache(maxsize=1)
def encoder() -> str:
    choice = settings.load()["assets"].get("video_encoder", "auto")
    if choice in ("libx264", "h264_nvenc"):
        return choice
    if choice != "auto":
        raise ValueError("assets.video_encoder must be auto, h264_nvenc or libx264")
    # A build may list NVENC even when the machine cannot open an encoding session.
    try:
        run(["-f", "lavfi", "-i", "color=s=1920x1080:r=30", "-frames:v", "1",
             "-c:v", "h264_nvenc", "-preset", "p5", "-f", "null", "-"])
    except FFmpegError as exc:
        log.warning("NVENC unavailable, using libx264: %s", exc)
        return "libx264"
    log.info("Video encoder: NVIDIA NVENC")
    return "h264_nvenc"


def video_out(preview_kbps: int | None = None) -> list[str]:
    preview = preview_kbps is not None
    if encoder() == "h264_nvenc":
        args = ["-c:v", "h264_nvenc", "-preset", "p4" if preview else "p5", "-rc", "vbr",
                "-cq", "28" if preview else "20", "-b:v", f"{preview_kbps}k" if preview else "0"]
    else:
        args = ["-c:v", "libx264", "-preset", "veryfast" if preview else "medium", "-crf", "28" if preview else "20"]
    if preview:
        args += ["-maxrate", f"{preview_kbps}k", "-bufsize", f"{2 * preview_kbps}k"]
    return args + ["-pix_fmt", "yuv420p", "-r", "30"]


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
