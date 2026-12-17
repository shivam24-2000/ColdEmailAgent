"""Helpers to create Application rows and generate outreach EmailDrafts.

Shared by the applications and drafts routers (single- and batch-generation).
"""

from __future__ import annotations

import json

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import settings
from ..models import Application, Company, Contact, EmailDraft
from . import job_boards, job_match, personalize
from .resume import resume_ref


def default_attachments(resume_variant: str | None = None) -> list[str]:
    """Resume-only outreach, using the role-specific variant for this application."""
    return [resume_ref(resume_variant)]


# Contact sources whose names are trustworthy enough to greet: picked by a person
# or returned by a people-search provider. Names scraped from web pages are
# skipped, since they can be link text ("Click Here") rather than a person.
NAMED_SOURCES = {"manual", "hunter", "snov", "prospeo"}


def greeting_name(contact: Contact | None) -> str | None:
    """The name to greet ("Hi Priya,"), or None for the generic "Hi,"."""
    if contact is None or contact.source not in NAMED_SOURCES:
        return None
    name = (contact.name or "").strip()
    return name if name and name.split()[0].isalpha() else None


def latest_contact(db: Session, company_id: int) -> Contact | None:
    return db.scalar(
        select(Contact)
        .where(Contact.company_id == company_id)
        .order_by(Contact.id.desc())
    )


def ensure_application(
    db: Session,
    company_id: int,
    role: str,
    contact_id: int | None = None,
    resume_variant: str | None = None,
) -> Application:
    """Reuse a company's open application if one exists, else create one."""
    if contact_id is None:
        c = latest_contact(db, company_id)
        contact_id = c.id if c else None

    existing = db.scalar(
        select(Application).where(
            Application.company_id == company_id,
            Application.stage.in_(["draft", "pending_approval"]),
        )
    )
    if existing:
        if contact_id and not existing.contact_id:
            existing.contact_id = contact_id
        if role:
            existing.role = role
        if resume_variant:
            existing.resume_variant = resume_variant
        db.commit()
        return existing

    app = Application(
        company_id=company_id,
        contact_id=contact_id,
        role=role,
        resume_variant=resume_variant,
        stage="draft",
    )
    db.add(app)
    db.commit()
    db.refresh(app)
    return app


def generate_draft_for_application(
    db: Session, app: Application, batch_id: str | None = None
) -> EmailDraft:
    company = db.get(Company, app.company_id)
    if not company:
        raise ValueError(f"Company {app.company_id} not found for application {app.id}")

    contact = db.get(Contact, app.contact_id) if app.contact_id else None
    opening = job_boards.best_opening(db, company.id)
    if opening:
        app.role = opening.title
        match = job_match.for_text(db, company.id, opening.url)
        meets = [r["text"] for r in job_match.public(match)["requirements"]
                 if r["status"] == "met" and r["kind"] in ("core", "must")] if match else []
    result = personalize.generate_outreach(
        company_name=company.name,
        company_domain=company.domain,
        company_notes=company.notes,
        role=app.role or settings.default_target_role,
        resume_variant=app.resume_variant,
        greet_name=greeting_name(contact),
        recipient_title=contact.title if contact else None,
        opening={"title": opening.title, "location": job_boards.place(opening.location), "url": opening.url,
                 "meets": meets}
        if opening else None,
    )

    draft = EmailDraft(
        application_id=app.id,
        type="outreach",
        subject=result["subject"],
        body=result["body"],
        attachment_paths=json.dumps(default_attachments(app.resume_variant)),
        batch_id=batch_id,
        status="pending",
    )
    db.add(draft)
    app.stage = "pending_approval"
    db.commit()
    db.refresh(draft)
    return draft
