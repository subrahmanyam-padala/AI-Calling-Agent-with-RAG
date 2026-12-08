from collections import defaultdict, deque
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from hmac import compare_digest, digest
from math import ceil
from secrets import token_urlsafe
from threading import Lock
from time import monotonic

from fastapi import Request, Response
from sqlalchemy import delete
from sqlalchemy.orm import Session

from backend.app.core.errors import ApiError, error_response
from backend.app.db.models import AdminSession

COOKIE_NAME = "real_estate_admin"
SESSION_SECONDS = 8 * 3600


class RateLimits:
    def __init__(self) -> None:
        self._lock = Lock()
        self._hits: dict[tuple[str, str], deque[float]] = defaultdict(deque)
        self._last_cleanup = monotonic()

    def consume(self, address: str, scope: str, maximum: int) -> int:
        now = monotonic()
        cutoff = now - 60
        with self._lock:
            if now - self._last_cleanup >= 60:
                self._hits = defaultdict(deque, {key: hits for key, hits in self._hits.items() if hits[-1] > cutoff})
                self._last_cleanup = now
            hits = self._hits[address, scope]
            while hits and hits[0] <= cutoff:
                hits.popleft()
            if len(hits) >= maximum:
                return max(1, ceil(hits[0] - cutoff))
            hits.append(now)
            return 0


async def limit_api(request: Request, call_next):
    path = request.url.path.rstrip("/")
    if path.startswith("/api/v1/"):
        login = path == "/api/v1/admin/login"
        address = request.client.host if request.client else "unknown"
        wait = request.app.state.rates.consume(address, "login" if login else "http", 8 if login else 240)
        if wait:
            return error_response(request, 429, "rate_limited", "Too many requests. Try again shortly.",
                                  headers={"Retry-After": str(wait), "Cache-Control": "no-store"})
    response = await call_next(request)
    if path.startswith("/api/v1/"):
        response.headers["Cache-Control"] = "no-store"
    return response


def check_admin_header(request: Request) -> None:
    if request.method not in {"GET", "HEAD", "OPTIONS"} and request.headers.get("X-Admin-Request") != "1":
        raise ApiError(403, "admin_header_required", "The admin request header is required.")


def require_admin(request: Request) -> None:
    check_admin_header(request)
    token = request.cookies.get(COOKIE_NAME, "")
    password = request.app.state.settings.admin_password
    if password and len(token) == 43:
        with request.app.state.sessions() as db:
            session = db.get(AdminSession, _digest(token))
            if (session and session.expires_at > datetime.now(UTC)
                    and compare_digest(session.credential_hash, _binding(token, password.get_secret_value()))):
                return
    raise ApiError(401, "admin_required", "Sign in as an administrator.")


def sign_in(request: Request, response: Response, supplied: str, db: Session) -> None:
    check_admin_header(request)
    password = request.app.state.settings.admin_password
    if not password:
        raise ApiError(503, "admin_unconfigured", "Configure ADMIN_PASSWORD before using the administrator console.")
    credential_hash = _digest(password.get_secret_value())
    if not compare_digest(credential_hash, _digest(supplied)):
        raise ApiError(401, "invalid_credentials", "The administrator password is incorrect.")
    token = token_urlsafe(32)
    now = datetime.now(UTC)
    with db.begin():
        db.execute(delete(AdminSession).where(AdminSession.expires_at <= now))
        previous = request.cookies.get(COOKIE_NAME, "")
        if len(previous) == 43:
            db.execute(delete(AdminSession).where(AdminSession.token_hash == _digest(previous)))
        db.add(AdminSession(token_hash=_digest(token), credential_hash=_binding(token, password.get_secret_value()),
                            expires_at=now + timedelta(seconds=SESSION_SECONDS)))
    response.set_cookie(COOKIE_NAME, token, max_age=SESSION_SECONDS, path="/api/v1", httponly=True,
                        secure=request.app.state.settings.admin_cookie_secure, samesite="strict")


def sign_out(request: Request, response: Response, db: Session) -> None:
    check_admin_header(request)
    token = request.cookies.get(COOKIE_NAME, "")
    if len(token) == 43:
        with db.begin():
            db.execute(delete(AdminSession).where(AdminSession.token_hash == _digest(token)))
    response.delete_cookie(COOKIE_NAME, path="/api/v1", httponly=True,
                           secure=request.app.state.settings.admin_cookie_secure, samesite="strict")


def _digest(value: str) -> str:
    return sha256(value.encode()).hexdigest()


def _binding(token: str, password: str) -> str:
    return digest(token.encode(), password.encode(), "sha256").hex()
