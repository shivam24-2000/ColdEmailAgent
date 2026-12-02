"""One-time (re-runnable) prep before the first Vercel deploy.

Run from backend/ with the same DATABASE_URL the deployment will use:

    ./venv/bin/python -m scripts.prepare_vercel

It:
1. creates any missing tables (incl. app_state, job_leases, resume_files);
2. uploads every ``resume_*.pdf`` from RESUME_DIR (default ../assets) to the DB,
   because Vercel's filesystem has no assets/ dir;
3. imports the local JSON state files (LLM spend ledger, quota flags, job
   history) so the budget cap and quota tracking carry over.

Nothing is deleted locally.
"""

from __future__ import annotations

import json
from pathlib import Path

from app.config import settings
from app.db import SessionLocal, ensure_schema
from app.models import ResumeFile
from app.services import state_store

BACKEND = Path(__file__).resolve().parents[1]

STATE_FILES = {
    "llm_spend": BACKEND / "llm_spend.json",
    "quota_state": BACKEND / "quota_state.json",
    "job_runs": BACKEND / "job_runs.json",
}


def upload_resumes() -> None:
    d = (BACKEND / settings.resume_dir).resolve()
    pdfs = sorted(d.glob("resume_*.pdf")) if d.exists() else []
    if not pdfs:
        print(f"! no resume_*.pdf found in {d} — drafting will fail until you add some")
        return
    # Recipients see this filename, so use the candidate's name rather than
    # the internal resume_<variant>.pdf naming.
    name = "_".join((settings.candidate_name or "").split())
    db = SessionLocal()
    try:
        for p in pdfs:
            variant = p.stem.removeprefix("resume_")
            filename = f"{name}_Resume.pdf" if name else p.name
            row = db.get(ResumeFile, variant)
            if row is None:
                db.add(ResumeFile(variant=variant, filename=filename, data=p.read_bytes()))
            else:
                row.filename, row.data = filename, p.read_bytes()
            print(f"  resume '{variant}' <- {p.name} ({p.stat().st_size // 1024} KB)")
        db.commit()
    finally:
        db.close()


def import_state() -> None:
    for key, path in STATE_FILES.items():
        if not path.exists():
            continue
        if state_store.load(key) is not None:
            print(f"  {key}: already in DB, leaving it")
            continue
        try:
            state_store.save(key, json.loads(path.read_text()))
            print(f"  {key}: imported from {path.name}")
        except ValueError:
            print(f"! {key}: {path.name} isn't valid JSON, skipped")


def main() -> None:
    print("Creating tables…")
    ensure_schema()
    print("Uploading resumes…")
    upload_resumes()
    print("Importing local state…")
    import_state()
    print("Done.")


if __name__ == "__main__":
    main()
