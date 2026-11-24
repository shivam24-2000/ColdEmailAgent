"""Resume ingestion: role-specific variants, text extracted once for LLM context.

Variants are PDFs named ``resume_{variant}.pdf``. They're read from the
``resume_files`` table first (the only option on Vercel, whose filesystem has no
assets/ dir), falling back to ``settings.resume_dir`` for local development.
Upload local PDFs to the DB with ``python -m scripts.prepare_vercel``.

Each application records which variant to send, so a Data Science role gets the
stats-leaning resume and an AI Engineering role gets the GenAI-leaning one.

Draft attachments are stored as ``resume:<variant>`` references (older rows hold
absolute local paths, which ``attachment_bytes`` still resolves by filename).
"""

from __future__ import annotations

import io
import re
from functools import lru_cache
from pathlib import Path

from pypdf import PdfReader

from ..config import settings

REF_PREFIX = "resume:"


def _db_variants() -> dict[str, str]:
    """variant -> filename for every resume stored in the DB ({} if unreachable)."""
    try:
        from sqlalchemy import select

        from ..db import SessionLocal, ensure_schema
        from ..models import ResumeFile

        ensure_schema()
        db = SessionLocal()
        try:
            return {
                v: f for v, f in db.execute(select(ResumeFile.variant, ResumeFile.filename))
            }
        finally:
            db.close()
    except Exception:  # noqa: BLE001 - fall back to the local directory
        return {}


def _local_path(variant: str) -> Path:
    return Path(settings.resume_dir) / f"resume_{variant}.pdf"


def available_variants() -> list[str]:
    found = set(_db_variants())
    d = Path(settings.resume_dir)
    if d.exists():
        found |= {p.stem.removeprefix("resume_") for p in d.glob("resume_*.pdf")}
    return sorted(found)


def resolve_variant(variant: str | None) -> str:
    """Fall back to the default variant when unset or unknown."""
    if variant and (variant in _db_variants() or _local_path(variant).exists()):
        return variant
    return settings.resume_default_variant


@lru_cache(maxsize=8)
def resume_bytes(variant: str | None = None) -> tuple[str, bytes]:
    """(filename, PDF bytes) for a variant, from the DB or the local dir."""
    v = resolve_variant(variant)
    try:
        from ..db import SessionLocal, ensure_schema
        from ..models import ResumeFile

        ensure_schema()
        db = SessionLocal()
        try:
            row = db.get(ResumeFile, v)
            if row is not None:
                return row.filename, bytes(row.data)
        finally:
            db.close()
    except Exception:  # noqa: BLE001
        pass
    path = _local_path(v)
    if path.exists():
        return path.name, path.read_bytes()
    raise FileNotFoundError(
        f"Resume variant '{v}' not found in the database or at {path.resolve()}. "
        f"Available: {available_variants() or 'none'}"
    )


def resume_ref(variant: str | None = None) -> str:
    """The attachment reference stored on a draft for this variant."""
    v = resolve_variant(variant)
    resume_bytes(v)  # fail early, at drafting time, if it doesn't exist
    return f"{REF_PREFIX}{v}"


def attachment_bytes(ref: str) -> tuple[str, bytes]:
    """Resolve a stored attachment reference to (filename, bytes).

    Accepts ``resume:<variant>``, an existing local path, or a legacy absolute
    path to ``resume_<variant>.pdf`` from another machine (matched by filename).
    """
    if ref.startswith(REF_PREFIX):
        return resume_bytes(ref[len(REF_PREFIX):])
    p = Path(ref)
    if p.exists():
        return p.name, p.read_bytes()
    m = re.fullmatch(r"resume_(.+)\.pdf", p.name)
    if m:
        return resume_bytes(m.group(1))
    raise FileNotFoundError(f"Attachment not found: {ref}")


def resume_abspath(variant: str | None = None) -> Path:
    """Local path of a variant (local development only)."""
    path = _local_path(resolve_variant(variant)).resolve()
    if not path.exists():
        raise FileNotFoundError(f"Resume not found at {path}")
    return path


@lru_cache(maxsize=8)
def resume_text(variant: str | None = None) -> str:
    _, data = resume_bytes(variant)
    reader = PdfReader(io.BytesIO(data))
    return "\n".join(page.extract_text() or "" for page in reader.pages).strip()
