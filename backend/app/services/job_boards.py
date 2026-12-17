"""Open roles from companies' public job boards.

A company's board is found from links on its own website, then read through the
board's public API. Only roles that fit the candidate are kept: backend/Java
software engineering, not too senior, in India or remote without a country.
"""

from __future__ import annotations

import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import settings
from ..models import Company, JobBoard, JobMatch, JobOpening
from .discovery import scraper

TIMEOUT = 20
# An opening not confirmed for this long is treated as closed. Workday boards
# can take a few days to come round again (see refresh).
STALE_DAYS = 7
# Workday answers bursts with 429s across all its customers' sites, so those
# boards are read one at a time with a pause.
WORKDAY_PAUSE_S = 4

_BOARD_PATTERNS = (
    ("greenhouse", re.compile(
        r"(?:boards|job-boards)(?:\.eu)?\.greenhouse\.io/(?:embed/job_board(?:/js)?\?for=)?([A-Za-z0-9_-]+)")),
    ("lever", re.compile(r"jobs\.lever\.co/([A-Za-z0-9_.-]+)")),
    ("ashby", re.compile(r"jobs\.ashbyhq\.com/([A-Za-z0-9_.%-]+)")),
    ("workable", re.compile(r"apply\.workable\.com/([A-Za-z0-9_-]+)")),
    ("smartrecruiters", re.compile(
        r"(?:careers|jobs)\.smartrecruiters\.com/([A-Za-z0-9_-]+)")),
)
_WORKDAY = re.compile(
    r"https?://([a-z0-9_-]+)\.(wd\d+)\.myworkdayjobs\.com/(?:[a-z]{2}-[A-Z]{2}/)?([A-Za-z0-9_-]+)")
_NOT_SLUGS = {"embed", "api", "v1", "js", "job_board", "jobs", "oneclick-ui", "j"}

_TITLE_OK = re.compile(
    r"back[\s-]?end|\bjava\b|\bsde\b|software (development )?engineer|software developer|"
    r"full[\s-]?stack|platform engineer|member of technical staff", re.I)
_TITLE_BAD = re.compile(
    r"\b(intern|internship|junior|entry[\s-]?level|principal|staff|lead|manager|director|head|vp|architect|"
    r"distinguished|fellow|grad|grads|graduate|campus|university|trainee|apprentice|"
    r"front[\s-]?end|mobile|android|ios|react|ui|ux|qa|quality|test|sdet|automation|"
    r"machine learning|ml|ai|data|analytics|sales|presales|support|solutions?|"
    r"devops|sre|reliab\w*|security|network|embedded|firmware|hardware|kernel|"
    r"salesforce|sap|servicenow|dynamics|php|ruby|rust|unity|game|\.net|c\+\+|iv|v)\b"
    r"|\bc\+\+|\.net\b", re.I)

_INDIA = re.compile(
    r"\bindia\b|bengaluru|bangalore|hyderabad|\bpune\b|gurugram|gurgaon|noida|"
    r"new delhi|\bdelhi\b|mumbai|chennai|kolkata|ahmedabad|\bjaipur\b|\bkochi\b|coimbatore", re.I)
# Only remote roles that say they're open worldwide or in Asia. A bare "Remote"
# usually means remote within the company's own country.
_REMOTE_OPEN = re.compile(r"\b(global(ly)?|worldwide|anywhere|apac|asia)\b", re.I)


def region(location: str | None) -> str | None:
    """'India', 'Remote', or None for a role the candidate can't easily take."""
    loc = (location or "").strip()
    if _INDIA.search(loc):
        return "India"
    return "Remote" if _REMOTE_OPEN.search(loc) else None


def place(location: str | None) -> str:
    """A location fit for an email: 'Bengaluru', not 'IND-Bangalore-A, RMZ Infinity'."""
    cities = [m for m in _INDIA.findall(location or "") if m.lower() != "india"]
    if cities:
        names = dict.fromkeys("Bengaluru" if c.lower() == "bangalore" else c.title() for c in cities)
        return "/".join(list(names)[:2])
    return region(location) or ""


def score(title: str) -> int:
    """How well a title fits 3+ years of Java backend work (0 = not at all)."""
    if not _TITLE_OK.search(title) or _TITLE_BAD.search(title):
        return 0
    t = title.lower()
    s = 4
    s += 4 if re.search(r"\bjava\b", t) else 0
    s += 3 if re.search(r"back[\s-]?end", t) else 0
    s += 1 if re.search(r"\b(ii|2)\b", t) else 0
    s -= 1 if re.search(r"full[\s-]?stack", t) else 0
    s -= 2 if re.search(r"\b(senior|sr|iii|3)\b", t) else 0
    s -= 3 if re.search(r"\b(python|node|nodejs|golang|go|scala|kotlin)\b", t) and "java" not in t else 0
    return max(s, 1)


def find_board_link(html: str) -> tuple[str, str] | None:
    """(kind, slug) of the first job board linked or embedded in a page."""
    for kind, rx in _BOARD_PATTERNS:
        for slug in rx.findall(html):
            if slug.lower() not in _NOT_SLUGS:
                return kind, slug
    m = _WORKDAY.search(html)
    if m and m.group(3).lower() != "wday":
        return "workday", "|".join(m.groups())
    return None


def detect_board(domain: str) -> tuple[str, str] | None:
    """Find the board a company links to from its own homepage/careers pages."""
    base = f"https://{domain}"
    urls = [base, f"{base}/careers", f"{base}/jobs", f"{base}/company/careers"]
    seen: set[str] = set()
    while urls and len(seen) < 6:
        url = urls.pop(0)
        if url.rstrip("/") in seen or not scraper._robots_ok(url):
            continue
        seen.add(url.rstrip("/"))
        html = scraper._fetch(url)
        if not html:
            continue
        hit = find_board_link(html)
        if hit:
            return hit
        if url == base:
            soup = scraper.BeautifulSoup(html, "html.parser")
            urls = scraper._hiring_links(soup, url, domain)[:3] + urls
    return None


def _get(url: str, **kw) -> dict | list:
    r = httpx.get(url, timeout=TIMEOUT, follow_redirects=True, **kw)
    r.raise_for_status()
    return r.json()


def fetch_jobs(kind: str, slug: str) -> list[dict]:
    """All postings on a board as {title, location, url}. Raises on failure."""
    if kind == "greenhouse":
        d = _get(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs")
        return [{"title": j["title"], "location": (j.get("location") or {}).get("name"),
                 "url": j["absolute_url"]} for j in d.get("jobs", [])]
    if kind == "lever":
        out = []
        for j in _get(f"https://api.lever.co/v0/postings/{slug}", params={"mode": "json"}):
            c = j.get("categories") or {}
            locs = c.get("allLocations") or [c.get("location") or ""]
            out.append({"title": j["text"], "location": "; ".join(locs), "url": j["hostedUrl"]})
        return out
    if kind == "ashby":
        d = _get(f"https://api.ashbyhq.com/posting-api/job-board/{slug}")
        return [{"title": j["title"],
                 "location": "; ".join([j.get("location") or ""] + [
                     x.get("location") or "" for x in j.get("secondaryLocations") or []]).strip("; "),
                 "url": j["jobUrl"]} for j in d.get("jobs", []) if j.get("isListed", True)]
    if kind == "workable":
        d = _get(f"https://apply.workable.com/api/v1/widget/accounts/{slug}")
        return [{"title": j["title"],
                 "location": ", ".join(x for x in (j.get("city"), j.get("country")) if x),
                 "url": j["url"]} for j in d.get("jobs", [])]
    if kind == "smartrecruiters":
        d = _get(f"https://api.smartrecruiters.com/v1/companies/{slug}/postings",
                 params={"limit": 100, "country": "in"})
        return [{"title": j["name"],
                 "location": ((j.get("location") or {}).get("city") or "") + ", India",
                 "url": f"https://jobs.smartrecruiters.com/{slug}/{j['id']}"}
                for j in d.get("content", [])]
    if kind == "workday":
        tenant, dc, site = slug.split("|")
        root = f"https://{tenant}.{dc}.myworkdayjobs.com"
        out: dict[str, dict] = {}
        for text in ("java india",):
            r = httpx.post(f"{root}/wday/cxs/{tenant}/{site}/jobs", timeout=TIMEOUT,
                           json={"appliedFacets": {}, "limit": 20, "offset": 0, "searchText": text})
            r.raise_for_status()
            for j in r.json().get("jobPostings", []):
                path = j.get("externalPath") or ""
                if path and j.get("title"):
                    # "2 Locations" hides the city, but the path names the first one.
                    place = path.split("/")[2].replace("-", " ") if path.count("/") > 2 else ""
                    loc = j.get("locationsText") or ""
                    out[path] = {"title": j["title"], "url": f"{root}/{site}{path}",
                                 "location": place if re.match(r"\d+ Locations", loc) else loc}
        return list(out.values())
    raise ValueError(f"unknown board kind {kind!r}")


def matching_jobs(kind: str, slug: str) -> list[dict]:
    """Postings that fit the candidate, best first."""
    out = []
    for j in fetch_jobs(kind, slug):
        title = " ".join((j["title"] or "").split()).strip(" -|,")
        s, reg = score(title), region(j["location"])
        if s and reg:
            out.append({**j, "title": title[:255], "location": " ".join((j["location"] or "").split())[:255],
                        "score": s, "region": reg})
    out.sort(key=lambda j: (j["region"] != "India", -j["score"]))
    return out


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def save_jobs(db: Session, company_id: int, jobs: list[dict]) -> None:
    """Make the stored openings for a company match what the board lists now."""
    now = _utcnow()
    stored = {o.url: o for o in db.scalars(
        select(JobOpening).where(JobOpening.company_id == company_id))}
    for j in jobs:
        row = stored.pop(j["url"], None)
        if row is None:
            db.add(JobOpening(company_id=company_id, first_seen=now, last_seen=now, **j))
        else:
            row.title, row.location, row.score, row.region = (
                j["title"], j["location"], j["score"], j["region"])
            row.last_seen = now
    for gone in stored.values():
        db.delete(gone)


def refresh(db: Session, out_of_time) -> dict:
    """Re-read every known board not read today, then look for a few new ones.

    ``out_of_time`` is a callable checked between small batches; ``partial`` in
    the summary means there's more to do and the next tick should continue.
    """
    today = _utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
    summary = {"boards": 0, "failed": 0, "searched": 0, "found": 0, "partial": False}

    known = [(b.company_id, b.kind, b.slug) for b in db.scalars(
        select(JobBoard).where(
            JobBoard.kind.is_not(None),
            (JobBoard.checked_at.is_(None)) | (JobBoard.checked_at < today),
        ).order_by(JobBoard.checked_at.nulls_first()))]
    workday = [b for b in known if b[1] == "workday"]
    known = [b for b in known if b[1] != "workday"]

    def read(item):
        try:
            return item, matching_jobs(item[1], item[2])
        except Exception:  # noqa: BLE001 - one broken board must not stop the rest
            return item, None

    # Companies never checked, best priority first (they're emailed soonest).
    unknown = db.execute(
        select(Company.id, Company.domain)
        .outerjoin(JobBoard, JobBoard.company_id == Company.id)
        .where(JobBoard.company_id.is_(None), Company.domain.is_not(None),
               Company.queue_status == "queued")
        .order_by(Company.priority, Company.id).limit(24)
    ).all()

    def look(item):
        cid, domain = item
        try:
            hit = detect_board(domain)
        except Exception:  # noqa: BLE001
            return cid, None, None
        try:
            return cid, hit, matching_jobs(*hit) if hit else None
        except Exception:  # noqa: BLE001 - board found but unreadable: retry tomorrow
            return cid, hit, None

    with ThreadPoolExecutor(8) as pool:
        for i in range(0, len(known), 16):
            if out_of_time():
                summary["partial"] = True
                return summary
            for (cid, _, _), jobs in pool.map(read, known[i : i + 16]):
                board = db.get(JobBoard, cid)
                board.checked_at = _utcnow()
                summary["boards"] += 1
                if jobs is None:
                    summary["failed"] += 1  # keep old rows; they expire on their own
                else:
                    save_jobs(db, cid, jobs)
            db.commit()
        for i in range(0, len(unknown), 8):
            if out_of_time():
                return summary  # not urgent: tomorrow's run continues
            for cid, hit, jobs in pool.map(look, unknown[i : i + 8]):
                db.add(JobBoard(company_id=cid, kind=hit[0] if hit else None,
                                slug=hit[1] if hit else None,
                                checked_at=None if hit and jobs is None else _utcnow()))
                summary["searched"] += 1
                if hit:
                    summary["found"] += 1
                if jobs is not None:
                    save_jobs(db, cid, jobs)
            db.commit()
    for cid, kind, slug in workday:
        if out_of_time():
            break  # the ones read longest ago go first tomorrow
        time.sleep(WORKDAY_PAUSE_S)
        try:
            save_jobs(db, cid, matching_jobs(kind, slug))
        except httpx.HTTPStatusError as e:
            summary["failed"] += 1
            if e.response.status_code == 429:
                break
        except Exception:  # noqa: BLE001
            summary["failed"] += 1
        db.get(JobBoard, cid).checked_at = _utcnow()
        summary["boards"] += 1
        db.commit()
    return summary


def current_openings():
    """SELECT condition: the opening was seen on the board recently."""
    return JobOpening.last_seen >= _utcnow() - timedelta(days=STALE_DAYS)


def good_match():
    """SELECT condition on JobMatch: its full description fits the resume well enough."""
    return JobMatch.score >= settings.min_match_score


def best_opening(db: Session, company_id: int) -> JobOpening | None:
    """The role to write about: the best match with the resume, India first on a tie.

    Roles whose description hasn't been read, or that scored too low, don't count.
    """
    rows = db.execute(
        select(JobOpening, JobMatch.score)
        .join(JobMatch, JobMatch.url == JobOpening.url)
        .where(JobOpening.company_id == company_id, current_openings(), good_match())
    ).all()
    best = min(rows, key=lambda r: (-r[1], r[0].region != "India", r[0].id), default=None)
    return best[0] if best else None
