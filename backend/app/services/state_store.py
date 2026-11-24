"""Tiny JSON key/value store in Postgres, plus cross-invocation leases.

Replaces the JSON files the app used to keep beside the DB (job_runs.json,
quota_state.json, llm_spend.json, bulk_send_schedule.json). On Vercel those
files would vanish between invocations, and concurrent instances would each
see their own copy.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from sqlalchemy import text

from ..db import SessionLocal, ensure_schema
from ..models import AppState


def load(key: str, default=None):
    ensure_schema()
    db = SessionLocal()
    try:
        row = db.get(AppState, key)
        if row is None:
            return default
        try:
            return json.loads(row.value)
        except ValueError:
            return default
    finally:
        db.close()


def save(key: str, value) -> None:
    ensure_schema()
    db = SessionLocal()
    try:
        payload = json.dumps(value, default=str)
        row = db.get(AppState, key)
        if row is None:
            db.add(AppState(key=key, value=payload))
        else:
            row.value = payload
        db.commit()
    finally:
        db.close()


def acquire_lease(name: str, ttl_seconds: int) -> bool:
    """Atomically take a named lease unless someone else holds an unexpired one.

    Overlapping cron calls (or a cron call racing the dashboard's poll) use this
    so a job never runs twice at once — which, for sending, would mean a
    duplicate email.
    """
    ensure_schema()
    now = datetime.now(timezone.utc)
    db = SessionLocal()
    try:
        got = db.execute(
            text(
                """
                INSERT INTO job_leases (name, expires_at) VALUES (:n, :exp)
                ON CONFLICT (name) DO UPDATE SET expires_at = EXCLUDED.expires_at
                WHERE job_leases.expires_at < :now
                RETURNING name
                """
            ),
            {"n": name, "exp": now + timedelta(seconds=ttl_seconds), "now": now},
        ).first()
        db.commit()
        return got is not None
    finally:
        db.close()


def release_lease(name: str) -> None:
    db = SessionLocal()
    try:
        db.execute(text("DELETE FROM job_leases WHERE name = :n"), {"n": name})
        db.commit()
    finally:
        db.close()
