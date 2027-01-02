"""Prepare a local English narration, then explicitly send it for Telegram review."""
import argparse
import difflib
import hashlib
import json
import os
import shutil
import subprocess
from pathlib import Path

from sqlalchemy import update

from pipeline import db, ffmpeg, llm, notify, settings
from pipeline.db import Approval, Script, Video, select, utcnow
from pipeline.stages.approval import approvals
from pipeline.stages.approval.approvals import ApprovalError
from pipeline.stages.voice import ingest

MASTER = ("voice.wav", "words.json", "captions.en.srt", "timing.json")
AUDIO = "narration.mp3"
READY = ("awaiting_voice", "narration_hold")


def approved(s, vid):
    sc = s.scalars(select(Script).where(
        Script.video_id == vid, Script.lang == "en", Script.status == "approved"
    ).order_by(Script.version.desc())).first()
    if not sc:
        raise ApprovalError("An approved English script is required.")
    return sc


def folder(sc):
    return settings.output_dir(sc.video_id, "en") / f"chatterbox-v{sc.version}"


def digest(path):
    with Path(path).open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def fingerprint(sc):
    return {"script": digest(sc.json_path), **{name: digest(folder(sc) / name)
                                             for name in (*MASTER, AUDIO)}}


def prepare(sc, redo, take):
    data = settings.path(settings.load()["paths"]["data_dir"])
    python = data / "tts" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    path = folder(sc)
    before = digest(sc.json_path)
    script = json.loads(Path(sc.json_path).read_text(encoding="utf8"))
    subprocess.run([python, "-I", "-X", "utf8", "-u", Path(__file__).with_name("synthesize.py"),
                    sc.json_path, path, data / "chatterbox-turbo", "--take", str(take),
                    "--redo", *map(str, redo)], check=True, env={**os.environ, "HF_HUB_OFFLINE": "1"})
    master(sc, script, before)


def master(sc, script, before):
    path = folder(sc)
    words = sum(len(scene["narration"].split()) for scene in script["scenes"])
    tempo = min(1.08, max(0.88, ffmpeg.duration(path / "raw.wav") * 2.5 / words))
    ffmpeg.run(["-i", path / "raw.wav", "-af", f"atempo={tempo}", path / "paced.wav"])
    timing = ingest.ingest(sc.video_id, script, str(path / "paced.wav"), out=path, synthetic=True)
    timing.update(narrator="chatterbox-turbo", tempo=tempo)
    sync_captions(path, timing)
    (path / "timing.json").write_text(json.dumps(timing, indent=2), encoding="utf8")
    print(timing["total"], timing["levels"], timing["match_ratio"])
    ffmpeg.run(["-i", path / "voice.wav", "-c:a", "libmp3lame", "-b:a", "128k", path / AUDIO])
    hashes = fingerprint(sc)
    if hashes["script"] != before:
        raise ApprovalError("Script changed during synthesis.")
    (path / "review.json").write_text(json.dumps(hashes), encoding="utf8")


def sync_captions(path, timing):
    """Keep the approved wording. Use only matched Whisper words as timing anchors."""
    scenes = json.loads((path / "scenes.json").read_text(encoding="utf8"))
    words = json.loads((path / "words.json").read_text(encoding="utf8"))
    tempo = timing["tempo"]
    captions = []
    for i, scene in enumerate(scenes):
        start, end = scene["start"] / tempo, scene["end"] / tempo
        timing["scenes"][i].update(start=round(start, 3) if i else 0,
                                   end=round(scenes[i+1]["start"] / tempo, 3)
                                   if i+1 < len(scenes) else timing["total"])
        text = scene["text"].split()
        heard = [w for w in words if start <= w["start"] < end]
        matcher = difflib.SequenceMatcher(None, [ingest._norm(t) for t in text],
                                         [ingest._norm(w["text"]) for w in heard], autojunk=False)
        anchors = {0: start}
        for a, b, size in matcher.get_matching_blocks():
            for j in range(size):
                t = heard[b+j]["start"]
                if t > anchors[max(anchors)] and a+j:
                    anchors[a+j] = t
        anchors[len(text)] = end
        for left, right in zip(list(anchors), list(anchors)[1:], strict=False):
            step = (anchors[right] - anchors[left]) / (right - left)
            for j in range(left, right):
                t = anchors[left] + step * (j - left)
                captions.append(ingest.Word(text[j], t, t + step))
    (path / "captions.en.srt").write_text(ingest.to_srt(captions), encoding="utf8")


def scene_scores(path, timing):
    """Use known clip boundaries so a skipped scene cannot hide in a long script."""
    scenes = json.loads((path / "scenes.json").read_text(encoding="utf8"))
    words = json.loads((path / "words.json").read_text(encoding="utf8"))
    scores = {}
    for scene in scenes:
        expected = [ingest._norm(word) for word in scene["text"].split()]
        heard = [ingest._norm(w["text"]) for w in words
                 if scene["start"] - 0.12 <= (w["start"] + w["end"]) * timing["tempo"] / 2
                 <= scene["end"] + 0.12]
        score = difflib.SequenceMatcher(None, expected, heard, autojunk=False).ratio()
        scores[scene["scene"]] = round(score, 3)
    return scores


def send(vid):
    with db.session() as s:
        sc = approved(s, vid)
        path = folder(sc)
        hashes = json.loads((path / "review.json").read_text(encoding="utf8"))
        timing = json.loads((path / "timing.json").read_text(encoding="utf8"))
        if timing["match_ratio"] < 0.93 or hashes != fingerprint(sc):
            raise ApprovalError("Review the transcript and prepare the narration again.")
        scores = scene_scores(path, timing)
        weak = [i for i, score in scores.items() if score < 0.80]
        if not scores or weak:
            raise ApprovalError(f"Check the transcript and retake scenes {weak}.")
        if (path / AUDIO).stat().st_size > notify.MAX_UPLOAD_BYTES:
            raise ApprovalError("Audio exceeds Telegram upload limit.")
        if s.execute(update(Video).where(Video.id == vid, Video.status.in_(READY))
                     .values(status="narration_review")).rowcount != 1:
            raise ApprovalError("Video is not awaiting narration.")
        pending = select(db.Job).where(db.Job.kind.in_(("voice_ingest", "render")),
                                      db.Job.status.in_(("queued", "running")))
        if any(job.payload.get("video_id") == vid for job in s.scalars(pending)):
            raise ApprovalError("A recording or render is already in progress.")
        s.execute(update(Approval).where(Approval.video_id == vid, Approval.kind == "voice",
                                         Approval.decision.is_(None))
                  .values(decision="superseded", decided_at=utcnow()))
        a = Approval(kind="narration", video_id=vid, ref_id=sc.id, payload=hashes,
                     deadline=approvals._deadline("narration"))
        s.add(a)
        s.flush()
        title = s.get(Video, vid).topic
        mins, secs = divmod(round(timing["total"]), 60)
        caption = (f"{title} • Script v{sc.version} • {mins}:{secs:02d}\n"
                   "Local Chatterbox Turbo narration. This replaces the recording request.\n"
                   "Approve to render a preview only. Publishing requires separate approval.")
        buttons = [[("Approve narration", f"narration:{a.id}:approved"), ("Hold", f"narration:{a.id}:hold")]]
        with (path / AUDIO).open("rb") as file:
            msg = notify._call("sendAudio", {"chat_id": notify.chat_id(), "caption": caption,
                               "title": title, "reply_markup": notify.keyboard(buttons)},
                               files={"audio": (AUDIO, file, "audio/mpeg")})
        a.telegram_message_id = msg["message_id"]
        return a.telegram_message_id


def decide(aid, decision, message_id):
    with db.session() as s:
        a = approvals._load_open(s, aid)
        if (a.kind != "narration" or decision not in {"approved", "hold"}
                or not message_id or a.telegram_message_id != message_id):
            raise ApprovalError("Invalid narration request.")
        vid = a.video_id
        sc = approved(s, vid)
        if sc.id != a.ref_id or s.get(Video, vid).status != "narration_review":
            raise ApprovalError("This narration is no longer current.")
        if s.execute(update(Approval).where(Approval.id == aid, Approval.decision.is_(None))
                     .values(decision=decision, decided_at=utcnow())).rowcount != 1:
            raise ApprovalError("Already decided.")
        video = s.get(Video, vid)
        if decision == "hold":
            video.status = "narration_hold"
            return
        try:
            if fingerprint(sc) != a.payload:
                raise ApprovalError("Audio or script changed. Request a new review.")
            for name in MASTER:
                shutil.copyfile(folder(sc) / name, folder(sc).parent / name)
        except OSError as exc:
            raise ApprovalError("Could not load the reviewed audio. No render started.") from exc
        video.status = "voice_ready"
        video.uses_synthetic_media = True
        s.add(db.Job(kind="render", payload={"video_id": vid}))


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--video-id", required=True)
    ap.add_argument("--send", action="store_true", help="Send previously prepared audio instead of generating")
    ap.add_argument("--redo", type=int, nargs="+", default=[])
    ap.add_argument("--take", type=int, default=1)
    args = ap.parse_args()
    settings.load()
    if llm.dry_run():
        ap.error("Live transcription and review require dry run disabled")
    if args.send:
        if args.redo:
            ap.error("Prepare retakes separately before sending")
        print("Telegram message", send(args.video_id))
        return
    with db.session() as s:
        sc = approved(s, args.video_id)
        if s.get(Video, args.video_id).status not in READY:
            raise ApprovalError("Video is not awaiting narration.")
    prepare(sc, args.redo, args.take)


if __name__ == "__main__":
    main()
