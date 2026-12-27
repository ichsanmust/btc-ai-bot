"""Login, sessions, CSRF (spec 6.12). Single user, PBKDF2 hashes, DB sessions."""
import base64
import hashlib
import hmac
import ipaddress
import secrets
import threading
import time
from functools import lru_cache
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
    """Too many failures from this address; it may try again after LOCK_SECONDS."""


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


@lru_cache
def _dummy_hash() -> str:
    """Burns the same CPU time for unknown usernames (computed on first use)."""
    return hash_password("dummy-password-for-timing")


def _token_key(token: str) -> str:
    """Sessions are stored by sha256(token); the plaintext only lives in the cookie."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class LoginLimiter:
    """Failed logins per client address, in memory (one worker). Counted per address and not per account, so
    nobody can lock the owner out by guessing, and known and unknown usernames behave the same.
    Changes are made under _LOGIN_LOCK."""

    def __init__(self, max_entries: int = 10_000):
        self._max = max_entries
        self._fails: dict[str, tuple[int, int]] = {}  # address -> (count, forget at)

    def __len__(self) -> int:
        return len(self._fails)

    @staticmethod
    def _key(ip: str) -> str:
        """One IPv6 user usually owns a whole /64."""
        try:
            addr = ipaddress.ip_address(ip)
        except ValueError:
            return ip
        if addr.version == 6 and addr.ipv4_mapped is not None:
            return str(addr.ipv4_mapped)
        return str(ipaddress.ip_network((addr, 64), strict=False)) if addr.version == 6 else ip

    def locked(self, ip: str, now: int) -> bool:
        count, until = self._fails.get(self._key(ip), (0, 0))
        return count >= MAX_FAILURES and now < until

    def failed(self, ip: str, now: int) -> None:
        key = self._key(ip)
        count, until = self._fails.pop(key, (0, 0))
        if len(self._fails) >= self._max:
            self._fails = {k: v for k, v in self._fails.items() if v[1] > now}
            while len(self._fails) >= self._max:
                self._fails.pop(next(iter(self._fails)))  # the oldest
        self._fails[key] = (count + 1 if now < until else 1, now + LOCK_SECONDS)

    def clear(self, ip: str) -> None:
        self._fails.pop(self._key(ip), None)


# login() does check-verify-count around a slow PBKDF2; serialize it so parallel
# guesses cannot slip past the limiter. The app runs a single worker (spec 6.14).
_LOGIN_LOCK = threading.Lock()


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
        _drop_sessions(session, user.id)
    session.commit()


def login(session: Session, username: str, pw: str, now: int, limiter: LoginLimiter | None = None,
          ip: str = "") -> str:
    """Returns the plaintext session token. Holds a process-wide lock for its whole
    duration (~0.3s of PBKDF2), so the HTTP route calling it MUST be a sync `def`
    (run in the threadpool), never `async def`, or it would block the event loop."""
    if limiter is not None and limiter.locked(ip, now):
        raise LoginLocked()  # before the lock: a locked address must not hold up other logins
    with _LOGIN_LOCK:
        if limiter is None:
            return _login(session, username, pw, now)
        if limiter.locked(ip, now):
            raise LoginLocked()
        try:
            token = _login(session, username, pw, now)
        except LoginFailed:
            limiter.failed(ip, now)
            raise
        limiter.clear(ip)
        return token


def _login(session: Session, username: str, pw: str, now: int) -> str:
    user = session.scalar(select(User).where(User.username == username))
    if user is None:
        verify_password(pw, _dummy_hash())
        raise LoginFailed()
    if not verify_password(pw, user.password_hash):
        raise LoginFailed()
    session.execute(delete(UserSession).where(UserSession.expires_ts <= now))
    token = secrets.token_urlsafe(32)
    session.add(UserSession(token=_token_key(token), user_id=user.id, created_ts=now,
                            expires_ts=now + SESSION_SECONDS))
    session.commit()
    return token


def user_for_token(session: Session, token: str | None, now: int) -> User | None:
    if not token:
        return None
    row = session.get(UserSession, _token_key(token))
    if row is None or row.expires_ts <= now:
        return None
    return session.get(User, row.user_id)


def logout(session: Session, token: str) -> None:
    session.execute(delete(UserSession).where(UserSession.token == _token_key(token)))
    session.commit()


def change_password(session: Session, user: User, old: str, new: str, now: int,
                    keep_token: str | None) -> None:
    # `user` may be detached (its request session closed): re-fetch and mutate ours.
    user = session.get(User, user.id)
    if not verify_password(old, user.password_hash):
        raise LoginFailed()
    _check_length(new)
    user.password_hash = hash_password(new)
    _drop_sessions(session, user.id, _token_key(keep_token) if keep_token else None)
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
