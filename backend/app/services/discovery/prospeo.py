"""Prospeo client: find a named recruiter at a company and their verified email.

Docs: https://prospeo.io/api-docs (search-person, enrich-person)

Two calls per company:
  1. search-person, filtered to the company's domain and hiring-related titles
     (1 credit when anyone is found, free on NO_RESULTS)
  2. enrich-person on the best candidates, verified emails only
     (1 credit per email found, free on NO_MATCH)

The free plan allows 1 request/second, 20/minute and 50/day. Requests are spaced
out and short limits are waited out; only a spent daily allowance or an empty
credit balance is recorded in ``quota``, after which the chain falls through to
the free strategies until it resets.
"""

from __future__ import annotations

import re
import time
from datetime import datetime, timedelta, timezone

import httpx

from ...config import settings
from . import quota

BASE = "https://api.prospeo.io"
PROVIDER = "prospeo"

# Titles worth emailing about a backend role, matched as substrings.
SEARCH_TITLES = [
    "Technical Recruiter",
    "Recruiter",
    "Talent Acquisition",
    "Talent Partner",
    "HR Business Partner",
    "Engineering Manager",
]
EXCLUDE_TITLES = ["Intern", "Sales", "Marketing"]

# Lower is better: tech recruiters know backend hiring best, then any
# recruiter/TA, then HR partners, then an engineering manager.
_TIERS = (
    r"tech(nical)? recruit",
    r"recruit|talent",
    r"hr|human|people",
    r"engineering manager",
)

# Enrich at most this many candidates per company: each try is one request
# against the 50/day cap, and a day's batch is ~15 companies.
MAX_ENRICH = 2

MIN_INTERVAL_S = 1.2   # free plan: 1 request/second
MAX_TRIES = 3          # per request, when a per-second/minute limit is hit
MAX_LIMIT_WAIT_S = 30  # longest single wait, to stay inside a serverless run

_last_request = 0.0


def available() -> bool:
    """False when no key is configured or the quota is known to be spent."""
    return (
        settings.prospeo_enabled
        and bool(settings.prospeo_api_key)
        and not quota.is_exhausted(PROVIDER)
    )


def _send(path: str, body: dict) -> httpx.Response:
    """One POST, spaced at least MIN_INTERVAL_S after the previous one."""
    global _last_request
    wait = _last_request + MIN_INTERVAL_S - time.monotonic()
    if wait > 0:
        time.sleep(wait)
    try:
        return httpx.post(
            f"{BASE}{path}",
            json=body,
            headers={"X-KEY": settings.prospeo_api_key},
            timeout=30,
        )
    finally:
        _last_request = time.monotonic()


def _limit_wait(r: httpx.Response) -> float:
    """Seconds until the per-second/minute limit that caused a 429 resets."""
    waits = [1.0]
    for window in ("second", "minute"):
        if r.headers.get(f"x-{window}-request-left") == "0":
            try:
                waits.append(float(r.headers.get(f"x-{window}-reset-seconds", 1)))
            except ValueError:
                pass
    return min(max(waits), MAX_LIMIT_WAIT_S)


def _post(path: str, body: dict) -> dict | None:
    """POST to Prospeo. Returns the JSON body, or None when calls must stop."""
    for attempt in range(MAX_TRIES):
        try:
            r = _send(path, body)
            data = r.json()
        except (httpx.HTTPError, ValueError):
            return {"error": True, "error_code": "REQUEST_FAILED"}
        code = data.get("error_code") if isinstance(data, dict) else None
        if r.status_code == 429:
            # A 429 also means "too fast", so only the daily counter at zero
            # pauses Prospeo for the day.
            if r.headers.get("x-daily-request-left") == "0":
                tomorrow = datetime.now(timezone.utc).date() + timedelta(days=1)
                quota.mark_exhausted(PROVIDER, until=tomorrow.isoformat())
                return None
            if attempt < MAX_TRIES - 1:
                time.sleep(_limit_wait(r))
            continue
        if code == "INSUFFICIENT_CREDITS":
            quota.mark_exhausted(PROVIDER, until=_renewal_date())
            return None
        return data
    return None


def _renewal_date() -> str | None:
    """Prospeo's next credit renewal (YYYY-MM-DD), or None if unavailable."""
    try:
        r = httpx.post(
            f"{BASE}/account-information",
            json={},
            headers={"X-KEY": settings.prospeo_api_key},
            timeout=15,
        )
        when = r.json().get("response", {}).get("next_quota_renewal_date") or ""
        return when[:10] or None
    except (httpx.HTTPError, ValueError):
        return None


def _tier(title: str | None) -> int:
    t = title or ""
    return next((i for i, p in enumerate(_TIERS) if re.search(p, t, re.I)), len(_TIERS))


def _same_company(email: str, domain: str) -> bool:
    """True if the email is at the company's domain (any TLD: infoedge.in/.com)."""
    email_root = email.rsplit("@", 1)[-1].lower().split(".")[0]
    return email_root == domain.lower().split(".")[0]


def find_contact(domain: str) -> dict | None:
    """Best hiring contact at ``domain`` with a verified email, or None."""
    domain = (domain or "").strip().lower().removeprefix("www.")
    if not domain or not available():
        return None

    found = _post(
        "/search-person",
        {
            "page": 1,
            "filters": {
                "company": {"websites": {"include": [domain]}},
                "person_job_title": {
                    "include": SEARCH_TITLES,
                    "exclude": EXCLUDE_TITLES,
                    "match_mode": "CONTAINS",
                },
            },
        },
    )
    if not found or found.get("error"):
        return None

    people = [r.get("person") or {} for r in found.get("results") or []]
    # Search already says whether a verified email exists, so a request is never
    # spent on someone without one.
    people = [
        p
        for p in people
        if p.get("person_id")
        and p.get("first_name")
        and (p.get("email") or {}).get("status") == "VERIFIED"
    ]
    # India-based people first (the target roles are mostly Indian offices),
    # then by how close the title is to backend hiring.
    people.sort(
        key=lambda p: (
            ((p.get("location") or {}).get("country") or "") != "India",
            _tier(p.get("current_job_title")),
        )
    )

    for person in people[:MAX_ENRICH]:
        res = _post(
            "/enrich-person",
            {"only_verified_email": True, "data": {"person_id": person["person_id"]}},
        )
        if res is None:
            return None  # out of credits or rate-limited
        if res.get("error"):
            continue  # NO_MATCH: no verified email for this person (not charged)
        email_info = (res.get("person") or {}).get("email") or {}
        email = (email_info.get("email") or "").strip().lower()
        if (
            email
            and "*" not in email
            and email_info.get("status") == "VERIFIED"
            and _same_company(email, domain)
        ):
            name = person.get("full_name") or " ".join(
                p for p in [person.get("first_name"), person.get("last_name")] if p
            )
            return {
                "email": email,
                "name": name.strip() or None,
                "title": person.get("current_job_title"),
                "country": (person.get("location") or {}).get("country"),
            }
    return None
