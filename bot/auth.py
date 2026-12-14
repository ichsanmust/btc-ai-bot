"""Login, sessions, CSRF (spec 6.12). Single user, PBKDF2 hashes, DB sessions."""
import base64
import hashlib
import hmac
import secrets
import time
from urllib.parse import urlsplit

from fastapi import HTTPException, Request
from fastapi.responses import Response
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from bot.models import User, UserSession

COOKIE_NAME = "btcbot_session"
ITERATIONS = 390_000
MIN_PASSWORD_LEN = 10
MAX_FAILURES = 5
LOCK_SECONDS = 300
SESSION_SECONDS = 7 * 86400
_ALGO = "pbkdf2_sha256"
_UNSAFE_METHODS = {"POST", "PUT", "DELETE", "PATCH"}


class LoginFailed(Exception):
    """Wrong username or password (deliberately indistinguishable)."""


class LoginLocked(Exception):
    """Too many failures; login is locked until `locked_until`."""


def _b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


def _derive(pw: str, salt: bytes, iterations: int) -> bytes:
    return hashlib.pbkdf2_hmac("sha256", pw.encode("utf-8"), salt, iterations)


def hash_password(pw: str) -> str:
    salt = secrets.token_bytes(16)
    return f"{_ALGO}${ITERATIONS}${_b64(salt)}${_b64(_derive(pw, salt, ITERATIONS))}"


def verify_password(pw: str, stored: str) -> bool:
    try:
        algo, iters, salt_b64, hash_b64 = stored.split("$")
        if algo != _ALGO:
            return False
        expected = base64.b64decode(hash_b64)
        actual = _derive(pw, base64.b64decode(salt_b64), int(iters))
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(actual, expected)


# Used to burn the same CPU time for unknown usernames.
_DUMMY_HASH = hash_password("dummy-password-for-timing")


def _check_length(pw: str) -> None:
    if len(pw) < MIN_PASSWORD_LEN:
        raise ValueError(f"password must be at least {MIN_PASSWORD_LEN} characters")


def _drop_sessions(session: Session, user_id: int, keep_token: str | None = None) -> None:
    stmt = delete(UserSession).where(UserSession.user_id == user_id)
    if keep_token is not None:
        stmt = stmt.where(UserSession.token != keep_token)
    session.execute(stmt)


def set_password(session: Session, username: str, pw: str, now: int) -> None:
    """Create or replace the user; revokes all of the user's sessions."""
    _check_length(pw)
    user = session.scalar(select(User).where(User.username == username))
    if user is None:
        user = User(username=username, password_hash=hash_password(pw), failed_count=0)
        session.add(user)
        session.flush()
    else:
        user.password_hash = hash_password(pw)
        user.failed_count = 0
        user.locked_until = None
        _drop_sessions(session, user.id)
    session.commit()


def login(session: Session, username: str, pw: str, now: int) -> str:
    user = session.scalar(select(User).where(User.username == username))
    if user is None:
        verify_password(pw, _DUMMY_HASH)
        raise LoginFailed()
    if user.locked_until is not None:
        if user.locked_until > now:
            raise LoginLocked()
        user.locked_until = None
        user.failed_count = 0
    if not verify_password(pw, user.password_hash):
        user.failed_count += 1
        if user.failed_count >= MAX_FAILURES:
            user.locked_until = now + LOCK_SECONDS
        session.commit()
        raise LoginFailed()
    user.failed_count = 0
    user.locked_until = None
    token = secrets.token_urlsafe(32)
    session.add(UserSession(token=token, user_id=user.id, created_ts=now,
                            expires_ts=now + SESSION_SECONDS))
    session.commit()
    return token


def user_for_token(session: Session, token: str | None, now: int) -> User | None:
    if not token:
        return None
    row = session.get(UserSession, token)
    if row is None or row.expires_ts <= now:
        return None
    return session.get(User, row.user_id)


def logout(session: Session, token: str) -> None:
    session.execute(delete(UserSession).where(UserSession.token == token))
    session.commit()


def change_password(session: Session, user: User, old: str, new: str, now: int,
                    keep_token: str | None) -> None:
    if not verify_password(old, user.password_hash):
        raise LoginFailed()
    _check_length(new)
    user.password_hash = hash_password(new)
    _drop_sessions(session, user.id, keep_token)
    session.commit()


# --- FastAPI glue -----------------------------------------------------------
# The app must expose a session factory as `app.state.session_factory`.

def set_session_cookie(response: Response, token: str, secure: bool) -> None:
    response.set_cookie(COOKIE_NAME, token, max_age=SESSION_SECONDS, httponly=True,
                        samesite="lax", secure=secure, path="/")


def clear_session_cookie(response: Response) -> None:
    response.delete_cookie(COOKIE_NAME, path="/")


def require_user(request: Request) -> User:
    """API paths get 401, pages get a redirect to /login."""
    token = request.cookies.get(COOKIE_NAME)
    with request.app.state.session_factory() as s:
        user = user_for_token(s, token, int(time.time()))
    if user is not None:
        return user
    if request.url.path.startswith("/api/"):
        raise HTTPException(status_code=401, detail="not authenticated")
    raise HTTPException(status_code=303, headers={"Location": "/login"})


def _netloc(url: str | None) -> str | None:
    if not url:
        return None
    parts = urlsplit(url)
    return parts.netloc.lower() or None


def check_origin(request: Request) -> None:
    """CSRF guard for state-changing requests: Origin (else Referer) must match
    the request host. Proxy headers are honored only via uvicorn's
    --proxy-headers, never read here."""
    if request.method not in _UNSAFE_METHODS:
        return
    source = _netloc(request.headers.get("origin")) if "origin" in request.headers \
        else _netloc(request.headers.get("referer"))
    if source is None or source != request.url.netloc.lower():
        raise HTTPException(status_code=403, detail="bad origin")
