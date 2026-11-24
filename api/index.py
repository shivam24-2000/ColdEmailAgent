"""Vercel serverless entrypoint: exposes the FastAPI app from backend/.

vercel.json rewrites every /api/* request here; FastAPI still sees the original
path, so routes are unchanged. The React dashboard is served by Vercel's CDN.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))

from app.main import app  # noqa: E402,F401
