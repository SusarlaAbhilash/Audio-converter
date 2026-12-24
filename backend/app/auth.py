"""Single-owner session authentication for private StudioVoice deployments.

The single owner is configured through Secret Manager-backed environment variables.
Sessions are stored in Firestore so logout revokes them across Cloud Run instances.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import os
import re
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

LOG = logging.getLogger("studiovoice.auth")

SESSION_COOKIE = "sv_session"
CSRF_COOKIE = "sv_csrf"
SESSION_COLLECTION = "studiovoiceSessions"
LOGIN_ATTEMPT_COLLECTION = "studiovoiceLoginAttempts"
SESSION_TTL_DEFAULT = 7 * 24 * 60 * 60
LOGIN_WINDOW_SECONDS = 15 * 60
LOGIN_MAX_ATTEMPTS = 5

router = APIRouter(prefix="/api/auth", tags=["authentication"])


class LoginRequest(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=1024)


def _firestore():
    # Firestore remains the StudioVoice data store; Firebase Authentication is not used.
    from .project_database import client
    return client()


def _owner_id() -> str:
    value = os.environ.get("STUDIOVOICE_OWNER_ID", "studiovoice-owner").strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", value):
        raise RuntimeError("STUDIOVOICE_OWNER_ID must contain 1–128 letters, digits, underscores or hyphens.")
    return value


def _session_secret() -> bytes:
    value = os.environ.get("STUDIOVOICE_SESSION_SECRET", "")
    secret = value.encode("utf-8")
    if len(secret) < 32:
        raise RuntimeError("STUDIOVOICE_SESSION_SECRET must be configured with at least 32 random bytes.")
    return secret


def _session_ttl() -> int:
    try:
        value = int(os.environ.get("STUDIOVOICE_SESSION_TTL_SECONDS", str(SESSION_TTL_DEFAULT)))
    except ValueError:
        value = SESSION_TTL_DEFAULT
    return min(max(value, 3600), 30 * 24 * 60 * 60)


def _cookie_secure() -> bool:
    return os.environ.get("STUDIOVOICE_COOKIE_SECURE", "true").strip().lower() not in {"0", "false", "no"}


def make_password_hash(password: str) -> str:
    """Create a scrypt password hash suitable for the Secret Manager value."""
    if len(password) < 12:
        raise ValueError("The owner password must contain at least 12 characters.")
    salt = secrets.token_bytes(16)
    derived = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2**14, r=8, p=1, dklen=64, maxmem=128 * 1024 * 1024)
    return "scrypt$16384$8$1$" + salt.hex() + "$" + derived.hex()


def verify_password(password: str, encoded: str) -> bool:
    """Verify the versioned scrypt format without accepting attacker-sized parameters."""
    try:
        algorithm, n_text, r_text, p_text, salt_hex, expected_hex = encoded.split("$", 5)
        if algorithm != "scrypt":
            return False
        n, r, p = int(n_text), int(r_text), int(p_text)
        if n < 2**14 or n > 2**18 or n & (n - 1) or not 1 <= r <= 16 or not 1 <= p <= 4:
            return False
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(expected_hex)
        if not 8 <= len(salt) <= 64 or len(expected) != 64:
            return False
        actual = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=n, r=r, p=p, dklen=len(expected), maxmem=256 * 1024 * 1024)
        return hmac.compare_digest(actual, expected)
    except (ValueError, TypeError, MemoryError):
        return False


def _signature(session_id: str) -> str:
    digest = hmac.new(_session_secret(), session_id.encode("ascii"), hashlib.sha256).digest()
    return base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")


def _session_document_id(session_id: str) -> str:
    return hashlib.sha256(session_id.encode("ascii")).hexdigest()


def _rate_limit_ref(request: Request, email: str):
    client_host = request.client.host if request.client else "unknown"
    identity = hashlib.sha256((email.casefold() + "|" + client_host).encode("utf-8")).hexdigest()
    return _firestore().collection(LOGIN_ATTEMPT_COLLECTION).document(identity)


def _as_datetime(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value)
            return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
        except ValueError:
            return None
    return None


def _check_login_lock(request: Request, email: str) -> None:
    snapshot = _rate_limit_ref(request, email).get()
    record = snapshot.to_dict() or {}
    blocked_until = _as_datetime(record.get("blocked_until"))
    if blocked_until and blocked_until > datetime.now(timezone.utc):
        retry_seconds = max(1, int((blocked_until - datetime.now(timezone.utc)).total_seconds()))
        raise HTTPException(
            status_code=429,
            detail="Too many unsuccessful sign-in attempts. Try again in 15 minutes.",
            headers={"Retry-After": str(retry_seconds)},
        )


def _record_login_failure(request: Request, email: str) -> None:
    from google.cloud import firestore

    db = _firestore()
    ref = _rate_limit_ref(request, email)
    now = datetime.now(timezone.utc)
    transaction = db.transaction()

    @firestore.transactional
    def apply(tx):
        snapshot = ref.get(transaction=tx)
        record = snapshot.to_dict() or {}
        started = _as_datetime(record.get("window_started_at"))
        attempts = int(record.get("attempts", 0))
        if not started or (now - started).total_seconds() >= LOGIN_WINDOW_SECONDS:
            started = now
            attempts = 0
        attempts += 1
        blocked_until = now + timedelta(seconds=LOGIN_WINDOW_SECONDS) if attempts >= LOGIN_MAX_ATTEMPTS else None
        tx.set(ref, {
            "attempts": attempts,
            "window_started_at": started,
            "blocked_until": blocked_until,
            "updated_at": now,
        })

    apply(transaction)


def _clear_login_failures(request: Request, email: str) -> None:
    _rate_limit_ref(request, email).delete()


def _load_session(request: Request) -> dict[str, Any] | None:
    value = request.cookies.get(SESSION_COOKIE, "")
    if not value or "." not in value:
        return None
    session_id, supplied_signature = value.rsplit(".", 1)
    if not session_id or not supplied_signature:
        return None
    try:
        expected_signature = _signature(session_id)
    except RuntimeError as exc:
        LOG.error("StudioVoice session signing is not configured: %s", exc)
        raise
    if not hmac.compare_digest(supplied_signature, expected_signature):
        return None

    db = _firestore()
    ref = db.collection(SESSION_COLLECTION).document(_session_document_id(session_id))
    snapshot = ref.get()
    if not snapshot.exists:
        return None
    record = snapshot.to_dict() or {}
    expires_at = _as_datetime(record.get("expires_at"))
    if not expires_at or expires_at <= datetime.now(timezone.utc):
        ref.delete()
        return None

    owner_id = str(record.get("owner_id") or "")
    email = str(record.get("email") or "")
    if owner_id != _owner_id() or not email:
        return None
    return {
        "user": {
            "uid": owner_id,
            "email": email,
            "name": "StudioVoice Owner",
            "auth_provider": "single_owner",
        },
        "ref": ref,
        "csrf_hash": str(record.get("csrf_hash") or ""),
        "expires_at": expires_at,
    }


def _csrf_valid(request: Request, session: dict[str, Any]) -> bool:
    cookie_token = request.cookies.get(CSRF_COOKIE, "")
    header_token = request.headers.get("X-CSRF-Token", "")
    if not cookie_token or not header_token:
        return False
    if not hmac.compare_digest(cookie_token, header_token):
        return False
    supplied_hash = hashlib.sha256(cookie_token.encode("utf-8")).hexdigest()
    return bool(session.get("csrf_hash")) and hmac.compare_digest(
        supplied_hash, str(session["csrf_hash"])
    )


def get_optional_current_user(request: Request) -> dict[str, Any] | None:
    cached = getattr(request.state, "current_user", None)
    if cached:
        return cached
    session = getattr(request.state, "owner_session", None) or _load_session(request)
    return session["user"] if session else None


def get_current_user(request: Request) -> dict[str, Any]:
    user = get_optional_current_user(request)
    if not user:
        raise HTTPException(status_code=401, detail="Sign in to access your private StudioVoice workspace.")
    return user


async def single_owner_auth_middleware(request: Request, call_next):
    """Protect every API route by default; only login/bootstrap endpoints stay public."""
    path = request.url.path
    if not path.startswith("/api/"):
        return await call_next(request)
    if path in {"/api/config", "/api/health", "/api/auth/login", "/api/auth/session"}:
        return await call_next(request)

    try:
        session = _load_session(request)
    except Exception:
        LOG.exception("Could not validate the StudioVoice owner session")
        return JSONResponse(
            {"detail": "Authentication service is temporarily unavailable."},
            status_code=503,
            headers={"Cache-Control": "no-store"},
        )
    if not session:
        return JSONResponse(
            {"detail": "Sign in to access your private StudioVoice workspace."},
            status_code=401,
            headers={"Cache-Control": "no-store"},
        )

    request.state.owner_session = session
    request.state.current_user = session["user"]
    if request.method.upper() not in {"GET", "HEAD", "OPTIONS"} and not _csrf_valid(request, session):
        return JSONResponse(
            {"detail": "The request could not be verified. Refresh StudioVoice and try again."},
            status_code=403,
            headers={"Cache-Control": "no-store"},
        )

    response = await call_next(request)
    if path.startswith("/api/auth/") or path.startswith("/api/settings/"):
        response.headers["Cache-Control"] = "no-store"
    return response


@router.post("/login")
def login(payload: LoginRequest, request: Request, response: Response):
    configured_email = os.environ.get("STUDIOVOICE_OWNER_EMAIL", "").strip()
    password_hash = os.environ.get("STUDIOVOICE_ADMIN_PASSWORD_HASH", "").strip()
    if not configured_email or not password_hash:
        raise HTTPException(status_code=503, detail="Single-owner login has not been configured by the administrator.")
    try:
        _session_secret()
        _owner_id()
        _check_login_lock(request, payload.email)
    except HTTPException:
        raise
    except Exception:
        LOG.exception("StudioVoice authentication configuration or session store is unavailable")
        raise HTTPException(status_code=503, detail="Authentication is temporarily unavailable.") from None

    email_matches = hmac.compare_digest(payload.email.strip().casefold(), configured_email.casefold())
    password_matches = verify_password(payload.password, password_hash)
    if not (email_matches and password_matches):
        try:
            _record_login_failure(request, payload.email.strip().casefold())
        except Exception:
            LOG.exception("Could not record failed StudioVoice login attempt")
        raise HTTPException(status_code=401, detail="The email address or password is incorrect.")

    try:
        _clear_login_failures(request, payload.email.strip().casefold())
        session_id = secrets.token_urlsafe(32)
        csrf_token = secrets.token_urlsafe(32)
        expires_at = datetime.now(timezone.utc) + timedelta(seconds=_session_ttl())
        db = _firestore()
        ref = db.collection(SESSION_COLLECTION).document(_session_document_id(session_id))
        ref.create({
            "owner_id": _owner_id(),
            "email": configured_email,
            "csrf_hash": hashlib.sha256(csrf_token.encode("utf-8")).hexdigest(),
            "created_at": datetime.now(timezone.utc),
            "expires_at": expires_at,
            "revoked": False,
        })
        cookie_value = session_id + "." + _signature(session_id)
        max_age = _session_ttl()
        response.set_cookie(
            SESSION_COOKIE, cookie_value, max_age=max_age, expires=max_age,
            path="/", secure=_cookie_secure(), httponly=True, samesite="lax",
        )
        response.set_cookie(
            CSRF_COOKIE, csrf_token, max_age=max_age, expires=max_age,
            path="/", secure=_cookie_secure(), httponly=False, samesite="lax",
        )
        response.headers["Cache-Control"] = "no-store"
        return {
            "authenticated": True,
            "user": {"uid": _owner_id(), "email": configured_email, "displayName": "StudioVoice Owner"},
        }
    except Exception:
        LOG.exception("Could not create StudioVoice owner session")
        raise HTTPException(status_code=503, detail="Could not create a sign-in session. Please try again.") from None


@router.get("/session")
def session_status(request: Request):
    try:
        session = _load_session(request)
    except Exception:
        LOG.exception("Could not read StudioVoice session")
        raise HTTPException(status_code=503, detail="Authentication is temporarily unavailable.") from None
    if not session:
        return {"authenticated": False, "user": None}
    user = session["user"]
    return {
        "authenticated": True,
        "user": {"uid": user["uid"], "email": user["email"], "displayName": user["name"]},
    }


@router.post("/logout")
def logout(request: Request, response: Response):
    session = getattr(request.state, "owner_session", None)
    if session:
        try:
            session["ref"].delete()
        except Exception:
            LOG.exception("Could not revoke StudioVoice owner session")
            raise HTTPException(status_code=503, detail="Could not securely end the session. Please retry.") from None
    response.delete_cookie(SESSION_COOKIE, path="/", secure=_cookie_secure(), httponly=True, samesite="lax")
    response.delete_cookie(CSRF_COOKIE, path="/", secure=_cookie_secure(), httponly=False, samesite="lax")
    response.headers["Cache-Control"] = "no-store"
    return {"authenticated": False}
