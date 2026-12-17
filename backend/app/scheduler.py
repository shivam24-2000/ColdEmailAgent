"""Cron-driven job runner (replaces the in-process APScheduler).

Serverless functions can't keep a scheduler thread alive, so every trigger —
Vercel Cron, an external pinger, or the local dev loop in main.py — calls
``tick()``, which decides from state stored in Postgres what is due and runs it:

- bulk_send       one due draft per tick (gaps of 1-3 min between sends)
- poll_replies    every ``REPLY_POLL_MINUTES``
- check_ghosting  once per UTC day, at or after ``GHOST_CHECK_HOUR``
- daily_outreach  weekdays at or after ``OUTREACH_HOUR`` (if enabled), split
                  across ticks so each invocation stays inside the time limit

Calling ``tick()`` more often than needed is harmless: jobs that aren't due are
skipped, and leases stop overlapping invocations from running a job twice.
"""

from __future__ import annotations

import logging
import time
from datetime import datetime, timedelta, timezone

from .config import settings
from .jobs import (
    MISSES_PER_DRAFT,
    check_ghosting,
    daily_outreach,
    match_openings,
    poll_replies,
    refresh_openings,
    second_contacts,
)
from .services import bulk_send, job_log, state_store

_log = logging.getLogger("applier.jobs")

STATE_KEY = "scheduler"
JOB_LEASE_TTL_S = 330  # just over Vercel's 300s function limit
# Stop starting new outreach companies after this long; one company (scrape +
# LLM draft) can take ~60-90s, which must still fit in the 300s limit.
DEFAULT_BUDGET_S = 170.0


_EPOCH = datetime.fromtimestamp(0, tz=timezone.utc)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime | None) -> str | None:
    return dt.isoformat(timespec="seconds") if dt else None


def _run(job_id: str, fn, *args, **kwargs):
    """Run a job, logging and persisting its outcome either way."""
    _log.info("job %s starting", job_id)
    try:
        result = fn(*args, **kwargs)
    except Exception as e:  # noqa: BLE001 - never let one job break the tick
        _log.exception("job %s FAILED", job_id)
        job_log.record(job_id, error=f"{type(e).__name__}: {e}")
        return {"error": f"{type(e).__name__}: {e}"[:300]}
    _log.info("job %s finished: %s", job_id, result)
    job_log.record(job_id, result=result if isinstance(result, dict) else None)
    return result


# ---- When is each job next due? ---------------------------------------------


def _poll_due_at(state: dict) -> datetime:
    last = state.get("poll_replies", {}).get("last_started")
    if not last:
        return _EPOCH  # never run: due immediately
    return datetime.fromisoformat(last) + timedelta(minutes=settings.reply_poll_minutes)


def _daily_due_at(last_day: str | None, hour: int, weekdays_only: bool) -> datetime:
    now = _now()
    day = now.replace(hour=hour, minute=0, second=0, microsecond=0)
    for _ in range(8):
        if (
            (not weekdays_only or day.weekday() < 5)
            and day.date().isoformat() != last_day
            and (day.date() >= now.date())
        ):
            return day
        day += timedelta(days=1)
    return day


def _ghost_due_at(state: dict) -> datetime:
    return _daily_due_at(
        state.get("check_ghosting", {}).get("last_day"), settings.ghost_check_hour, False
    )


def _openings_due_at(state: dict) -> datetime | None:
    """An hour before outreach, so the day's drafts use this morning's jobs."""
    if not settings.outreach_enabled:
        return None
    o = state.get("refresh_openings", {})
    if o.get("day") == _now().date().isoformat() and not o.get("complete"):
        return _EPOCH
    return _daily_due_at(
        o.get("day") if o.get("complete") else None,
        max(settings.outreach_hour - 1, 0), True,
    )


def _outreach_due_at(state: dict) -> datetime | None:
    if not settings.outreach_enabled:
        return None
    o = state.get("daily_outreach", {})
    today = _now().date().isoformat()
    finished_day = o.get("day") if o.get("complete") else None
    if o.get("day") == today and not o.get("complete"):
        return _EPOCH  # today's batch is part-way through: due now
    return _daily_due_at(finished_day, settings.outreach_hour, True)


def schedule_status() -> list[dict]:
    """Next run per job, for the dashboard (same shape as the APScheduler era)."""
    state = state_store.load(STATE_KEY, {}) or {}
    now = _now()
    rows = [
        ("poll_replies", f"interval[{settings.reply_poll_minutes}m]", _poll_due_at(state)),
        ("check_ghosting", f"daily[{settings.ghost_check_hour:02d}:00 UTC]", _ghost_due_at(state)),
    ]
    if settings.outreach_enabled:
        rows.append(
            ("daily_outreach", f"mon-fri[{settings.outreach_hour:02d}:00 UTC]",
             _outreach_due_at(state))
        )
    return [
        {
            "id": job_id,
            "trigger": trigger,
            "next_run": _iso(max(nxt, now)) if nxt else None,
            "in_seconds": max(0, int((nxt - now).total_seconds())) if nxt else None,
        }
        for job_id, trigger, nxt in rows
    ]


# ---- The tick ---------------------------------------------------------------


def _with_lease(name: str, fn):
    if not state_store.acquire_lease(f"job:{name}", JOB_LEASE_TTL_S):
        return {"skipped": "already running"}
    try:
        return fn()
    finally:
        state_store.release_lease(f"job:{name}")


def _update_state(job_id: str, **fields) -> None:
    state = state_store.load(STATE_KEY, {}) or {}
    state.setdefault(job_id, {}).update(fields)
    state_store.save(STATE_KEY, state)


def tick(budget_s: float = DEFAULT_BUDGET_S) -> dict:
    """Run everything that's due. Returns a per-job summary."""
    deadline = time.monotonic() + budget_s
    now = _now()
    state = state_store.load(STATE_KEY, {}) or {}
    out: dict = {"at": _iso(now)}

    out["bulk_send"] = bulk_send.tick()

    if _poll_due_at(state) <= now:
        def do_poll():
            _update_state("poll_replies", last_started=_iso(now))
            return _run("poll_replies", poll_replies)

        out["poll_replies"] = _with_lease("poll_replies", do_poll)

    if _ghost_due_at(state) <= now:
        def do_ghost():
            _update_state("check_ghosting", last_day=now.date().isoformat())
            return _run("check_ghosting", check_ghosting)

        out["check_ghosting"] = _with_lease("check_ghosting", do_ghost)
        out["second_contacts"] = _with_lease(
            "second_contacts",
            lambda: _run("second_contacts", second_contacts, deadline=deadline),
        )

    due = _openings_due_at(state)
    if due is not None and due <= now and time.monotonic() < deadline:
        def do_openings():
            today = now.date().isoformat()
            result = _run("refresh_openings", refresh_openings, deadline=deadline)
            # An error waits for tomorrow rather than failing every minute.
            _update_state("refresh_openings", day=today, complete=not result.get("partial"))
            return result

        out["refresh_openings"] = _with_lease("refresh_openings", do_openings)

    # Score the new roles once today's list is in.
    state = state_store.load(STATE_KEY, {}) or {}
    today = now.date().isoformat()
    listed, scored = state.get("refresh_openings", {}), state.get("match_openings", {})
    if (
        listed.get("day") == today and listed.get("complete")
        and not (scored.get("day") == today and scored.get("complete"))
        and time.monotonic() < deadline
    ):
        def do_match():
            result = _run("match_openings", match_openings, deadline=deadline)
            _update_state("match_openings", day=today, complete=not result.get("partial"))
            return result

        out["match_openings"] = _with_lease("match_openings", do_match)

    due = _outreach_due_at(state)
    if due is not None and due <= now and time.monotonic() < deadline:
        def do_outreach():
            s = state_store.load(STATE_KEY, {}) or {}
            o = s.get("daily_outreach", {})
            today = now.date().isoformat()
            done_today = o.get("attempted", 0) if o.get("day") == today else 0
            missed_today = o.get("missed", 0) if o.get("day") == today else 0
            misses_left = MISSES_PER_DRAFT * settings.outreach_per_day - missed_today
            remaining = max(0, settings.outreach_per_day - done_today)
            if remaining == 0 or misses_left <= 0:
                _update_state("daily_outreach", day=today, attempted=done_today, complete=True)
                return {"skipped": "daily quota already worked"}
            result = _run("daily_outreach", daily_outreach, limit=remaining,
                          deadline=deadline, max_misses=misses_left)
            attempted = done_today + int(result.get("attempted", 0) or 0)
            # Done for today unless we stopped early only because time ran out.
            complete = not result.get("partial") or attempted >= settings.outreach_per_day
            if "error" in result:
                complete = True  # don't hammer a failing job every minute
            _update_state("daily_outreach", day=today, attempted=attempted, complete=complete,
                          missed=missed_today + int(result.get("no_contact", 0) or 0))
            return result

        out["daily_outreach"] = _with_lease("daily_outreach", do_outreach)

    return out
