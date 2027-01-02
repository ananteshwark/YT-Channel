"""Database models. SQLite by default; set DATABASE_URL to a postgres:// URL to switch."""
from __future__ import annotations

import os
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Iterator

from sqlalchemy import JSON, DateTime, Float, ForeignKey, Integer, String, Text, create_engine, inspect, select, text
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker

from pipeline import settings


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class Base(DeclarativeBase):
    pass


class Idea(Base):
    __tablename__ = "ideas"
    id: Mapped[int] = mapped_column(primary_key=True)
    run_date: Mapped[str] = mapped_column(String(10), index=True)
    topic: Mapped[str] = mapped_column(String(300))
    angle: Mapped[str] = mapped_column(Text, default="")
    score: Mapped[float] = mapped_column(Float, default=0.0)
    components: Mapped[dict] = mapped_column(JSON, default=dict)
    evidence: Mapped[list] = mapped_column(JSON, default=list)   # [{source, url, title, metric}]
    status: Mapped[str] = mapped_column(String(20), default="proposed")  # proposed|picked|discarded|expired
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


# Video lifecycle. Nothing moves forward without an explicit approval row.
VIDEO_STATES = (
    "researching", "scripting", "script_review", "awaiting_voice", "narration_review", "narration_hold", "voice_ready",
    "rendering", "preview_review", "approved", "rejected", "expired", "failed",
    "uploading", "processing", "published", "upload_review",
)


class Video(Base):
    __tablename__ = "videos"
    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    idea_id: Mapped[int | None] = mapped_column(ForeignKey("ideas.id"))
    topic: Mapped[str] = mapped_column(String(300))
    angle: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(20), default="researching", index=True)
    structure: Mapped[str] = mapped_column(String(40), default="")
    intro_style: Mapped[str] = mapped_column(String(40), default="")
    pacing: Mapped[str] = mapped_column(String(40), default="")
    visual_style: Mapped[str] = mapped_column(String(40), default="")
    title_options: Mapped[list] = mapped_column(JSON, default=list)
    thumbnail_concepts: Mapped[list] = mapped_column(JSON, default=list)
    chosen_title: Mapped[str] = mapped_column(String(200), default="")
    uses_synthetic_media: Mapped[bool] = mapped_column(default=False)  # drives the disclosure flag
    notes: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class Source(Base):
    __tablename__ = "sources"
    id: Mapped[int] = mapped_column(primary_key=True)
    video_id: Mapped[str] = mapped_column(ForeignKey("videos.id"), index=True)
    ref: Mapped[str] = mapped_column(String(10))           # S1, S2 ... used in the claim sidecar
    url: Mapped[str] = mapped_column(Text)
    domain: Mapped[str] = mapped_column(String(200))
    title: Mapped[str] = mapped_column(Text, default="")
    text_path: Mapped[str] = mapped_column(Text)
    sha256: Mapped[str] = mapped_column(String(64))
    retrieved_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Script(Base):
    __tablename__ = "scripts"
    id: Mapped[int] = mapped_column(primary_key=True)
    video_id: Mapped[str] = mapped_column(ForeignKey("videos.id"), index=True)
    lang: Mapped[str] = mapped_column(String(5), default="en")
    version: Mapped[int] = mapped_column(Integer, default=1)
    text: Mapped[str] = mapped_column(Text)
    json_path: Mapped[str] = mapped_column(Text)
    embedding: Mapped[list | None] = mapped_column(JSON, nullable=True)
    max_similarity: Mapped[float | None] = mapped_column(Float, nullable=True)
    factcheck: Mapped[dict] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(20), default="draft")  # draft|blocked|pending|approved|rejected
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Approval(Base):
    __tablename__ = "approvals"
    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(20))           # ideas|script|voice|preview
    video_id: Mapped[str | None] = mapped_column(String(40), index=True)
    ref_id: Mapped[int | None] = mapped_column(Integer)      # script id etc.
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    telegram_message_id: Mapped[int | None] = mapped_column(Integer)
    requested_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    deadline: Mapped[datetime] = mapped_column(DateTime)
    decision: Mapped[str | None] = mapped_column(String(20))  # approved|rejected|edit|picked|expired
    decision_note: Mapped[str] = mapped_column(Text, default="")
    decided_at: Mapped[datetime | None] = mapped_column(DateTime)


class Job(Base):
    __tablename__ = "jobs"
    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(40), index=True)
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(12), default="queued", index=True)  # queued|running|done|failed
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, default=4)
    run_after: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    last_error: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class ProgressReceipt(Base):
    """Last Telegram progress update delivered for each job, across bot restarts."""
    __tablename__ = "progress_receipts"
    job_id: Mapped[int] = mapped_column(ForeignKey("jobs.id", ondelete="CASCADE"), primary_key=True)
    marker: Mapped[str] = mapped_column(String(120))
    message_id: Mapped[int] = mapped_column(Integer)
    sent_at: Mapped[datetime] = mapped_column(DateTime)


class LlmUsage(Base):
    __tablename__ = "llm_usage"
    id: Mapped[int] = mapped_column(primary_key=True)
    ts: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    task: Mapped[str] = mapped_column(String(40))
    provider: Mapped[str] = mapped_column(String(10))
    model: Mapped[str] = mapped_column(String(60))
    video_id: Mapped[str | None] = mapped_column(String(40))
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cache_read_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cache_write_tokens: Mapped[int] = mapped_column(Integer, default=0)
    web_searches: Mapped[int] = mapped_column(Integer, default=0)
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0)
    request_id: Mapped[str] = mapped_column(String(80), default="")


class QuotaUsage(Base):
    __tablename__ = "quota_usage"
    id: Mapped[int] = mapped_column(primary_key=True)
    day: Mapped[str] = mapped_column(String(10), index=True)   # Pacific date; YouTube quota resets at PT midnight
    api: Mapped[str] = mapped_column(String(30))
    units: Mapped[int] = mapped_column(Integer, default=0)


class Asset(Base):
    """Every third-party asset with its licence (rule 4)."""
    __tablename__ = "assets"
    id: Mapped[int] = mapped_column(primary_key=True)
    video_id: Mapped[str] = mapped_column(String(40), index=True)
    provider: Mapped[str] = mapped_column(String(20))   # pexels|pixabay|own|generated|music
    provider_id: Mapped[str] = mapped_column(String(80), default="")
    url: Mapped[str] = mapped_column(Text, default="")
    author: Mapped[str] = mapped_column(String(200), default="")
    license: Mapped[str] = mapped_column(String(100))
    attribution: Mapped[str] = mapped_column(Text, default="")   # CC BY credit line for the description
    local_path: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


_engine = None
_Session: sessionmaker | None = None


def database_url() -> str:
    default = f"sqlite:///{settings.path('data', 'pipeline.db')}"
    return os.environ.get("DATABASE_URL") or default


def init(url: str | None = None) -> None:
    global _engine, _Session
    url = url or database_url()
    if url.startswith("sqlite:///") and ":memory:" not in url:
        settings.path(url.removeprefix("sqlite:///")).parent.mkdir(parents=True, exist_ok=True)
    _engine = create_engine(url, future=True)
    Base.metadata.create_all(_engine)
    _add_missing_columns(_engine)
    _Session = sessionmaker(_engine, expire_on_commit=False)


def _add_missing_columns(engine) -> None:
    """Tiny forward-only migration: add columns introduced after a table was first created."""
    insp = inspect(engine)
    with engine.begin() as conn:
        for table in Base.metadata.sorted_tables:
            existing = {c["name"] for c in insp.get_columns(table.name)}
            for col in table.columns:
                if col.name not in existing:
                    ddl = col.type.compile(engine.dialect)
                    conn.execute(text(f'ALTER TABLE {table.name} ADD COLUMN {col.name} {ddl}'))


@contextmanager
def session() -> Iterator[Session]:
    if _Session is None:
        init()
    s = _Session()
    try:
        yield s
        s.commit()
    except Exception:
        s.rollback()
        raise
    finally:
        s.close()


__all__ = [
    "Approval", "Asset", "Base", "Idea", "Job", "LlmUsage", "QuotaUsage", "Script", "Source",
    "Video", "init", "select", "session", "utcnow",
]
