"""Record when each scheduled job last ran, and what it did.

An unattended pipeline needs a way to answer "did it actually run today?".
We persist the last outcome per job in the app_state table and surface it on
the dashboard.
"""

from __future__ import annotations

from datetime import datetime, timezone

from . import state_store

STATE_KEY = "job_runs"
MAX_HISTORY = 20


def _load() -> dict:
    try:
        return state_store.load(STATE_KEY, {}) or {}
    except Exception:  # noqa: BLE001
        return {}


def _save(state: dict) -> None:
    try:
        state_store.save(STATE_KEY, state)
    except Exception:  # noqa: BLE001
        pass  # never let bookkeeping break a job


def record(job_id: str, result: dict | None = None, error: str | None = None) -> None:
    state = _load()
    entry = state.setdefault(job_id, {"history": []})
    run = {
        "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "ok": error is None,
    }
    if error:
        run["error"] = error[:300]
    elif result is not None:
        # Keep the summary small — counts, not full payloads.
        run["result"] = {
            k: v for k, v in result.items() if isinstance(v, (int, float, str, bool))
        }
    entry["last"] = run
    entry["history"] = ([run] + entry.get("history", []))[:MAX_HISTORY]
    _save(state)


def status() -> dict:
    return _load()
