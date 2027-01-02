"""Render shots, concatenate, mix voice + licensed music, export master and a Telegram preview."""
from __future__ import annotations

import json
from pathlib import Path

import yaml

from pipeline import db, ffmpeg, logs, settings
from pipeline.db import Asset, Source, Video, select
from pipeline.stages.visuals import graphics, shotlist, stock

log = logs.get(__name__)
PREVIEW_MAX_MB = 45


def _motion_filter(motion: str, seconds: float) -> str:
    base = "scale=1920:1080:force_original_aspect_ratio=increase,crop=1920:1080,setsar=1,fps=30"
    if motion == "slow_zoom":
        return base + ",zoompan=z='min(1+0.0006*on\\,1.12)':d=1:s=1920x1080:fps=30:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
    if motion == "pan":
        return ("scale=2112:1188:force_original_aspect_ratio=increase,crop=2112:1188,setsar=1,fps=30,"
                f"crop=1920:1080:x='(iw-ow)*t/{max(seconds, 0.1)}':y='(ih-oh)/2'")
    if motion == "punch_in":
        return "scale=2074:1166:force_original_aspect_ratio=increase,crop=1920:1080,setsar=1,fps=30"
    return base


def _overlay(text: str, style: dict) -> str:
    if not text:
        return ""
    font = graphics._font(style)
    t = ffmpeg.escape_text(text[:40])
    return (f",drawtext=fontfile={font}:text='{t}':fontcolor={style['fg']}:fontsize=64:box=1:"
            f"boxcolor={style['bg']}@0.85:boxborderw=24:x=96:y=h-220:alpha='min(1\\,t/0.4)'")


def render_shot(shot: shotlist.Shot, style: dict, video_id: str, work: Path, used: set,
                sources: dict[str, str]) -> Path:
    dst = work / f"{shot.index:03d}.mp4"
    if shot.kind == "chart":
        tmp = work / f"{shot.index:03d}.chart.mp4"
        graphics.chart(shot.chart, style, shot.seconds, tmp, sources.get(shot.chart.get("source_ref", ""), ""))
        ffmpeg.run(["-i", tmp, "-t", f"{shot.seconds}", "-vf", "fps=30,scale=1920:1080,setsar=1",
                    *ffmpeg.video_out(), "-an", dst])
        tmp.unlink(missing_ok=True)
    elif shot.kind == "text":
        graphics.text_card(shot.text, style, shot.seconds, dst)
    elif shot.kind == "screenshot":
        graphics.screenshot(Path(shot.image), style, shot.seconds, dst)
    else:
        cache = settings.path(settings.load()["paths"]["data_dir"], "stock_cache")
        cache.mkdir(parents=True, exist_ok=True)
        src, _ = stock.fetch(shot.query, shot.seconds, video_id, used, cache)
        if src is None:
            return graphics.text_card(shot.text or shot.query, style, shot.seconds, dst)
        motion = style["motion"]
        if Path(src).suffix.lower() in stock.IMAGE_SUFFIXES:
            # Stills always get some movement, so they don't read as a slideshow.
            motion = "slow_zoom" if motion == "punch_in" else motion
            source = ["-loop", "1", "-framerate", "30", "-i", src]
        else:
            source = ["-stream_loop", "-1", "-i", src]
        vf = _motion_filter(motion, shot.seconds) + _overlay(shot.overlay, style)
        ffmpeg.run([*source, "-t", f"{shot.seconds}", "-vf", vf, "-an", *ffmpeg.video_out(), dst])
    return dst


def pick_music(video_id: str) -> dict | None:
    lib = settings.path(settings.load()["music"]["library_dir"])
    manifest = lib / "manifest.yaml"
    if not manifest.exists():
        return None
    tracks = [t for t in (yaml.safe_load(manifest.read_text()) or {}).get("tracks", [])
              if t.get("license") and (lib / t["file"]).exists()]
    if not tracks:
        return None
    with db.session() as s:
        used = [a.local_path for a in s.scalars(select(Asset).where(Asset.provider == "music")
                                                 .order_by(Asset.created_at.desc()).limit(20))]
    def recency(t: dict) -> tuple[int, int]:
        p = str(lib / t["file"])
        # Fewest uses first; among those, the one used longest ago (unused counts as oldest).
        return used.count(p), -(used.index(p) if p in used else len(used))

    track = min(tracks, key=recency)
    with db.session() as s:
        s.add(Asset(video_id=video_id, provider="music", provider_id=track["file"], url=track.get("source_url", ""),
                    author=track.get("artist", ""), license=track["license"], local_path=str(lib / track["file"])))
    return {**track, "path": str(lib / track["file"])}


def mix_audio(voice: Path, music: dict | None, dst: Path) -> None:
    m = settings.load()["music"]
    v = settings.load()["voice"]
    norm = f"loudnorm=I={v['target_lufs']}:TP={v['true_peak_db']}:LRA=11"
    if music is None:
        ffmpeg.run(["-i", voice, "-af", norm, "-ar", "48000", "-c:a", "pcm_s16le", dst])
        return
    total = ffmpeg.duration(voice)
    duck = ("[mus][sc]sidechaincompress=threshold=0.02:ratio=8:attack=20:release=500[ducked];"
            if m["duck"] else "[mus]anull[ducked];[sc]anullsink;")
    graph = (f"[0]asplit=2[vo][sc];[1]volume={m['bed_db']}dB,afade=t=in:d=2,"
             f"afade=t=out:st={max(total - 3, 0)}:d=3[mus];{duck}"
             f"[vo][ducked]amix=inputs=2:duration=first:normalize=0,{norm}[out]")
    ffmpeg.run(["-i", voice, "-stream_loop", "-1", "-i", music["path"], "-filter_complex", graph,
                "-map", "[out]", "-t", f"{total}", "-ar", "48000", "-c:a", "pcm_s16le", dst])


def assemble(video_id: str, script: dict, timing: dict) -> dict:
    with db.session() as s:
        video = s.get(Video, video_id)
        style_name = video.visual_style
        srcs = {x.ref: x.domain for x in s.scalars(select(Source).where(Source.video_id == video_id))}
    style = settings.load()["visual_styles"][style_name]
    out = settings.output_dir(video_id, "en")
    work = out / "shots"
    work.mkdir(exist_ok=True)
    for old in work.glob("*.mp4"):
        old.unlink()
    screens = settings.path(settings.load()["voice"]["inbox_dir"], video_id, "screens")
    shots = shotlist.build(script, timing, style, screens if screens.exists() else None)
    used = stock.recently_used(video_id)
    paths = [render_shot(sh, style, video_id, work, used, srcs) for sh in shots]
    listing = work / "concat.txt"
    listing.write_text("".join(f"file '{p.name}'\n" for p in paths), encoding="utf-8")
    silent = out / "video_only.mp4"
    ffmpeg.run(["-f", "concat", "-safe", "0", "-i", listing, "-c", "copy", silent])

    music = pick_music(video_id)
    if music is None:
        log.warning("no licensed music in assets/music/manifest.yaml; rendering voice only")
    audio = out / "mix.wav"
    mix_audio(out / "voice.wav", music, audio)
    master = out / "master.mp4"
    ffmpeg.run(["-i", silent, "-i", audio, "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-c:a", "aac",
                "-b:a", "192k", "-shortest", "-movflags", "+faststart", master])

    total = ffmpeg.duration(master)
    kbps = int(PREVIEW_MAX_MB * 8192 / max(total, 1)) - 96
    # Quality-capped (CRF) with a bitrate ceiling so a 12-minute preview still fits Telegram's limit.
    cap = max(kbps, 300)
    ffmpeg.run(["-i", master, "-vf", "scale=1280:720", *ffmpeg.video_out(cap),
                "-c:a", "aac", "-b:a", "96k", "-movflags", "+faststart", out / "preview.mp4"])

    with db.session() as s:
        assets = s.scalars(select(Asset).where(Asset.video_id == video_id)).all()
        credits = [{"provider": a.provider, "id": a.provider_id, "url": a.url, "author": a.author,
                    "license": a.license, "attribution": a.attribution} for a in assets]
    if timing.get("narrator") == "chatterbox-turbo":
        credits.append({"provider": "generated", "id": "voice", "license": "Resemble AI Chatterbox Turbo (MIT)"})
    else:
        credits.append({"provider": "own", "id": "voice", "license": "Original recording by the channel owner"})
    credits.append({"provider": "generated", "id": "charts+text", "license": "Generated by the pipeline"})
    (out / "licenses.json").write_text(json.dumps(credits, indent=2), encoding="utf-8")
    (out / "shotlist.json").write_text(json.dumps([sh.__dict__ for sh in shots], indent=2), encoding="utf-8")
    log.info("%s: master %.1fs, %d shots, style %s", video_id, total, len(shots), style_name)
    return {"duration": total, "shots": len(shots), "style": style_name, "music": music and music["file"]}
