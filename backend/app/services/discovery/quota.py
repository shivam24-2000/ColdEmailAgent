"""Track API quota exhaustion so the discovery chain can degrade gracefully.

Hunter's free tier is small (~25 lookups/month). Rather than burn a call on every
company only to get a 429, we remember that the quota is dry and skip straight to
the free fallback tiers until the quota resets at the start of next month.

State lives in the app_state table so it survives restarts and serverless cold starts.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from .. import state_store

STATE_KEY = "quota_state"


def _load() -> dict:
    try:
        return state_store.load(STATE_KEY, {}) or {}
    except Exception:  # noqa: BLE001
        return {}


def _save(state: dict) -> None:
    try:
        state_store.save(STATE_KEY, state)
    except Exception:  # noqa: BLE001
        pass  # non-fatal: worst case we retry the provider and get a 429


def _next_month_start(today: date) -> date:
    return date(today.year + (today.month == 12), (today.month % 12) + 1, 1)


def mark_exhausted(provider: str, until: str | None = None) -> None:
    """Record that `provider` is out of quota until `until` (YYYY-MM-DD).

    `until` should be the provider's real reset date when known — guessing the
    1st of next month was wrong (Hunter resets on the signup anniversary), which
    kept the routine deferring for ~10 days after quota had actually refilled.
    Falls back to a conservative +31 days when the real date is unknown, rather
    than the calendar-month start.
    """
    if until:
        exhausted_until = until
    else:
        exhausted_until = (date.today() + timedelta(days=31)).isoformat()
    state = _load()
    state[provider] = {
        "exhausted_until": exhausted_until,
        "noticed_at": datetime.now(timezone.utc).isoformat(),
    }
    _save(state)


def is_exhausted(provider: str) -> bool:
    entry = _load().get(provider)
    if not entry:
        return False
    try:
        until = date.fromisoformat(entry["exhausted_until"])
    except (KeyError, ValueError):
        return False
    if date.today() >= until:  # quota reset — clear the flag
        state = _load()
        state.pop(provider, None)
        _save(state)
        return False
    return True


def status() -> dict:
    """Human-readable quota state, surfaced on the dashboard."""
    out = {}
    for provider, entry in _load().items():
        out[provider] = {
            "exhausted": is_exhausted(provider),
            "resets_on": entry.get("exhausted_until"),
        }
    return out


def reset(provider: str | None = None) -> None:
    """Manually clear exhaustion (e.g. after upgrading a plan)."""
    if provider is None:
        _save({})
        return
    state = _load()
    state.pop(provider, None)
    _save(state)
