"""Prospeo client: find a named recruiter at a company and their verified email.

Docs: https://prospeo.io/api-docs (search-person, enrich-person)

Two calls per company:
  1. search-person, filtered to the company's domain and hiring-related titles
     (1 credit when anyone is found, free on NO_RESULTS)
  2. enrich-person on the best candidates, verified emails only
     (1 credit per email found, free on NO_MATCH)

The free plan has a small monthly credit pool and a 50-requests/day cap, so
exhaustion is recorded in ``quota`` and the chain falls through to the free
strategies instead of burning calls on errors.
"""

from __future__ import annotations

import re
from datetime import date, timedelta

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


def available() -> bool:
    """False when no key is configured or the quota is known to be spent."""
    return (
        settings.prospeo_enabled
        and bool(settings.prospeo_api_key)
        and not quota.is_exhausted(PROVIDER)
    )


def _post(path: str, body: dict) -> dict | None:
    """POST to Prospeo. Returns the JSON body, or None after a quota/limit error."""
    try:
        r = httpx.post(
            f"{BASE}{path}",
            json=body,
            headers={"X-KEY": settings.prospeo_api_key},
            timeout=30,
        )
        data = r.json()
    except (httpx.HTTPError, ValueError):
        return {"error": True, "error_code": "REQUEST_FAILED"}
    code = data.get("error_code") if isinstance(data, dict) else None
    if r.status_code == 429 or code == "Rate limit exceeded":
        # Daily cap hit: try again tomorrow rather than for the rest of today.
        quota.mark_exhausted(PROVIDER, until=(date.today() + timedelta(days=1)).isoformat())
        return None
    if code == "INSUFFICIENT_CREDITS":
        quota.mark_exhausted(PROVIDER, until=_renewal_date())
        return None
    return data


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
    people = [p for p in people if p.get("person_id") and p.get("first_name")]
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
            return None  # out of credits or rate-limited: stop for today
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
