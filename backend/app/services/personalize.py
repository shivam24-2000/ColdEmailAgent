"""Outreach drafting: fixed, factual email text plus one AI-written sentence.

The candidate's facts, the job being applied for, the links and the sign-off are
written by code, so they're always present and always true. The LLM supplies one
optional sentence on why his experience fits this company, and that sentence is
dropped unless it passes ``_clean_fit``. Earlier versions let the LLM fill a
whole template, which claimed "I've been following ..." in every email and lost
the LinkedIn/GitHub line in nearly all of them.
"""

from __future__ import annotations

import json
import re

from ..config import settings
from . import llm
from .discovery import scraper
from .resume import resume_text

FIT_SYSTEM = """You write ONE sentence for a job-application email from a backend engineer \
(Java, Spring Boot, microservices, fault tolerance, Oracle SQL tuning). The sentence connects his \
real experience to an engineering problem this particular company has.

The email already says where he works, his years of experience, his request volume and his SQL \
results, so don't repeat those.

Rules:
- One plain sentence, at most 25 words, starting with "That" or "The same". Simple words, no jargon chains.
- Name something concrete the company does, taken only from the company context given.
- If job requirements he meets are listed, build the sentence on the one closest to his real work.
- Say what carries over from his work. No praise and no statement of feelings: never say he follows, \
admires, loves, uses or is excited by the company.
- Don't claim experience that isn't in his resume, and don't claim to know the company's internals, \
stack, scale or challenges beyond the context.
- Be technically correct; an engineer will read this. Retries and circuit breakers keep a service \
responding when something it depends on fails. They do NOT prevent duplicates, secure data or make \
queries faster. SQL tuning makes reads faster, nothing else.
- Keep it modest: describe shared work, not results he would deliver. No superlatives or user counts.
- If the context is empty, off-topic or too thin for a concrete link, return an empty string.

Example: "That's close to running payment collections, where a slow bank API shouldn't take checkout down with it."

Return ONLY JSON: {"fit": "..."}"""

FIT_USER = """RESUME:
{resume}

COMPANY: {company}
JOB: {role}

REQUIREMENTS OF THIS JOB THAT HE MEETS (from the full posting; empty if there's no posting):
{meets}

COMPANY CONTEXT (from its own website):
{context}

Return only the JSON object."""

_FIT_BANNED = re.compile(
    r"follow(ing|ed)?\b|admir|excit|passion|impress|inspir|\blove|thrill|fascinat|"
    r"perfect|ideal|million|billion|your (recent )?(funding|launch)|https?:|\{|\}", re.I)


def _clean_fit(text: str | None) -> str:
    """The fit sentence if it's safe to send, else ''."""
    t = " ".join((text or "").split()).replace(" \u2014 ", ", ").replace("\u2014", ", ")
    if not t or len(t.split()) > 32 or _FIT_BANNED.search(t) or re.search(r"\d", t):
        return ""
    if re.search(r"(circuit breaker|retr(y|ies))[^.]*(twice|duplicat|double|secur|fraud)", t, re.I):
        return ""  # a common wrong claim about what those patterns do
    if not re.match(r"(That|The same)\b", t) or re.search(r"[.!?]\s+\S", t):
        return ""
    return t if t.endswith(".") else t.rstrip("!?") + "."


# Follow-ups are short and formulaic, so they're filled from templates rather than
# drafted by the LLM — that keeps them free. A few phrasings rotate (picked
# deterministically per company) so a batch of nudges doesn't read identically.
_NUDGE1_TEMPLATES = (
    "Hi,\n\n"
    "Just bumping my note below in case it got buried. I'd still love to explore "
    "Software Engineer / Backend opportunities with {company} — {availability}.\n\n"
    "If this isn't the right inbox, a pointer to the right person on engineering or talent would mean a lot. "
    "And if there isn't an open fit right now, a quick note is completely fine too.\n\n"
    "Cheers,\n{name}",

    "Hi,\n\n"
    "I know inboxes get busy, so just a quick follow-up on my note below. I'm still "
    "very interested in contributing to {company}'s engineering team — {availability}.\n\n"
    "Happy to be pointed to someone else if that's easier, and a short \"not right "
    "now\" is totally fine as well.\n\n"
    "Cheers,\n{name}",

    "Hi,\n\n"
    "Following up on my note below regarding engineering opportunities at {company}. "
    "{availability_sentence}\n\n"
    "If there's a better person on your team to speak with, I'd be grateful for an introduction — "
    "and no worries at all if the timing isn't right.\n\n"
    "Cheers,\n{name}",
)

_NUDGE2_TEMPLATE = (
    "Hi,\n\n"
    "One last note from me on my email below — I don't want to crowd your "
    "inbox. If any backend or engineering roles open up at {company} down the road, I'd be glad to stay in touch.\n\n"
    "Thanks again for your time.\n\n"
    "Cheers,\n{name}"
)


def generate_nudge(
    *,
    nudge_number: int,
    company_name: str,
    recipient_name: str | None,
    recipient_title: str | None,
    original_subject: str,
    original_body: str,
    business_days: int,
) -> dict:
    """Return {'subject': str, 'body': str} for a nudge reply on an existing thread.

    Template-filled (no LLM call). The extra arguments are kept so callers don't
    change; the recipient is deliberately not used, matching the outreach.
    """
    availability = (settings.candidate_availability or "").strip().rstrip(".")
    name = settings.candidate_name or "Shivam Singhal"
    if nudge_number >= 2:
        body = _NUDGE2_TEMPLATE.format(company=company_name, name=name)
    else:
        template = _NUDGE1_TEMPLATES[sum(map(ord, company_name)) % len(_NUDGE1_TEMPLATES)]
        body = template.format(
            company=company_name,
            name=name,
            availability=availability,  # usually starts with "I", so no lowercasing
            availability_sentence=(availability[:1].upper() + availability[1:] + ".")
            if availability else "",
        )
    subject = original_subject
    if not subject.lower().startswith("re:"):
        subject = f"Re: {subject}"
    return {"subject": subject, "body": body}


def _fit_sentence(company: str, domain: str | None, notes: str | None, role: str,
                  resume_variant: str | None, meets: list[str] | None = None) -> str:
    """One checked sentence tying the candidate's work to the company, or ''."""
    context = ""
    if domain:
        try:
            context = scraper.fetch_context_text(domain)
        except Exception:  # noqa: BLE001 - context is best-effort grounding
            context = ""
    if not context:
        return ""  # nothing true to say, so say nothing
    user = FIT_USER.format(resume=resume_text(resume_variant), company=company,
                           role=role, context=context,
                           meets="\n".join(f"- {m}" for m in meets or []))
    for _ in range(2):
        raw = llm.chat(
            model=settings.openai_draft_model,
            system=FIT_SYSTEM,
            user=user,
            max_tokens=4000,  # reasoning tokens count against this
            temperature=0.8,
            reasoning_effort=settings.openai_draft_reasoning_effort,
            json_mode=True,
        )
        try:
            fit = _extract_json(raw).get("fit")
        except (ValueError, AttributeError):
            continue
        if not (fit or "").strip():
            return ""
        fit = _clean_fit(fit)
        if fit:
            return fit
    return ""


_ENGINEER_TITLE = re.compile(r"engineer|technology|\bcto\b|software|developer", re.I)


def _ask(recipient_title: str | None, has_opening: bool) -> str:
    if recipient_title and _ENGINEER_TITLE.search(recipient_title):
        return ("If this is your team, could we talk for 15 minutes? If not, could you point "
                "me to the right person?")
    if has_opening:
        return ("Could you consider me for this role, or point me to the person hiring for it?")
    return ("Do you have an opening that fits, or could you point me to the person who "
            "handles engineering hiring?")


def generate_outreach(
    *,
    company_name: str,
    company_domain: str | None,
    company_notes: str | None,
    role: str,
    resume_variant: str | None = None,
    greet_name: str | None = None,
    recipient_title: str | None = None,
    opening: dict | None = None,
) -> dict:
    """Return {'subject': str, 'body': str} for one company.

    ``opening`` ({title, location, url, meets}) is a live job to write about; without
    one the email asks about backend roles in general. ``greet_name`` is set
    only for trustworthy names (see ``drafting.greeting_name``).
    """
    fit = _fit_sentence(company_name, company_domain, company_notes,
                        opening["title"] if opening else role, resume_variant,
                        opening.get("meets") if opening else None)
    if opening:
        place = f" ({opening['location']})" if opening.get("location") else ""
        intro = f"I'm interested in your {opening['title']} role{place}:\n{opening['url']}"
        subject = f"{opening['title']} at {company_name}: Java/Spring Boot, 3+ years"
    else:
        intro = f"I'm looking for a full-time backend engineering role at {company_name}."
        subject = f"Backend engineer for {company_name}: Java/Spring Boot, 3+ years"

    background = (
        "I'm an SDE-I at Bank of America with 3+ years in Java and Spring Boot. I build and run "
        "microservices that handle about 1 million requests a day, and I improved data retrieval "
        "performance by 60% by tuning our Oracle SQL queries and indexes."
    )
    if fit:
        background += f" {fit}"
    availability = settings.candidate_availability.strip().rstrip(".")
    closing = "My resume is attached."
    if availability:
        if availability.lower().startswith("available"):
            availability = f"I'm {availability[0].lower()}{availability[1:]}"
        closing += f" {availability}."
    links = "\n".join(x.strip() for x in settings.candidate_links.split(" | ") if x.strip())
    signature = "\n".join(x for x in (
        settings.candidate_name,
        " | ".join(x for x in (settings.candidate_email, settings.candidate_phone) if x),
        links,
    ) if x)

    greeting = f"Hi {_first_name(greet_name)}," if greet_name else "Hi,"
    body = "\n\n".join([
        greeting, intro, background, f"{_ask(recipient_title, bool(opening))} {closing}",
        f"Thanks,\n{signature}",
    ])
    return {"subject": subject[:500], "body": body}


def _first_name(name: str) -> str:
    first = name.split()[0]
    return first.capitalize() if first.isupper() or first.islower() else first


def generate_generic_outreach(
    *,
    company_name: str,
    company_domain: str | None,
    company_notes: str | None,
    role: str,
    resume_variant: str | None = None,
) -> dict:
    """The same email with no name, for a shared inbox (careers@/hr@)."""
    return generate_outreach(
        company_name=company_name, company_domain=company_domain,
        company_notes=company_notes, role=role, resume_variant=resume_variant,
    )


def _extract_json(text: str) -> dict:
    text = text.strip()
    start, end = text.find("{"), text.rfind("}")
    return json.loads(text[start : end + 1])
