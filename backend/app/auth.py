"""Single-user login for the dashboard API, plus the cron secret.

The dashboard can send email from your Gmail, so a public deployment must not be
open. Set ``DASHBOARD_PASSWORD``; logging in sets an HMAC-signed, HttpOnly
session cookie. Without a password the API is open only when running locally —
on Vercel it refuses every request (fails closed).

``/api/cron/*`` authenticates with ``Authorization: Bearer $CRON_SECRET``
instead (Vercel Cron sends exactly that header when CRON_SECRET is set).
"""

from __future__ import annotations

import hashlib
import hmac
import os
import time

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel

COOKIE = "applier_session"
# Sliding idle timeout: a session expires this long after its last use, and
# every authenticated request extends it. The dashboard also signs out on its
# own after the same idle period (with a one-minute warning).
SESSION_IDLE_SECONDS = max(60, int(float(os.getenv("SESSION_IDLE_MINUTES", "10")) * 60))

# Reachable without a session.
PUBLIC_PATHS = {"/api/health", "/api/auth/login", "/api/auth/logout", "/api/auth/me"}

router = APIRouter(prefix="/api/auth", tags=["auth"])


def _password() -> str:
    return os.getenv("DASHBOARD_PASSWORD", "")


def _secret() -> bytes:
    explicit = os.getenv("SESSION_SECRET")
    if explicit:
        return explicit.encode()
    # Derived from the password, so changing the password logs everyone out.
    return hashlib.sha256(("applier-session:" + _password()).encode()).digest()


def _sign(payload: str) -> str:
    return hmac.new(_secret(), payload.encode(), hashlib.sha256).hexdigest()


def _make_token() -> str:
    exp = str(int(time.time()) + SESSION_IDLE_SECONDS)
    return f"{exp}.{_sign(exp)}"


def _valid_token(token: str | None) -> bool:
    if not token or "." not in token:
        return False
    exp, sig = token.split(".", 1)
    if not hmac.compare_digest(sig, _sign(exp)):
        return False
    try:
        return int(exp) > time.time()
    except ValueError:
        return False


def auth_required() -> bool:
    return bool(_password())


def is_authenticated(request: Request) -> bool:
    if not auth_required():
        return not os.getenv("VERCEL")  # open locally, closed on Vercel
    return _valid_token(request.cookies.get(COOKIE))


def cron_authorized(request: Request) -> bool:
    secret = os.getenv("CRON_SECRET", "")
    if not secret:
        return False
    header = request.headers.get("authorization", "")
    return hmac.compare_digest(header, f"Bearer {secret}")


async def auth_middleware(request: Request, call_next):
    path = request.url.path
    if not path.startswith("/api/") or path in PUBLIC_PATHS:
        return await call_next(request)
    if path.startswith("/api/cron/"):
        if cron_authorized(request):
            return await call_next(request)
        return JSONResponse({"detail": "Invalid or missing CRON_SECRET"}, status_code=401)
    if not is_authenticated(request):
        detail = (
            "Not logged in"
            if auth_required()
            else "DASHBOARD_PASSWORD is not set on this deployment; API is locked."
        )
        return JSONResponse({"detail": detail}, status_code=401)
    response = await call_next(request)
    _refresh_session(request, response)
    return response


def _set_session_cookie(request: Request, response: Response) -> None:
    response.set_cookie(
        COOKIE,
        _make_token(),
        max_age=SESSION_IDLE_SECONDS,
        httponly=True,
        secure=request.url.scheme == "https" or bool(os.getenv("VERCEL")),
        samesite="lax",
        path="/",
    )


def _refresh_session(request: Request, response: Response) -> None:
    """Slide the idle timeout forward on any authenticated request."""
    if auth_required() and _valid_token(request.cookies.get(COOKIE)):
        _set_session_cookie(request, response)


class LoginIn(BaseModel):
    password: str


@router.get("/me")
def me(request: Request, response: Response):
    """Session check; also the dashboard's keep-alive while you're active."""
    _refresh_session(request, response)
    return {
        "authenticated": is_authenticated(request),
        "auth_required": auth_required() or bool(os.getenv("VERCEL")),
        "idle_timeout_seconds": SESSION_IDLE_SECONDS,
    }


@router.post("/login")
def login(payload: LoginIn, request: Request, response: Response):
    pw = _password()
    if not pw:
        raise HTTPException(status_code=503, detail="DASHBOARD_PASSWORD is not configured.")
    if not hmac.compare_digest(payload.password.encode(), pw.encode()):
        time.sleep(1)  # slow down guessing
        raise HTTPException(status_code=401, detail="Wrong password")
    _set_session_cookie(request, response)
    return {"authenticated": True, "idle_timeout_seconds": SESSION_IDLE_SECONDS}


@router.post("/logout")
def logout(response: Response):
    response.delete_cookie(COOKIE, path="/")
    return {"authenticated": False}
