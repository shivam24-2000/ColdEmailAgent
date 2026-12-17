from datetime import datetime, timezone

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Integer,
    LargeBinary,
    String,
    Text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


# ---- Stage / status vocabularies (kept as plain strings in SQLite) ----
# Application.stage:
#   draft | pending_approval | sent | recruiter_reply | interview_request
#   | rejection | ghosted_dead | bounced
# EmailDraft.type:   outreach | nudge1 | nudge2
# EmailDraft.status: pending | approved | sent | rejected
# Contact.source:    prospeo | hunter | snov | manual | scrape | pattern_verified | scrape_generic | guessed_inbox


class Company(Base):
    __tablename__ = "companies"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(255))
    domain: Mapped[str | None] = mapped_column(String(255), nullable=True)
    careers_url: Mapped[str | None] = mapped_column(String(512), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Outreach queue: the daily routine works through 'queued' companies in
    # priority order. 'done' = drafted, 'skipped' = no contact found / excluded.
    target_role: Mapped[str | None] = mapped_column(String(255), nullable=True)
    resume_variant: Mapped[str | None] = mapped_column(String(32), nullable=True)
    queue_status: Mapped[str] = mapped_column(String(16), default="queued")
    priority: Mapped[int] = mapped_column(Integer, default=100)  # lower = sooner
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    contacts: Mapped[list["Contact"]] = relationship(
        back_populates="company", cascade="all, delete-orphan"
    )
    applications: Mapped[list["Application"]] = relationship(
        back_populates="company", cascade="all, delete-orphan"
    )


class Contact(Base):
    __tablename__ = "contacts"

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"))
    name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    email: Mapped[str] = mapped_column(String(320))
    title: Mapped[str | None] = mapped_column(String(255), nullable=True)
    source: Mapped[str] = mapped_column(String(32))  # see Contact.source above
    verified: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    company: Mapped["Company"] = relationship(back_populates="contacts")


class Application(Base):
    __tablename__ = "applications"

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"))
    contact_id: Mapped[int | None] = mapped_column(
        ForeignKey("contacts.id"), nullable=True
    )
    role: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # Which role-specific resume PDF to attach (see services/resume.py).
    resume_variant: Mapped[str | None] = mapped_column(String(32), nullable=True)
    stage: Mapped[str] = mapped_column(String(32), default="draft")
    gmail_thread_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_contact_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    company: Mapped["Company"] = relationship(back_populates="applications")
    contact: Mapped["Contact | None"] = relationship()
    drafts: Mapped[list["EmailDraft"]] = relationship(
        back_populates="application", cascade="all, delete-orphan"
    )
    reply_events: Mapped[list["ReplyEvent"]] = relationship(
        back_populates="application", cascade="all, delete-orphan"
    )
    nudge_history: Mapped[list["NudgeHistory"]] = relationship(
        back_populates="application", cascade="all, delete-orphan"
    )


class BackupContact(Base):
    """A second person at a company, emailed only if the first stays silent."""

    __tablename__ = "backup_contacts"

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    email: Mapped[str] = mapped_column(String(320))
    title: Mapped[str | None] = mapped_column(String(255), nullable=True)
    source: Mapped[str] = mapped_column(String(32))
    verified: Mapped[bool] = mapped_column(Boolean, default=False)
    used_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class JobBoard(Base):
    """Where a company posts jobs. ``kind`` is NULL when no public board was found."""

    __tablename__ = "job_boards"

    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), primary_key=True)
    kind: Mapped[str | None] = mapped_column(String(16), nullable=True)
    slug: Mapped[str | None] = mapped_column(String(255), nullable=True)
    checked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class JobOpening(Base):
    """An open role that fits the candidate, refreshed daily from the job board."""

    __tablename__ = "job_openings"

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    title: Mapped[str] = mapped_column(String(255))
    location: Mapped[str | None] = mapped_column(String(255), nullable=True)
    region: Mapped[str] = mapped_column(String(16))  # India | Remote
    url: Mapped[str] = mapped_column(String(1024))
    score: Mapped[int] = mapped_column(Integer, default=0)
    first_seen: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    last_seen: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class JobMatch(Base):
    """A posting's full description compared with the resume (services/job_match)."""

    __tablename__ = "job_matches"

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    url: Mapped[str] = mapped_column(String(1024), unique=True)
    title: Mapped[str] = mapped_column(String(255))
    score: Mapped[int | None] = mapped_column(Integer, nullable=True)  # NULL: couldn't be read
    details: Mapped[str | None] = mapped_column(Text, nullable=True)  # JSON from judge()
    rules: Mapped[str] = mapped_column(String(16))  # resume + scoring rules it was judged by
    checked_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class EmailDraft(Base):
    __tablename__ = "email_drafts"

    id: Mapped[int] = mapped_column(primary_key=True)
    application_id: Mapped[int] = mapped_column(ForeignKey("applications.id"))
    type: Mapped[str] = mapped_column(String(16))  # outreach|nudge1|nudge2
    subject: Mapped[str] = mapped_column(String(512))
    body: Mapped[str] = mapped_column(Text)
    attachment_paths: Mapped[str | None] = mapped_column(Text, nullable=True)  # JSON list
    batch_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="pending")
    approved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    gmail_message_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    application: Mapped["Application"] = relationship(back_populates="drafts")


class ReplyEvent(Base):
    __tablename__ = "reply_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    application_id: Mapped[int] = mapped_column(ForeignKey("applications.id"))
    gmail_message_id: Mapped[str] = mapped_column(String(64))
    classification: Mapped[str] = mapped_column(String(32))
    snippet: Mapped[str | None] = mapped_column(Text, nullable=True)
    classified_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    application: Mapped["Application"] = relationship(back_populates="reply_events")


class NudgeHistory(Base):
    __tablename__ = "nudge_history"

    id: Mapped[int] = mapped_column(primary_key=True)
    application_id: Mapped[int] = mapped_column(ForeignKey("applications.id"))
    nudge_number: Mapped[int] = mapped_column(Integer)  # 1 or 2
    draft_id: Mapped[int | None] = mapped_column(
        ForeignKey("email_drafts.id"), nullable=True
    )
    sent_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    application: Mapped["Application"] = relationship(back_populates="nudge_history")


# ---- Serverless support -----------------------------------------------------
# On Vercel the filesystem is ephemeral and read-only, so state that used to live
# in JSON files beside the DB (job history, quota flags, LLM ledger, bulk-send
# progress) lives here instead, and resume PDFs are stored as blobs.


class AppState(Base):
    """Small JSON documents keyed by name (replaces the old *.json state files)."""

    __tablename__ = "app_state"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(Text, default="{}")  # JSON
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class JobLease(Base):
    """Mutual exclusion between overlapping cron invocations."""

    __tablename__ = "job_leases"

    name: Mapped[str] = mapped_column(String(64), primary_key=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class ResumeFile(Base):
    """Resume PDF variants, so attachments survive without a local assets/ dir."""

    __tablename__ = "resume_files"

    variant: Mapped[str] = mapped_column(String(32), primary_key=True)
    filename: Mapped[str] = mapped_column(String(255))
    data: Mapped[bytes] = mapped_column(LargeBinary)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )
