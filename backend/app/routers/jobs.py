"""Manual job triggers + reply-event inspection (Phase 4)."""

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from datetime import datetime, timezone

from .. import jobs, models, schemas
from ..db import get_db
from ..services import job_boards, job_log, job_match, llm, queueing

router = APIRouter(prefix="/api", tags=["jobs"])


@router.get("/jobs/status")
def jobs_status():
    """When do the scheduled jobs next fire, and what happened last?

    Answers "did the pipeline run today?" without access to the logs. Jobs are
    driven by /api/cron/tick, so "running" here means "has ticked recently".
    """
    from .. import scheduler

    now = datetime.now(timezone.utc)
    last_runs = job_log.status()
    return {
        "scheduler_running": True,
        "now_utc": now.isoformat(timespec="seconds"),
        "jobs": scheduler.schedule_status(),
        "last_runs": last_runs,
        "llm_spend": llm.spend(),
    }


@router.post("/jobs/poll-replies")
def trigger_poll():
    """Run the reply poller once, now (same code the scheduler runs)."""
    return jobs.poll_replies()


@router.post("/jobs/check-ghosting")
def trigger_ghost_check():
    """Run the ghosting sweep once, now. Only stages drafts; never sends."""
    return jobs.check_ghosting()


@router.post("/jobs/daily-outreach")
def trigger_daily_outreach(
    limit: int | None = Query(default=None),
    background: bool = Query(default=False),
    min_priority: int | None = Query(default=None),
    max_priority: int | None = Query(default=None),
):
    """Work today's batch from the company queue. Stages drafts; never sends.

    Serverless requests can't outlive their response, so this works for up to
    ~3 minutes and returns; ``partial=true`` in the result means it ran out of
    time, and calling again continues with the next companies. ``background`` is
    accepted for compatibility and ignored.
    """
    import time

    return jobs.daily_outreach(
        limit=limit,
        min_priority=min_priority,
        max_priority=max_priority,
        deadline=time.monotonic() + 170,
    )


@router.get("/jobs/matches")
def job_matches(db: Session = Depends(get_db)):
    """Open roles whose full description was compared with the resume, best first."""
    emailed = set(db.scalars(
        select(models.Application.company_id).where(models.Application.sent_at.is_not(None))))
    rows = db.execute(
        select(models.JobMatch, models.JobOpening.location, models.Company.name)
        .join(models.JobOpening, models.JobOpening.url == models.JobMatch.url)
        .join(models.Company, models.Company.id == models.JobMatch.company_id)
        .where(models.JobMatch.score.is_not(None), job_boards.current_openings())
        .order_by(models.JobMatch.score.desc(), models.Company.name)
    ).all()
    return [{**job_match.public(m), "company": name, "company_id": m.company_id,
             "location": job_boards.place(loc) or loc, "emailed": m.company_id in emailed}
            for m, loc, name in rows]


@router.post("/queue/bulk")
def bulk_add_targets(payload: schemas.BulkTargets, db: Session = Depends(get_db)):
    """Add many companies to the outreach queue at once."""
    return queueing.add_targets(db, [t.model_dump() for t in payload.targets])


@router.get("/queue")
def queue_status(db: Session = Depends(get_db)):
    from .. import scheduler
    from ..config import settings

    upcoming = queueing.next_batch(db, 25)
    # Newest contact per upcoming company, in one query.
    contact_for: dict[int, str] = {}
    if upcoming:
        for company_id, email in db.execute(
            select(models.Contact.company_id, models.Contact.email)
            .where(models.Contact.company_id.in_([c.id for c in upcoming]))
            .order_by(models.Contact.id.desc())
        ).all():
            contact_for.setdefault(company_id, email)
    nxt = next(
        (j for j in scheduler.schedule_status() if j["id"] == "daily_outreach"), None
    )
    return {
        "counts": queueing.queue_counts(db),
        # What the next scheduled outreach run will draft: the first
        # ``per_day`` entries of next_up.
        "outreach_enabled": settings.outreach_enabled,
        "per_day": settings.outreach_per_day,
        "next_run": nxt["next_run"] if nxt else None,
        "next_up": [
            {
                "company": c.name,
                "domain": c.domain,
                "target_role": c.target_role,
                "resume_variant": c.resume_variant,
                "priority": c.priority,
                "contact_email": contact_for.get(c.id),
            }
            for c in upcoming
        ],
    }


@router.get("/reply-events", response_model=list[schemas.ReplyEventOut])
def list_reply_events(db: Session = Depends(get_db)):
    return db.scalars(
        select(models.ReplyEvent).order_by(models.ReplyEvent.id.desc())
    ).all()
