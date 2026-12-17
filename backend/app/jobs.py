"""Background jobs: reply polling (Phase 4). Ghosting/nudges added in Phase 5."""

from __future__ import annotations

import re
import time
from datetime import datetime, timezone

from sqlalchemy import func, select

from .config import settings
from .db import SessionLocal
from .models import Application, BackupContact, Company, Contact, EmailDraft, ReplyEvent
from .services import classify, drafting, gmail, job_boards, job_match, llm, nudge, queueing, state_store
from .services.discovery import chain as discovery_chain
from .services.discovery import prospeo
from .services.discovery import quota as discovery_quota

# Stages we stop polling (definitive outcomes).
TERMINAL_STAGES = {"rejection", "ghosted_dead", "duplicate_suppressed", "bounced"}
# Headers that mark machine-generated mail (see classify.rule_label).
_AUTO_HEADERS = ("Auto-Submitted", "X-Autoreply", "X-Autorespond", "Precedence")
# Rank used so a later, lesser reply can't downgrade a better stage.
STAGE_RANK = {"sent": 1, "recruiter_reply": 2, "interview_request": 3}


_INTERN_WORDS = re.compile(r"\(?intern-to-fte\)?|\b(6[- ]month|internship|intern)\b", re.I)


def _fulltime_role(target_role: str | None) -> str:
    """The queued role reworded for a full-time ask.

    Older queue entries carry internship titles ("ML Ranking Intern"); dropping
    the internship words keeps the drafted role from contradicting itself.
    """
    role = _INTERN_WORDS.sub("", target_role or "")
    role = re.sub(r"\(\s*\)", "", role)  # an emptied "(intern)" etc.
    role = re.sub(r"\s{2,}", " ", role).strip(" -/,")
    if not role:
        return "Software Engineer or Backend Developer"
    if not re.search(r"engineer|scientist|developer|analyst|researcher", role, re.I):
        role = role.replace(" (", " Engineer (", 1) if " (" in role else f"{role} Engineer"
    return role


def _ms_to_dt(ms: str | int | None) -> datetime | None:
    if not ms:
        return None
    return datetime.fromtimestamp(int(ms) / 1000, tz=timezone.utc)


def _apply_classification(app: Application, label: str, when: datetime | None) -> None:
    if when:
        app.last_contact_at = when
    if label == "bounce":
        app.stage = "bounced"  # dead address: stop polling and never nudge it
        return
    if label in ("other", "auto_reply"):
        return  # an autoresponder isn't a human reply; the follow-up still applies
    if label == "rejection":
        app.stage = "rejection"  # definitive
        return
    # recruiter_reply / interview_request — never downgrade
    if STAGE_RANK.get(label, 0) > STAGE_RANK.get(app.stage, 0):
        app.stage = label


def _queue_next_inbox(db, app: Application) -> bool:
    """After a guessed inbox (careers@) bounces, line up the next one (hr@).

    Adds the next conventional inbox as the company's newest contact and puts
    the company back at the front of the outreach queue, so the next daily run
    drafts a fresh email to it — still pending approval, never auto-sent.
    """
    contact = app.contact
    if not settings.guess_inboxes or settings.guessed_retries_per_day <= 0:
        return False
    if contact is None or contact.source != "guessed_inbox" or "@" not in contact.email:
        return False
    local, domain = contact.email.split("@", 1)
    order = discovery_chain.GUESSED_INBOXES
    if local not in order or order.index(local) + 1 >= len(order):
        return False
    nxt = discovery_chain.guessed_inbox(domain, order[order.index(local) + 1])
    if nxt is None:
        return False
    db.add(Contact(company_id=app.company_id, name=None, email=nxt.email, title=None,
                   source=nxt.source, verified=False))
    company = app.company
    company.queue_status = "queued"
    company.priority = 0
    company.notes = ((company.notes or "") + f" | {contact.email} bounced, trying {nxt.email}").strip()
    return True


def _is_inbox_retry(contact: Contact | None) -> bool:
    """True for a follow-up guessed inbox (hr@), i.e. one queued after careers@ bounced."""
    if contact is None or contact.source != "guessed_inbox" or "@" not in contact.email:
        return False
    return contact.email.split("@", 1)[0] != discovery_chain.GUESSED_INBOXES[0]


def _is_unproven_guess(db, contact: Contact | None) -> bool:
    """True for a guessed inbox we have no evidence for: never used, or bounced."""
    if contact is None or contact.source != "guessed_inbox":
        return False
    return db.scalar(
        select(Application.id).where(
            Application.contact_id == contact.id,
            Application.sent_at.is_not(None),
            Application.stage != "bounced",
        )
    ) is None


_RETRY_STATE_KEY = "inbox_retries"


def _retries_today() -> int:
    s = state_store.load(_RETRY_STATE_KEY, {}) or {}
    return int(s.get("count", 0)) if s.get("day") == _today() else 0


def _record_retry() -> None:
    state_store.save(_RETRY_STATE_KEY, {"day": _today(), "count": _retries_today() + 1})


def _today() -> str:
    return datetime.now(timezone.utc).date().isoformat()


REQUEUE_PRIORITY = 1000  # after everything else in the queue
_REQUEUED_NOTE = "re-queued after rejection"


def _requeue_after_rejection(db, app: Application) -> bool:
    """Give a company that said "not right now" one more try, at the very end.

    The rejected application stays as it is (it shows under Archived); the
    company goes back in the queue behind everything else, so the retry lands
    weeks later. Only once per company: a second rejection is final.
    """
    company = app.company
    if company is None or _REQUEUED_NOTE in (company.notes or ""):
        return False
    company.queue_status = "queued"
    company.priority = REQUEUE_PRIORITY
    company.notes = ((company.notes or "") + f" | {_REQUEUED_NOTE}").strip(" |")
    return True


def _record_stray_bounces(db) -> int:
    """Mark applications whose bounce notice arrived outside the email's thread.

    Gmail often files a failure notice as a separate conversation (or as spam),
    where the per-thread check never sees it.
    """
    seen = set(db.scalars(select(ReplyEvent.gmail_message_id)))
    found = 0
    for mid in gmail.list_bounce_ids():
        if mid in seen:
            continue
        msg = gmail.get_message(mid)
        body = gmail.message_text(msg)
        if classify.rule_label(gmail.message_from(msg), body, {}) != "bounce":
            continue  # only delayed so far
        when = _ms_to_dt(msg.get("internalDate"))
        app = None
        thread_id = gmail.replied_to_thread(msg)
        if thread_id:
            app = db.scalar(select(Application).where(Application.gmail_thread_id == thread_id))
        if app is None:  # no usable reference: go by the address it names
            text = f"{gmail.message_header(msg, 'X-Failed-Recipients')} {body}".lower()
            named = set(re.findall(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", text))
            app = db.scalar(
                select(Application).join(Contact, Application.contact_id == Contact.id)
                .where(func.lower(Contact.email).in_(named),
                       Application.sent_at <= when.replace(tzinfo=None))
                .order_by(Application.sent_at.desc()).limit(1)
            ) if named and when else None
        if app is None:
            continue  # some other email of the user's
        db.add(ReplyEvent(application_id=app.id, gmail_message_id=mid,
                          classification="bounce", snippet=body[:300]))
        if app.stage not in TERMINAL_STAGES:
            _apply_classification(app, "bounce", when)
            _queue_next_inbox(db, app)
            found += 1
        db.commit()
    return found


def poll_replies() -> dict:
    """Check every tracked thread for new inbound messages and classify them.

    Returns a small summary dict (useful for the manual-trigger endpoint / logs).
    """
    db = SessionLocal()
    summary = {
        "threads_checked": 0, "new_replies": 0, "classify_errors": 0, "classifications": {}
    }
    try:
        me = (gmail.get_profile().get("emailAddress") or "").lower()
        apps = db.scalars(
            select(Application).where(
                Application.gmail_thread_id.is_not(None),
                Application.stage.not_in(TERMINAL_STAGES),
            )
        ).all()

        for app in apps:
            summary["threads_checked"] += 1

            # Messages we already know about: our own outbound + already-classified.
            our_ids = set(
                db.scalars(
                    select(EmailDraft.gmail_message_id).where(
                        EmailDraft.application_id == app.id,
                        EmailDraft.gmail_message_id.is_not(None),
                    )
                ).all()
            )
            seen_ids = set(
                db.scalars(
                    select(ReplyEvent.gmail_message_id).where(
                        ReplyEvent.application_id == app.id
                    )
                ).all()
            )

            if not app.gmail_thread_id:
                continue

            try:
                messages = gmail.list_thread_messages(app.gmail_thread_id)
            except Exception:  # noqa: BLE001 - a bad thread shouldn't kill the poll
                continue

            for msg in messages:  # Gmail returns oldest-first
                mid = msg.get("id")
                if mid in our_ids or mid in seen_ids:
                    continue
                sender = gmail.message_from(msg)
                if me and me in sender.lower():
                    continue  # our own message not tracked as a draft (edge case)

                body = gmail.message_text(msg)
                headers = {h.lower(): gmail.message_header(msg, h) for h in _AUTO_HEADERS}
                label = classify.rule_label(sender, body, headers)
                if label is None:
                    try:
                        label = classify.classify_reply(sender, body)["label"]
                    except llm.BudgetExceeded:
                        # Rules already filtered bounces and autoresponders, so this
                        # is most likely a person. Keep it visible rather than
                        # waiting for budget that won't return until the window rolls.
                        label = "recruiter_reply"
                        summary["budget_fallbacks"] = summary.get("budget_fallbacks", 0) + 1
                    except Exception as e:  # noqa: BLE001
                        # Leave it unrecorded so the next poll retries it; one LLM
                        # failure (e.g. no credit) mustn't stop every other thread.
                        summary["classify_errors"] += 1
                        summary.setdefault("first_error", str(e)[:200])
                        continue

                db.add(
                    ReplyEvent(
                        application_id=app.id,
                        gmail_message_id=mid,
                        classification=label,
                        snippet=(body[:300] or msg.get("snippet", "")),
                    )
                )
                _apply_classification(app, label, _ms_to_dt(msg.get("internalDate")))
                if label == "bounce" and _queue_next_inbox(db, app):
                    summary["requeued_next_inbox"] = summary.get("requeued_next_inbox", 0) + 1
                if label == "rejection" and _requeue_after_rejection(db, app):
                    summary["requeued_after_rejection"] = (
                        summary.get("requeued_after_rejection", 0) + 1
                    )

                summary["new_replies"] += 1
                summary["classifications"][label] = (
                    summary["classifications"].get(label, 0) + 1
                )

            db.commit()

        try:
            bounced = _record_stray_bounces(db)
            if bounced:
                summary["new_replies"] += bounced
                summary["classifications"]["bounce"] = (
                    summary["classifications"].get("bounce", 0) + bounced
                )
        except Exception as e:  # noqa: BLE001 - retried on the next poll
            db.rollback()
            summary["bounce_error"] = str(e)[:200]
        return summary
    finally:
        db.close()


WAITING = "waiting"  # queue_status: nobody found while the people search was spent
MISSES_PER_DRAFT = 2  # companies without a contact a day may look at, per draft


def _release_waiting(db) -> None:
    """Put parked companies back in the queue now that the search works again."""
    for company in db.scalars(select(Company).where(Company.queue_status == WAITING)):
        company.queue_status = "queued"
    db.commit()


def refresh_openings(deadline: float | None = None) -> dict:
    """Update the list of fitting open roles from companies' job boards."""
    db = SessionLocal()
    try:
        return job_boards.refresh(
            db, lambda: deadline is not None and time.monotonic() >= deadline
        )
    finally:
        db.close()


def match_openings(deadline: float | None = None) -> dict:
    """Read each open role's full description and score it against the resume."""
    db = SessionLocal()
    try:
        return job_match.match_all(
            db, lambda: deadline is not None and time.monotonic() >= deadline
        )
    finally:
        db.close()


# No second email while the company has an answer, or an email still to approve.
_BLOCKS_SECOND = ("draft", "pending_approval", "recruiter_reply", "interview_request", "rejection")


def second_contacts(deadline: float | None = None) -> dict:
    """Draft to a second person where the first stayed silent or bounced.

    One second person per company, at most ``second_contacts_per_day`` a day.
    Only stages drafts for approval, like everything else here.
    """
    summary: dict = {"drafted": 0, "errors": 0}
    if settings.second_contact_business_days <= 0:
        return summary
    db = SessionLocal()
    try:
        used = select(BackupContact.company_id).where(BackupContact.used_at.is_not(None))
        blocked = select(Application.company_id).where(Application.stage.in_(_BLOCKS_SECOND))
        spares = db.scalars(
            select(BackupContact)
            .where(BackupContact.used_at.is_(None),
                   BackupContact.company_id.not_in(used),
                   BackupContact.company_id.not_in(blocked))
            .order_by(BackupContact.id)
        ).all()
        done: set[int] = set()
        for spare in spares:
            if summary["drafted"] >= settings.second_contacts_per_day or (
                deadline is not None and time.monotonic() >= deadline
            ):
                break
            if spare.company_id in done:
                continue
            apps = db.scalars(
                select(Application).where(Application.company_id == spare.company_id)
            ).all()
            live = [a for a in apps if a.stage == "sent"]
            if not apps or any(
                nudge.business_days_silent(a) < settings.second_contact_business_days
                for a in live
            ):
                continue
            done.add(spare.company_id)
            company = db.get(Company, spare.company_id)
            try:
                contact = Contact(company_id=spare.company_id, name=spare.name,
                                  email=spare.email, title=spare.title,
                                  source=spare.source, verified=spare.verified)
                db.add(contact)
                spare.used_at = datetime.now(timezone.utc).replace(tzinfo=None)
                db.flush()
                app = drafting.ensure_application(
                    db, company.id, f"Full-time {_fulltime_role(company.target_role)}",
                    contact_id=contact.id, resume_variant=company.resume_variant,
                )
                drafting.generate_draft_for_application(db, app)
                summary["drafted"] += 1
            except Exception:  # noqa: BLE001 - one failure shouldn't stop the rest
                db.rollback()
                summary["errors"] += 1
        return summary
    finally:
        db.close()


def daily_outreach(
    limit: int | None = None,
    min_priority: int | None = None,
    max_priority: int | None = None,
    deadline: float | None = None,
    max_misses: int | None = None,
) -> dict:
    """Work through the company queue: discover a contact, then stage a draft.

    Runs on weekdays only (weekend cold email gets buried). This job NEVER sends
    — every draft lands in 'pending' and still needs explicit approval.

    ``deadline`` is a ``time.monotonic()`` value: no new company is started after
    it, so a serverless invocation finishes inside its time limit. The summary
    then carries ``partial=True`` and the next cron tick picks up the rest.

    ``limit`` counts companies with someone to email. A company where nobody can
    be found doesn't use up the day, but ``max_misses`` bounds how many of those
    one run looks at.
    """
    db = SessionLocal()
    limit = limit or settings.outreach_per_day
    if max_misses is None:
        max_misses = MISSES_PER_DRAFT * settings.outreach_per_day
    summary: dict = {
        "attempted": 0, "drafted": 0, "no_contact": 0, "errors": [], "companies": []
    }
    try:
        # Fetch extra: hr@ retries over today's cap are skipped (they stay
        # queued for a later day) and shouldn't shrink the day's batch.
        retries_left = max(0, settings.guessed_retries_per_day - _retries_today())
        if prospeo.available():
            _release_waiting(db)
        for company in queueing.next_batch(db, limit + 200, min_priority, max_priority):
            if summary["attempted"] >= limit or summary["no_contact"] >= max_misses:
                break
            if deadline is not None and time.monotonic() >= deadline:
                summary["partial"] = True
                break

            contact = db.scalar(
                select(Contact)
                .where(Contact.company_id == company.id)
                .order_by(Contact.id.desc())
            )
            if not settings.guess_inboxes and _is_unproven_guess(db, contact):
                contact = None  # look for a real person instead
            is_retry = _is_inbox_retry(contact)
            if is_retry and retries_left <= 0:
                summary["retries_deferred"] = summary.get("retries_deferred", 0) + 1
                continue
            summary["attempted"] += 1

            # 1. Discover a contact if we don't already have one.
            if contact is None:
                searched = prospeo.available()
                try:
                    found = discovery_chain.discover_contact(company.domain or "")
                except Exception as e:  # noqa: BLE001 - keep the batch going
                    summary["errors"].append(f"{company.name}: discovery {e}"[:160])
                    continue
                if found is None:
                    # Distinguish "genuinely unfindable" from "our metered
                    # provider is out of quota". Marking the latter as skipped
                    # would silently burn good companies that would resolve fine
                    # once the quota resets, so leave them queued and stop the
                    # batch rather than churning the whole list for nothing.
                    if settings.hunter_enabled and discovery_quota.is_exhausted("hunter"):
                        summary["deferred"] = summary.get("deferred", 0) + 1
                        summary["companies"].append(
                            {"company": company.name, "result": "deferred_quota"}
                        )
                        db.commit()
                        break
                    if searched and prospeo.available():
                        company.queue_status = "skipped"
                        company.notes = ((company.notes or "") + " | no contact found").strip()
                    else:
                        # The people search was out of credits or requests, so
                        # this one hasn't had a fair try: park it until it's back.
                        company.queue_status = WAITING
                    db.commit()
                    summary["attempted"] -= 1
                    summary["no_contact"] += 1
                    summary["companies"].append(
                        {"company": company.name, "result": "no_contact"}
                    )
                    continue
                contact = Contact(
                    company_id=company.id,
                    name=found.name,
                    email=found.email,
                    title=found.title,
                    source=found.source,
                    verified=found.verified,
                )
                db.add(contact)
                db.commit()
                db.refresh(contact)

            # 2. Stage a personalized draft with the role-matched resume.
            try:
                app = drafting.ensure_application(
                    db,
                    company.id,
                    f"Full-time {_fulltime_role(company.target_role)}",
                    contact_id=contact.id,
                    resume_variant=company.resume_variant,
                )
                draft = drafting.generate_draft_for_application(db, app)
            except Exception as e:  # noqa: BLE001
                db.rollback()
                summary["errors"].append(f"{company.name}: draft {e}"[:160])
                if isinstance(e, llm.BudgetExceeded) or "insufficient_quota" in str(e):
                    # Out of budget or OpenAI credit: every remaining draft would
                    # fail too. Stop; these companies stay queued for next run.
                    summary["stopped"] = (
                        "llm_budget_exceeded" if isinstance(e, llm.BudgetExceeded)
                        else "openai_out_of_credit"
                    )
                    break
                continue

            company.queue_status = "done"
            db.commit()
            if is_retry:
                retries_left -= 1
                _record_retry()
            summary["drafted"] += 1
            summary["companies"].append(
                {
                    "company": company.name,
                    "result": "drafted",
                    "draft_id": draft.id,
                    "to": contact.email,
                    "resume_variant": app.resume_variant,
                }
            )
        # job_log keeps only scalar fields, so surface the errors as scalars too.
        summary["error_count"] = len(summary["errors"])
        if summary["errors"]:
            summary["first_error"] = summary["errors"][0]
        return summary
    finally:
        db.close()


def check_ghosting() -> dict:
    """Daily sweep: stage nudge drafts for silent applications, mark dead ones.

    Only ever *stages* drafts for approval — this job never sends anything.
    """
    db = SessionLocal()
    summary: dict = {"checked": 0, "actions": {}}
    try:
        apps = db.scalars(
            select(Application).where(
                Application.stage == "sent",
                Application.sent_at.is_not(None),
            )
        ).all()
        for app in apps:
            summary["checked"] += 1
            try:
                action = nudge.process_application(db, app)
            except Exception as e:  # noqa: BLE001 - one bad app shouldn't kill the sweep
                db.rollback()
                summary["actions"][f"error:{app.id}"] = str(e)[:120]
                continue
            if action:
                summary["actions"][action] = summary["actions"].get(action, 0) + 1
            db.commit()
        return summary
    finally:
        db.close()
