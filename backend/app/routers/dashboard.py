"""One aggregated endpoint powering the dashboard table."""

from collections import defaultdict

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from .. import models
from ..config import settings
from ..db import get_db
from ..services import nudge, queueing, rate_limit
from ..services.discovery import quota

router = APIRouter(prefix="/api/dashboard", tags=["dashboard"])


@router.get("")
def dashboard(db: Session = Depends(get_db)):
    # Batched: a handful of queries total, not a few per company. With the
    # database a network hop away, per-row queries made this take minutes.
    apps = db.scalars(
        select(models.Application)
        .options(selectinload(models.Application.company), selectinload(models.Application.contact))
        .order_by(models.Application.id.desc())
    ).all()

    pending_by_app: dict[int, list[dict]] = defaultdict(list)
    for d in db.scalars(
        select(models.EmailDraft)
        .where(models.EmailDraft.status == "pending")
        .order_by(models.EmailDraft.id)
    ).all():
        pending_by_app[d.application_id].append({"id": d.id, "type": d.type, "subject": d.subject})

    last_reply: dict[int, str] = {}
    for app_id, label in db.execute(
        select(models.ReplyEvent.application_id, models.ReplyEvent.classification)
        .order_by(models.ReplyEvent.id.desc())
    ).all():
        last_reply.setdefault(app_id, label)

    rows = []
    for a in apps:
        company, contact = a.company, a.contact
        rows.append(
            {
                "application_id": a.id,
                "company": company.name if company else "(unknown)",
                "company_id": a.company_id,
                "contact_name": contact.name if contact else None,
                "contact_email": contact.email if contact else None,
                "contact_source": contact.source if contact else None,
                "role": a.role,
                "stage": a.stage,
                "sent_at": a.sent_at,
                "last_contact_at": a.last_contact_at,
                "business_days_silent": (
                    nudge.business_days_silent(a) if a.stage == "sent" else None
                ),
                "last_reply_class": last_reply.get(a.id),
                # Archived rows whose company is back in the outreach queue.
                "requeued": bool(company and company.queue_status == "queued"
                                 and a.stage in queueing.CLOSED_STAGES),
                "pending_drafts": pending_by_app.get(a.id, []),
            }
        )

    # Companies with no application yet — actionable from the UI.
    latest_contact: dict[int, str] = {}
    for company_id, email in db.execute(
        select(models.Contact.company_id, models.Contact.email).order_by(models.Contact.id.desc())
    ).all():
        latest_contact.setdefault(company_id, email)
    # Companies with no open application: never contacted, or back in the
    # queue after a closed one (rejected / bounced), like a re-queued company.
    open_app = select(models.Application.company_id).where(
        models.Application.stage.not_in(queueing.CLOSED_STAGES)
    )
    any_app = select(models.Application.company_id)
    ready = [
        {
            "company_id": c.id,
            "company": c.name,
            "domain": c.domain,
            "contact_email": latest_contact.get(c.id),
            "requeued": c.id in closed_ids,
        }
        for closed_ids in [set(db.scalars(any_app).all())]
        for c in db.scalars(
            select(models.Company)
            .where(
                models.Company.id.not_in(open_app),
                (models.Company.id.not_in(any_app)) | (models.Company.queue_status == "queued"),
            )
            .order_by(models.Company.priority, models.Company.id)
        ).all()
    ]

    return {
        "rows": rows,
        "companies_without_application": ready,
        "sends_today": rate_limit.sends_today(db),
        "daily_cap": settings.daily_send_cap,
        "pending_count": sum(len(r["pending_drafts"]) for r in rows),
        "queue_remaining": db.scalar(
            select(func.count(models.Company.id)).where(
                models.Company.queue_status == "queued"
            )
        )
        or 0,
        "api_quota": quota.status(),
    }
