"""Send a batch of approved drafts, spaced out like a human.

The user approves the whole set with one click ("Approve all"); this module then
works through that fixed snapshot of draft ids, approving and sending one at a
time with a randomised 1-3 minute gap. Firing 50 emails in the same second is the
pattern Gmail's abuse heuristics look for, so the gap is the point.

Only drafts that were pending at click time are included — anything drafted while
a run is in progress waits for the next explicit approval.

Serverless design: there is no long-lived worker thread. The run's whole state
(draft ids, position, counters, ``next_send_at``) lives in the app_state table,
and ``tick()`` sends at most one due draft per call. Ticks come from the
per-minute cron (``/api/cron/tick``) and from the dashboard's progress polling,
so a run advances while the dashboard is open even without a cron. A lease
guarantees two overlapping ticks can never send the same draft.

A run can be scheduled for later (e.g. Monday morning, so cold email doesn't land
over a weekend) — it's just a ``next_send_at`` in the future.
"""

from __future__ import annotations

import random
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from ..db import SessionLocal
from ..models import EmailDraft
from . import job_log, rate_limit, send, state_store

MIN_GAP_S = 60
MAX_GAP_S = 180
RATE_LIMIT_BACKOFF_S = 75  # Gmail's per-user quota is per minute
RATE_LIMIT_RETRIES = 3     # waits 75s, 150s, 225s before giving up on a draft

STATE_KEY = "bulk_send"
LEASE = "bulk_send"
LEASE_TTL_S = 120  # comfortably longer than one Gmail send


def _now_dt() -> datetime:
    return datetime.now(timezone.utc)


def _now() -> str:
    return _now_dt().isoformat(timespec="seconds")


def _load() -> dict:
    return state_store.load(STATE_KEY, {"running": False}) or {"running": False}


def _public(state: dict) -> dict:
    """State as the dashboard sees it (without the internal id list)."""
    return {k: v for k, v in state.items() if k not in ("ids", "pos", "retries")}


def status() -> dict:
    return _public(_load())


def stop() -> dict:
    """Stop a run in progress, or cancel a scheduled one. Unsent drafts stay pending."""
    state = _load()
    if state.get("running"):
        state["running"] = False
        state["next_send_at"] = None
        state["last_error"] = (
            "Scheduled send cancelled; drafts left pending."
            if state.get("scheduled_for")
            else "Stopped; remaining drafts left pending."
        )
        state["scheduled_for"] = None
        state["finished_at"] = _now()
        state_store.save(STATE_KEY, state)
    return _public(state)


def start(at: datetime | None = None, draft_type: str | None = None) -> dict:
    """Snapshot every pending draft and send them now, or at ``at`` (UTC-aware).

    ``draft_type`` (e.g. 'outreach' or 'nudge1') limits the snapshot to that
    type, so a day's cold outreach can go out without the follow-ups or vice
    versa. Returns the new state.
    """
    if at is not None:
        if at.tzinfo is None:
            raise ValueError("Scheduled time must include a timezone")
        if at <= _now_dt():
            at = None  # a time in the past just means "now"
    current = _load()
    if current.get("running"):
        return _public(current)

    db = SessionLocal()
    try:
        ids = list(
            db.scalars(
                select(EmailDraft.id)
                .where(
                    EmailDraft.status == "pending",
                    *([EmailDraft.type == draft_type] if draft_type else []),
                )
                .order_by(EmailDraft.id)
            ).all()
        )
    finally:
        db.close()

    state = {
        "running": bool(ids),
        "total": len(ids),
        "sent": 0,
        "failed": 0,
        "skipped": 0,
        "started_at": None if at else _now(),
        "scheduled_for": at.isoformat(timespec="seconds") if at else None,
        "next_send_at": (at or _now_dt()).isoformat(timespec="seconds"),
        "last_error": None,
        "ids": ids,
        "pos": 0,
        "retries": 0,
    }
    state_store.save(STATE_KEY, state)
    if ids and at is None:
        tick()  # send the first one right away
        state = _load()
    return _public(state)


def _send_one(draft_id: int) -> str:
    """Approve + send a single draft. Returns 'sent' | 'skipped' | 'cap'.

    Raises on failure; a Gmail quota error is re-raised for the caller to retry.
    """
    db = SessionLocal()
    try:
        draft = db.get(EmailDraft, draft_id)
        if draft is None or draft.status != "pending":
            return "skipped"  # edited, rejected or sent elsewhere since the click
        draft.status = "approved"
        draft.approved_at = _now_dt()
        db.commit()
        try:
            send.send_approved_draft(db, draft_id)
        except rate_limit.RateLimitExceeded:
            # Put it back so it isn't left approved-but-unsent.
            draft.status = "pending"
            draft.approved_at = None
            db.commit()
            return "cap"
        except send.DuplicateContact:
            draft.status = "rejected"
            draft.approved_at = None
            if draft.application and draft.application.stage in ("draft", "pending_approval"):
                draft.application.stage = "duplicate_suppressed"
            db.commit()
            return "skipped"
        except Exception:
            # Leave it pending for a retry rather than stuck in 'approved'.
            db.rollback()
            draft = db.get(EmailDraft, draft_id)
            if draft and draft.status == "approved":
                draft.status = "pending"
                draft.approved_at = None
                db.commit()
            raise
        return "sent"
    finally:
        db.close()


def _finish(state: dict) -> None:
    state["running"] = False
    state["next_send_at"] = None
    state["finished_at"] = _now()
    summary = {
        k: v for k, v in _public(state).items() if isinstance(v, (int, str)) and k != "ids"
    }
    job_log.record("bulk_send", result=summary)


def tick() -> dict:
    """Send the next draft if one is due. Safe to call as often as you like."""
    state = _load()
    if not state.get("running"):
        return {"bulk_send": "idle"}
    nxt = state.get("next_send_at")
    if nxt and datetime.fromisoformat(nxt) > _now_dt():
        return {"bulk_send": "waiting", "next_send_at": nxt}
    if not state_store.acquire_lease(LEASE, LEASE_TTL_S):
        return {"bulk_send": "busy"}
    try:
        state = _load()  # re-read under the lease: another tick may have moved on
        if not state.get("running"):
            return {"bulk_send": "idle"}
        nxt = state.get("next_send_at")
        if nxt and datetime.fromisoformat(nxt) > _now_dt():
            return {"bulk_send": "waiting", "next_send_at": nxt}

        if state.get("scheduled_for"):
            state["scheduled_for"] = None
            state["started_at"] = _now()

        ids: list[int] = state.get("ids", [])
        pos: int = state.get("pos", 0)
        if pos >= len(ids):
            _finish(state)
            state_store.save(STATE_KEY, state)
            return {"bulk_send": "finished"}

        draft_id = ids[pos]
        try:
            outcome = _send_one(draft_id)
        except Exception as e:  # noqa: BLE001 - one bad draft shouldn't end the run
            quota = "rateLimitExceeded" in str(e) or "Quota exceeded" in str(e)
            retries = state.get("retries", 0)
            if quota and retries < RATE_LIMIT_RETRIES:
                # Gmail's per-minute quota is shared with the reply poller; nothing
                # was sent, so wait it out and retry the same draft.
                state["retries"] = retries + 1
                state["next_send_at"] = (
                    _now_dt() + timedelta(seconds=RATE_LIMIT_BACKOFF_S * (retries + 1))
                ).isoformat(timespec="seconds")
                state_store.save(STATE_KEY, state)
                return {"bulk_send": "rate_limited", "draft_id": draft_id}
            state["failed"] = state.get("failed", 0) + 1
            state["last_error"] = f"draft {draft_id}: {type(e).__name__}: {e}"[:300]
            outcome = "failed"

        state["retries"] = 0
        if outcome == "cap":
            state["last_error"] = "Daily send cap reached; remaining drafts left pending."
            _finish(state)
            state_store.save(STATE_KEY, state)
            return {"bulk_send": "cap"}

        if outcome in ("sent", "skipped"):
            state[outcome] = state.get(outcome, 0) + 1
        state["pos"] = pos + 1

        latest = _load()
        if not latest.get("running"):
            # Stopped from the dashboard while this draft was sending.
            state.update(running=False, next_send_at=None,
                         last_error=latest.get("last_error"),
                         finished_at=latest.get("finished_at") or _now())
        elif state["pos"] >= len(ids):
            _finish(state)
        else:
            gap = 0 if outcome == "skipped" else random.uniform(MIN_GAP_S, MAX_GAP_S)
            state["next_send_at"] = (_now_dt() + timedelta(seconds=gap)).isoformat(
                timespec="seconds"
            )
        state_store.save(STATE_KEY, state)
        return {"bulk_send": outcome, "draft_id": draft_id}
    finally:
        state_store.release_lease(LEASE)


def resume_schedule() -> None:
    """Kept for compatibility: runs persist in the DB and resume on the next tick."""
    return None
