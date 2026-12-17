"""Gmail integration: installed-app OAuth + thin wrappers.

The OAuth client file (Desktop app) lives at ``settings.gmail_credentials_file``.
The user-authorization token is cached next to it as ``token.json`` and reused
across restarts. Both files are gitignored.

Only ``send_draft`` actually sends mail. The approval invariant that gates it
lives in the send service (Phase 3), not here.
"""

from __future__ import annotations

import base64
import os
from email.message import EmailMessage
from mimetypes import guess_type
from pathlib import Path

from typing import Any

from ..config import settings
from . import resume

# Scopes: read threads/messages, create drafts, send, and manage labels.
SCOPES = [
    "https://www.googleapis.com/auth/gmail.modify",
]

SENT_LABEL = "GhostWatch/Sent"


def _token_path() -> Path:
    creds_path = Path(settings.gmail_credentials_file)
    return creds_path.parent / "token.json"


_env_creds = None  # refreshed credentials cached for this serverless instance


def _credentials_from_env():
    """Credentials from GMAIL_TOKEN_JSON (the contents of token.json).

    Used on Vercel, where there's no browser for the OAuth flow and nothing can
    be written to disk. The refresh token in the JSON mints access tokens in
    memory; it only needs replacing if Google revokes it.
    """
    global _env_creds
    import json

    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials

    if _env_creds is None:
        info = json.loads(os.environ["GMAIL_TOKEN_JSON"])
        _env_creds = Credentials.from_authorized_user_info(info, SCOPES)
    if not _env_creds.valid:
        if not _env_creds.refresh_token:
            raise RuntimeError("GMAIL_TOKEN_JSON has no refresh_token; re-run auth_gmail.py")
        _env_creds.refresh(Request())
    return _env_creds


def get_credentials():
    """Load cached credentials, refreshing or running the browser flow as needed."""
    if os.getenv("GMAIL_TOKEN_JSON"):
        return _credentials_from_env()
    if os.getenv("VERCEL"):
        raise FileNotFoundError(
            "GMAIL_TOKEN_JSON is not set. Add the contents of backend/token.json "
            "as that environment variable in the Vercel project."
        )

    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from google_auth_oauthlib.flow import InstalledAppFlow

    token_path = _token_path()
    creds = None
    if token_path.exists():
        creds = Credentials.from_authorized_user_file(str(token_path), SCOPES)

    if creds and creds.valid:
        return creds

    if creds and creds.expired and creds.refresh_token:
        creds.refresh(Request())
    else:
        creds_file = settings.gmail_credentials_file
        if not os.path.exists(creds_file):
            raise FileNotFoundError(
                f"Gmail OAuth client file not found at '{creds_file}'. "
                "Download the Desktop-app credentials JSON from Google Cloud."
            )
        flow = InstalledAppFlow.from_client_secrets_file(creds_file, SCOPES)
        creds = flow.run_local_server(port=0)

    if creds is None:
        raise RuntimeError("Failed to obtain Gmail credentials")

    token_path.write_text(creds.to_json())
    return creds


def get_service() -> Any:
    from googleapiclient.discovery import build
    return build("gmail", "v1", credentials=get_credentials(), cache_discovery=False)


def get_profile() -> dict:
    """Return the connected account's profile (email address, message counts)."""
    svc = get_service()
    return svc.users().getProfile(userId="me").execute()


def _build_message(
    to: str,
    subject: str,
    body: str,
    attachments: list[str] | None = None,
    thread_headers: dict | None = None,
) -> EmailMessage:
    msg = EmailMessage()
    msg["To"] = to
    msg["Subject"] = subject
    msg.set_content(body)
    if thread_headers:
        for k, v in thread_headers.items():
            msg[k] = v
    for ref in attachments or []:
        # Resolves resume:<variant> refs from the DB, and local paths in dev.
        filename, data = resume.attachment_bytes(ref)
        ctype, _ = guess_type(filename)
        maintype, subtype = (ctype or "application/octet-stream").split("/", 1)
        msg.add_attachment(data, maintype=maintype, subtype=subtype, filename=filename)
    return msg


def _encode(msg: EmailMessage) -> str:
    return base64.urlsafe_b64encode(msg.as_bytes()).decode()


def create_draft(
    to: str,
    subject: str,
    body: str,
    attachments: list[str] | None = None,
    thread_id: str | None = None,
) -> dict:
    """Create a Gmail draft (does not send). Returns the draft resource."""
    svc = get_service()
    msg = _build_message(to, subject, body, attachments)
    message: dict = {"raw": _encode(msg)}
    if thread_id:
        message["threadId"] = thread_id
    return (
        svc.users()
        .drafts()
        .create(userId="me", body={"message": message})
        .execute()
    )


def send_draft(draft_id: str) -> dict:
    """Send an existing Gmail draft. Returns the sent message resource."""
    svc = get_service()
    return svc.users().drafts().send(userId="me", body={"id": draft_id}).execute()


def send_message(
    to: str,
    subject: str,
    body: str,
    attachments: list[str] | None = None,
    thread_id: str | None = None,
) -> dict:
    """Compose and send in one step. Returns the sent message resource."""
    svc = get_service()
    msg = _build_message(to, subject, body, attachments)
    message: dict = {"raw": _encode(msg)}
    if thread_id:
        message["threadId"] = thread_id
    return svc.users().messages().send(userId="me", body=message).execute()


def list_thread_messages(thread_id: str) -> list[dict]:
    """Return full message resources for a thread (oldest first)."""
    svc = get_service()
    thread = (
        svc.users().threads().get(userId="me", id=thread_id, format="full").execute()
    )
    return thread.get("messages", [])


def list_bounce_ids(days: int = 30) -> list[str]:
    """Ids of delivery-failure notices, spam included (some land there)."""
    svc = get_service()
    ids: list[str] = []
    token = None
    while True:
        page = svc.users().messages().list(
            userId="me", includeSpamTrash=True, maxResults=200, pageToken=token,
            q=f"from:(mailer-daemon OR postmaster) newer_than:{days}d",
        ).execute()
        ids += [m["id"] for m in page.get("messages", [])]
        token = page.get("nextPageToken")
        if not token:
            return ids


def get_message(message_id: str) -> dict:
    return get_service().users().messages().get(
        userId="me", id=message_id, format="full").execute()


def replied_to_thread(msg: dict) -> str | None:
    """Thread of the message this one refers to, even if Gmail filed it separately."""
    refs = (_header(msg, "In-Reply-To") or _header(msg, "References")).split()
    if not refs:
        return None
    found = get_service().users().messages().list(
        userId="me", includeSpamTrash=True, q=f"rfc822msgid:{refs[-1].strip('<>')}",
    ).execute().get("messages")
    return found[0]["threadId"] if found else None


def _ensure_label(svc: Any, name: str) -> str:
    existing = svc.users().labels().list(userId="me").execute().get("labels", [])
    for lbl in existing:
        if lbl["name"] == name:
            return lbl["id"]
    created = (
        svc.users()
        .labels()
        .create(
            userId="me",
            body={
                "name": name,
                "labelListVisibility": "labelShow",
                "messageListVisibility": "show",
            },
        )
        .execute()
    )
    return created["id"]


def _header(msg: dict, name: str) -> str:
    for h in msg.get("payload", {}).get("headers", []):
        if h["name"].lower() == name.lower():
            return h["value"]
    return ""


def message_header(msg: dict, name: str) -> str:
    """A header's value from a message resource ('' when absent)."""
    return _header(msg, name)


def message_from(msg: dict) -> str:
    """The 'From' header of a message resource (e.g. 'Jane <jane@x.com>')."""
    return _header(msg, "From")


def _strip_quoted(text: str) -> str:
    """Drop quoted reply history so classification sees only the new message.

    Removes '>' quote lines and everything after common reply separators
    ('On <date> ... wrote:', '-----Original Message-----'). Falls back to the
    full text if stripping would leave nothing.
    """
    import re

    # Cut at the "On ... wrote:" separator (handles wrapped variants).
    m = re.search(r"\nOn .*wrote:", text)
    if m:
        text = text[: m.start()]
    text = re.split(r"-----\s*Original Message\s*-----", text)[0]
    lines = [ln for ln in text.splitlines() if not ln.lstrip().startswith(">")]
    stripped = "\n".join(lines).strip()
    return stripped or text.strip()


def message_text(msg: dict, max_chars: int = 4000) -> str:
    """Extract readable text from a message resource (plain-text preferred).

    Quoted reply history is stripped so only the sender's new words remain.
    """
    payload = msg.get("payload", {})

    def walk(part) -> str:
        mime = part.get("mimeType", "")
        body = part.get("body", {})
        data = body.get("data")
        if mime == "text/plain" and data:
            return base64.urlsafe_b64decode(data).decode("utf-8", "replace")
        text = ""
        for sub in part.get("parts", []) or []:
            text += walk(sub)
        return text

    text = walk(payload).strip()
    if not text:  # fall back to HTML stripped, then the snippet
        def walk_html(part) -> str:
            if part.get("mimeType") == "text/html" and part.get("body", {}).get("data"):
                raw = base64.urlsafe_b64decode(part["body"]["data"]).decode(
                    "utf-8", "replace"
                )
                from bs4 import BeautifulSoup

                return BeautifulSoup(raw, "html.parser").get_text(" ")
            out = ""
            for sub in part.get("parts", []) or []:
                out += walk_html(sub)
            return out

        text = walk_html(payload).strip() or msg.get("snippet", "")
    text = _strip_quoted(text)
    return " ".join(text.split())[:max_chars]


def apply_label(message_id: str, label_name: str = SENT_LABEL) -> dict:
    """Apply a label (creating it if missing) to a message."""
    svc = get_service()
    label_id = _ensure_label(svc, label_name)
    return (
        svc.users()
        .messages()
        .modify(userId="me", id=message_id, body={"addLabelIds": [label_id]})
        .execute()
    )
