"""The Telegram cards the worker sends. Each one opens an Approval with a deadline."""
from __future__ import annotations

import json
from pathlib import Path

from pipeline import db, jobqueue, notify, settings
from pipeline.db import Idea, Script, Source, Video, select
from pipeline.stages.approval import approvals


@jobqueue.handler("send_ideas")
def send_ideas(payload: dict) -> None:
    with db.session() as s:
        ideas = s.scalars(select(Idea).where(Idea.id.in_(payload["idea_ids"])).order_by(Idea.score.desc())).all()
    if not ideas:
        notify.send("No in-niche ideas today. Nothing to pick; the pipeline will try again tomorrow.")
        return
    aid = approvals.create("ideas", payload={"idea_ids": [i.id for i in ideas]})
    lines = [f"☀️ Today's top {len(ideas)} ideas for The Why Ledger. Tap one to research it.\n"]
    for n, i in enumerate(ideas, 1):
        ev = i.evidence[0]["url"] if i.evidence else ""
        lines.append(f"{n}. {i.topic}  [{i.score:.2f}]\n   ↳ {i.angle}\n   {ev}")
    lines.append(f"\nNo pick within {settings.load()['schedule']['approval_timeout_hours']}h = nothing happens.")
    buttons = [[(f"{n}", f"idea:{aid}:{i.id}") for n, i in enumerate(ideas[k:k + 5], k + 1)]
               for k in range(0, len(ideas), 5)]
    buttons.append([("Skip today", f"idea:{aid}:0")])
    approvals.set_message(aid, notify.send("\n".join(lines), buttons))


def script_markdown(video: Video, script: Script, sources: list[Source]) -> str:
    data = json.loads(Path(script.json_path).read_text(encoding="utf-8"))
    out = [f"# {video.topic}", f"_{video.angle}_", "",
           f"Structure: {video.structure} · intro: {video.intro_style} · pacing: {video.pacing} · "
           f"visual style: {video.visual_style}", ""]
    for sc in data["scenes"]:
        refs = sorted({r for c in sc.get("claims", []) for r in c["source_refs"]})
        out.append(f"## [{sc['id']}] {sc['section']}" + (f"  (sources: {', '.join(refs)})" if refs else ""))
        out.append(sc["narration"])
        if sc.get("on_screen_text"):
            out.append(f"> on screen: {sc['on_screen_text']}")
        out.append(f"> visual: {sc['visual']['type']}: {sc['visual'].get('query') or sc['visual'].get('description', '')}")
        out.append("")
    out.append("## Sources")
    cited = {r for sc in data["scenes"] for c in sc["claims"] for r in c["source_refs"]}
    cited.update(sc["visual"]["chart"]["source_ref"] for sc in data["scenes"])
    out += [f"- {src.ref}: {src.title or src.domain} <{src.url}>" for src in sources if src.ref in cited]
    return "\n".join(out)


@jobqueue.handler("send_script")
def send_script(payload: dict) -> None:
    vid = payload["video_id"]
    with db.session() as s:
        video = s.get(Video, vid)
        script = s.scalars(select(Script).where(Script.video_id == vid, Script.lang == "en")
                           .order_by(Script.version.desc())).first()
        sources = s.scalars(select(Source).where(Source.video_id == vid).order_by(Source.id)).all()
        video.status = "script_review"
    fc = script.factcheck
    md_path = Path(script.json_path).with_suffix(".md")
    md_path.write_text(script_markdown(video, script, sources), encoding="utf-8")
    words = len(script.text.split())
    minutes = words / settings.load()["long_form"]["words_per_minute"]
    flags = fc.get("blocking", [])
    warn = fc.get("warnings", [])
    summary = [
        f"📝 Script v{script.version}: {video.topic}",
        f"{words} words ≈ {minutes:.1f} min · {len(sources)} sources · "
        f"{fc.get('claims_supported', 0)}/{fc.get('claims_total', 0)} claims verified",
        f"Similarity to recent scripts: {script.max_similarity or 0:.2f} (limit 0.85)",
    ]
    if flags:
        summary.append("\n⛔ Blocking issues (approve is disabled):\n" + "\n".join(f"• {f}" for f in flags[:12]))
    if warn:
        summary.append("\n⚠️ Warnings:\n" + "\n".join(f"• {w}" for w in warn[:8]))
    summary.append("\nTitle options:\n" + "\n".join(f"{n}. {t['title']}" for n, t in enumerate(video.title_options, 1)))
    aid = approvals.create("script", video_id=vid, ref_id=script.id)
    row = [] if script.status == "blocked" else [("✅ Approve", f"script:{aid}:approved")]
    buttons = [row + [("✏️ Edit", f"script:{aid}:edit")],
               [("🔁 Regenerate", f"script:{aid}:regenerate"), ("🗑 Reject", f"script:{aid}:rejected")]]
    approvals.set_message(aid, notify.send_file(md_path, "\n".join(summary)[:1024], buttons))
    if len("\n".join(summary)) > 1024:
        notify.send("\n".join(summary))


@jobqueue.handler("request_voice")
def request_voice(payload: dict) -> None:
    vid = payload["video_id"]
    with db.session() as s:
        script = s.scalars(select(Script).where(Script.video_id == vid, Script.lang == "en",
                                                Script.status == "approved")).first()
    data = json.loads(Path(script.json_path).read_text(encoding="utf-8"))
    prompter = settings.output_dir(vid, "en") / "teleprompter.txt"
    prompter.write_text("\n\n".join(f"[{sc['id']}]\n{sc['narration']}" for sc in data["scenes"]), encoding="utf-8")
    inbox = settings.path(settings.load()["voice"]["inbox_dir"], vid)
    inbox.mkdir(parents=True, exist_ok=True)
    aid = approvals.create("voice", video_id=vid)
    caption = (f"🎙 Script approved. Please record the English voice-over for {vid}.\n"
               "Quiet room, phone or mic 15–20 cm away, one continuous take (pauses between scenes are fine).\n"
               f"Reply to this message with the audio file, or drop it in {inbox}/en.wav.")
    approvals.set_message(aid, notify.send_file(prompter, caption))


@jobqueue.handler("send_preview")
def send_preview(payload: dict) -> None:
    vid = payload["video_id"]
    with db.session() as s:
        video = s.get(Video, vid)
        video.status = "preview_review"
    out = settings.output_dir(vid, "en")
    aid = approvals.create("preview", video_id=vid)
    titles = "\n".join(f"T{n}. {t['title']}" for n, t in enumerate(video.title_options, 1))
    thumbs = "\n".join(f"P{n}. \"{t['text']}\": {t['concept']}" for n, t in enumerate(video.thumbnail_concepts, 1))
    notify.send_file(out / "preview.mp4", f"🎬 Preview: {video.topic}", as_video=True)
    buttons = [
        [(f"T{n}", f"preview:{aid}:title:{n - 1}") for n in range(1, len(video.title_options) + 1)],
        [(f"P{n}", f"preview:{aid}:thumb:{n - 1}") for n in range(1, len(video.thumbnail_concepts) + 1)],
        [("✅ Approve", f"preview:{aid}:approved"), ("🎨 Re-render", f"preview:{aid}:rerender"),
         ("🗑 Reject", f"preview:{aid}:rejected")],
    ]
    text = (f"Pick one title (T) and one thumbnail concept (P), then Approve.\n\n{titles}\n\n{thumbs}\n\n"
            f"Full-res master: {out / 'master.mp4'}\nCaptions: {out / 'captions.en.srt'}\n"
            "Approval marks the preview ready. A separate confirmation is required for public upload.")
    approvals.set_message(aid, notify.send(text, buttons))
