"""Interactive Telegram bot: button taps, edit notes, voice-over uploads.

Only messages from TELEGRAM_CHAT_ID are accepted; everyone else is ignored.
    python -m pipeline.stages.approval            # run the bot (long polling)
    python -m pipeline.stages.approval --dry-run  # print a sample ideas card, send nothing
"""
from __future__ import annotations

import asyncio
import os

from telegram import ForceReply, Update
from telegram.error import TelegramError
from telegram.ext import Application, CallbackQueryHandler, CommandHandler, ContextTypes, MessageHandler, filters

from pipeline import db, jobqueue, logs, settings
from pipeline.db import Approval, Video, select
from pipeline.stages.approval import approvals, progress

log = logs.get(__name__)
EDIT_PROMPT = "✏️ Reply to this message with your edit notes for approval #"


def _allowed(update: Update) -> bool:
    chat = update.effective_chat
    return chat is not None and str(chat.id) == os.environ.get("TELEGRAM_CHAT_ID")


async def on_button(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not _allowed(update):
        return
    q = update.callback_query
    try:
        await q.answer()
    except TelegramError as exc:
        # Telegram's spinner deadline is shorter than the approval deadline.
        log.warning("Callback acknowledgment failed (%s), checking the approval", type(exc).__name__)
    kind, aid_s, *rest = q.data.split(":")
    aid = int(aid_s)
    try:
        if kind == "idea":
            idea_id = int(rest[0])
            if idea_id == 0:
                approvals.skip_ideas(aid)
                await q.edit_message_reply_markup(None)
                await q.message.reply_text("Skipped today. Nothing will be made.")
                return
            vid = approvals.pick_idea(aid, idea_id)
            await q.edit_message_reply_markup(None)
            await q.message.reply_text(f"🔎 Researching {vid}. The script card comes next.")
        elif kind == "script":
            decision = rest[0]
            if decision == "edit":
                await q.message.reply_text(f"{EDIT_PROMPT}{aid}", reply_markup=ForceReply(selective=True))
                return
            approvals.decide_script(aid, decision)
            await q.edit_message_reply_markup(None)
            await q.message.reply_text({"approved": "✅ Approved. Recording request coming.",
                                        "rejected": "🗑 Rejected. This video is dropped.",
                                        "regenerate": "🔁 Writing a fresh version."}[decision])
        elif kind == "narration":
            from pipeline.stages.voice import chatterbox
            await asyncio.to_thread(chatterbox.decide, aid, rest[0], q.message.message_id)
            await q.edit_message_reply_markup(None)
            await q.message.reply_text("Narration approved. Rendering the preview. No upload."
                                       if rest[0] == "approved" else "Narration on hold. No render or upload.")
        elif kind == "publish":
            from pipeline import publishing
            publishing.decide(aid, rest[0], q.message.message_id)
            await q.edit_message_reply_markup(None)
            await q.message.reply_text("Public upload authorized." if rest[0] == "yes" else "On hold. No upload.")
        elif kind == "preview":
            decision = rest[0]
            if decision in {"title", "thumb"}:
                idx = int(rest[1])
                approvals.decide_preview(aid, "choose", **({"title_index": idx} if decision == "title"
                                                           else {"thumb_index": idx}))
                await q.message.reply_text(f"Selected {'T' if decision == 'title' else 'P'}{idx + 1}.")
                return
            approvals.decide_preview(aid, decision)
            await q.edit_message_reply_markup(None)
            await q.message.reply_text({"approved": "✅ Preview approved. Checking the upload destination. "
                                                    "Public upload requires separate confirmation.",
                                        "rerender": "🎨 Re-rendering in a different visual style.",
                                        "rejected": "🗑 Rejected."}[decision])
    except approvals.ApprovalError as exc:
        await q.message.reply_text(f"Can't do that: {exc}")


async def on_text(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not _allowed(update):
        return
    msg = update.effective_message
    reply_to = msg.reply_to_message
    if reply_to and reply_to.text and reply_to.text.startswith(EDIT_PROMPT):
        aid = int(reply_to.text.removeprefix(EDIT_PROMPT).strip())
        try:
            approvals.decide_script(aid, "edit", note=msg.text)
            await msg.reply_text("Got it. Revising the script with your notes.")
        except approvals.ApprovalError as exc:
            await msg.reply_text(f"Can't do that: {exc}")


async def on_audio(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    """A voice-over upload. It must reply to the recording request, or go to the only open one."""
    if not _allowed(update):
        return
    msg = update.effective_message
    with db.session() as s:
        q = select(Approval).where(Approval.kind == "voice", Approval.decision.is_(None))
        if msg.reply_to_message:
            q = q.where(Approval.telegram_message_id == msg.reply_to_message.message_id)
        open_ = s.scalars(q).all()
    if len(open_) != 1:
        await msg.reply_text("Please reply to the 🎙 recording request this audio belongs to.")
        return
    a = open_[0]
    media = msg.audio or msg.voice or msg.document
    if media.file_size and media.file_size > 20 * 1024 * 1024:
        inbox = settings.path(settings.load()["voice"]["inbox_dir"], a.video_id)
        await msg.reply_text(f"Bots can only download files up to 20 MB. Please copy it to {inbox}/en.wav instead.")
        return
    f = await media.get_file()
    ext = (getattr(media, "file_name", None) or "voice.ogg").rsplit(".", 1)[-1].lower()
    dest = settings.path(settings.load()["voice"]["inbox_dir"], a.video_id, f"en.{ext}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    await f.download_to_drive(dest)
    with db.session() as s:
        ap = s.get(Approval, a.id)
        ap.decision, ap.decided_at = "approved", db.utcnow()
    jobqueue.enqueue("voice_ingest", {"video_id": a.video_id, "file": str(dest)})
    await msg.reply_text("🎧 Received. Cleaning the audio and building the edit; the preview will follow.")


async def cmd_release(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not _allowed(update):
        return
    with db.session() as s:
        video = s.get(Video, ctx.args[0]) if ctx.args else None
        if not video or video.status != "approved":
            await update.effective_message.reply_text("Use /release <video_id> after approving the preview.")
            return
    if approvals.open_approval("publish", video.id):
        await update.effective_message.reply_text("A confirmation is already open.")
        return
    jobqueue.enqueue("request_publish", {"video_id": video.id})
    await update.effective_message.reply_text("Checking the release. No upload until you confirm.")


async def cmd_status(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not _allowed(update):
        return
    with db.session() as s:
        vids = s.scalars(select(Video).order_by(Video.created_at.desc()).limit(10)).all()
    lines = [f"{v.id}: {v.status}" for v in vids] or ["No videos yet."]
    await update.effective_message.reply_text("\n".join(lines))


async def cmd_revive(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not _allowed(update):
        return
    if not ctx.args:
        await update.effective_message.reply_text("Usage: /revive <video_id>")
        return
    try:
        job = approvals.revive(ctx.args[0])
        await update.effective_message.reply_text(f"Restarted ({job}).")
    except approvals.ApprovalError as exc:
        await update.effective_message.reply_text(f"Can't do that: {exc}")


async def _start_progress(app: Application) -> None:
    app.bot_data["progress_task"] = asyncio.create_task(progress.watch(app.bot))


async def _stop_progress(app: Application) -> None:
    task = app.bot_data.pop("progress_task", None)
    if task:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


def build_app() -> Application:
    app = (Application.builder().token(settings.secret("TELEGRAM_BOT_TOKEN"))
           .post_init(_start_progress).post_stop(_stop_progress).build())
    app.add_handler(CallbackQueryHandler(on_button))
    app.add_handler(CommandHandler("status", cmd_status))
    app.add_handler(CommandHandler("release", cmd_release))
    app.add_handler(CommandHandler("revive", cmd_revive))
    app.add_handler(MessageHandler(filters.AUDIO | filters.VOICE | filters.Document.AUDIO, on_audio))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_text))
    return app


def run() -> None:
    if not os.environ.get("TELEGRAM_CHAT_ID"):
        raise settings.ConfigError("TELEGRAM_CHAT_ID is missing from .env (send /start to your bot, then see the README)")
    build_app().run_polling(allowed_updates=["message", "callback_query"])
