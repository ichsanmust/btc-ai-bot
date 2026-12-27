from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi import Depends, FastAPI
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.pool import StaticPool

from bot import auth
from bot.auth import (COOKIE_NAME, LoginFailed, LoginLimiter, LoginLocked, change_password, check_origin,
                      hash_password, login, logout, require_user, set_password,
                      user_for_token, verify_password)
from bot.db import init_db, make_engine, make_session_factory
from bot.models import User, UserSession

NOW = 1_797_000_000
PW = "correct-horse-battery"


def test_hash_roundtrip_and_format():
    h = hash_password(PW)
    algo, iters, salt, digest = h.split("$")
    assert (algo, iters) == ("pbkdf2_sha256", "390000")
    assert h != hash_password(PW)  # random salt
    assert verify_password(PW, h)
    assert not verify_password("wrong-password-x", h)
    assert not verify_password(PW, "garbage")


def test_set_password_min_length_and_replace(session):
    with pytest.raises(ValueError):
        set_password(session, "owner", "short", NOW)
    set_password(session, "owner", PW, NOW)
    token = login(session, "owner", PW, NOW)
    set_password(session, "owner", "another-password-1", NOW)
    assert user_for_token(session, token, NOW) is None
    assert session.query(User).count() == 1


def wrong(session, limiter, ip, username="owner", now=NOW):
    with pytest.raises(LoginFailed):
        login(session, username, "wrong-password-x", now, limiter, ip)


def test_login_lockout_is_per_address(session):
    set_password(session, "owner", PW, NOW)
    limiter = LoginLimiter()
    for _ in range(5):
        wrong(session, limiter, "203.0.113.9")
    with pytest.raises(LoginLocked):
        login(session, "owner", PW, NOW + 10, limiter, "203.0.113.9")  # even the right password
    assert login(session, "owner", PW, NOW + 10, limiter, "198.51.100.7")  # pemilik tidak ikut terkunci
    assert login(session, "owner", PW, NOW + 301, limiter, "203.0.113.9")  # lock expired


def test_lockout_does_not_reveal_whether_a_username_exists(session):
    set_password(session, "owner", PW, NOW)
    limiter = LoginLimiter()
    for ip, name in (("203.0.113.1", "owner"), ("203.0.113.2", "nobody")):
        for _ in range(5):
            wrong(session, limiter, ip, name)
        with pytest.raises(LoginLocked):
            login(session, name, "wrong-password-x", NOW, limiter, ip)


def test_successful_login_clears_failures(session):
    set_password(session, "owner", PW, NOW)
    limiter = LoginLimiter()
    for _ in range(3):
        for _ in range(4):
            wrong(session, limiter, "203.0.113.9")
        assert login(session, "owner", PW, NOW, limiter, "203.0.113.9")


def test_old_failures_are_forgotten(session):
    set_password(session, "owner", PW, NOW)
    limiter = LoginLimiter()
    for _ in range(4):
        wrong(session, limiter, "203.0.113.9")
    wrong(session, limiter, "203.0.113.9", now=NOW + 301)
    assert login(session, "owner", PW, NOW + 302, limiter, "203.0.113.9")


def test_ipv6_neighbours_share_one_limit():
    limiter = LoginLimiter()
    for n in range(5):
        limiter.failed(f"2001:db8:1:2::{n + 1:x}", NOW)
    assert limiter.locked("2001:db8:1:2:ffff::1", NOW)
    assert not limiter.locked("2001:db8:1:3::1", NOW)


def test_ipv4_mapped_addresses_are_counted_apart():
    limiter = LoginLimiter()
    for _ in range(5):
        limiter.failed("::ffff:203.0.113.9", NOW)
    assert limiter.locked("203.0.113.9", NOW) and not limiter.locked("::ffff:198.51.100.7", NOW)


def test_locked_address_does_not_queue_behind_other_logins(session):
    limiter = LoginLimiter()
    for _ in range(5):
        limiter.failed("203.0.113.9", NOW)
    with ThreadPoolExecutor(1) as ex, auth._LOGIN_LOCK:
        with pytest.raises(LoginLocked):
            ex.submit(login, session, "owner", PW, NOW, limiter, "203.0.113.9").result(timeout=2)


def test_limiter_memory_is_bounded():
    limiter = LoginLimiter(max_entries=100)
    for n in range(1000):
        limiter.failed(f"10.0.{n // 250}.{n % 250}", NOW)
    assert len(limiter) <= 100


def test_unknown_user_same_error(session):
    with pytest.raises(LoginFailed):
        login(session, "nobody", PW, NOW)


def test_session_expiry(session):
    set_password(session, "owner", PW, NOW)
    token = login(session, "owner", PW, NOW)
    assert user_for_token(session, token, NOW + 7 * 86400 - 1).username == "owner"
    assert user_for_token(session, token, NOW + 7 * 86400) is None
    assert user_for_token(session, "nope", NOW) is None
    assert user_for_token(session, None, NOW) is None


def test_concurrent_wrong_guesses_lock_out(tmp_path):
    engine = make_engine(f"sqlite:///{tmp_path}/c.db", connect_args={"timeout": 30})
    init_db(engine, NOW)
    session_factory = make_session_factory(engine)
    with session_factory() as s:
        set_password(s, "owner", PW, NOW)

    limiter = LoginLimiter()

    def attempt(_):
        with session_factory() as s:
            try:
                login(s, "owner", "wrong-password-x", NOW, limiter, "203.0.113.9")
            except (LoginFailed, LoginLocked) as e:
                return type(e)

    with ThreadPoolExecutor(8) as ex:
        results = list(ex.map(attempt, range(8)))
    assert results.count(LoginFailed) == 5 and results.count(LoginLocked) == 3


def test_token_stored_hashed_and_expired_purged(session):
    import hashlib
    set_password(session, "owner", PW, NOW)
    old = login(session, "owner", PW, NOW)
    token = login(session, "owner", PW, NOW + 8 * 86400)
    rows = session.scalars(select(UserSession)).all()
    assert [r.token for r in rows] == [hashlib.sha256(token.encode()).hexdigest()]
    assert token not in rows[0].token and len(rows[0].token) == 64
    assert user_for_token(session, old, NOW) is None


def test_change_password_detached_user(session_factory):
    with session_factory() as s:
        set_password(s, "owner", PW, NOW)
        token = login(s, "owner", PW, NOW)
        user = user_for_token(s, token, NOW)
    # `user` is detached now (its session closed), as returned by require_user
    with session_factory() as s:
        change_password(s, user, PW, "new-password-123", NOW, token)
    with session_factory() as s:
        assert login(s, "owner", "new-password-123", NOW)
        with pytest.raises(LoginFailed):
            login(s, "owner", PW, NOW)


def test_logout_deletes_session(session):
    set_password(session, "owner", PW, NOW)
    token = login(session, "owner", PW, NOW)
    logout(session, token)
    assert user_for_token(session, token, NOW) is None


def test_change_password_revokes_other_sessions(session):
    set_password(session, "owner", PW, NOW)
    t1 = login(session, "owner", PW, NOW)
    t2 = login(session, "owner", PW, NOW)
    user = user_for_token(session, t1, NOW)
    with pytest.raises(LoginFailed):
        change_password(session, user, "wrong-old-password", "new-password-123", NOW, t1)
    with pytest.raises(ValueError):
        change_password(session, user, PW, "short", NOW, t1)
    change_password(session, user, PW, "new-password-123", NOW, t1)
    assert user_for_token(session, t1, NOW) is not None
    assert user_for_token(session, t2, NOW) is None
    assert session.query(UserSession).count() == 1
    assert verify_password("new-password-123", user.password_hash)


@pytest.fixture
def client():
    # sync endpoints run in a threadpool, so the shared SQLite connection must allow it
    engine = make_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    init_db(engine, NOW)
    session_factory = make_session_factory(engine)
    app = FastAPI()
    app.state.session_factory = session_factory

    @app.get("/api/me")
    def me(user=Depends(require_user)):
        return {"user": user.username}

    @app.get("/")
    def page(user=Depends(require_user)):
        return HTMLResponse("ok")

    @app.post("/api/act", dependencies=[Depends(require_user), Depends(check_origin)])
    def act():
        return {"done": True}

    @app.post("/api/login")
    def do_login(body: dict, dep=Depends(check_origin)):
        with session_factory() as s:
            token = login(s, body["username"], body["password"], NOW_REAL())
        resp = JSONResponse({"ok": True})
        auth.set_session_cookie(resp, token, secure=False)
        return resp

    with session_factory() as s:
        set_password(s, "owner", PW, 0)
    return TestClient(app, base_url="http://testserver", follow_redirects=False)


def NOW_REAL():
    import time
    return int(time.time())


def _login(client):
    r = client.post("/api/login", json={"username": "owner", "password": PW},
                    headers={"Origin": "http://testserver"})
    assert r.status_code == 200
    return r


def test_requires_session(client):
    assert client.get("/api/me").status_code == 401
    r = client.get("/")
    assert r.status_code == 303 and r.headers["location"] == "/login"
    client.cookies.set(COOKIE_NAME, "forged")
    assert client.get("/api/me").status_code == 401
    client.cookies.clear()
    r = _login(client)
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=lax" in cookie and "secure" not in cookie
    assert client.get("/api/me").json() == {"user": "owner"}
    assert client.get("/").status_code == 200


def test_post_rejects_foreign_origin(client):
    _login(client)
    ok = {"Origin": "http://testserver"}
    assert client.post("/api/act", headers=ok).status_code == 200
    assert client.post("/api/act", headers={"Origin": "http://evil.example"}).status_code == 403
    assert client.post("/api/act", headers={"Origin": "null"}).status_code == 403
    assert client.post("/api/act", headers={"Origin": "http://testserver:8080"}).status_code == 403
    # Referer fallback when Origin is absent
    assert client.post("/api/act", headers={"Referer": "http://testserver/settings"}).status_code == 200
    assert client.post("/api/act", headers={"Referer": "http://evil.example/x"}).status_code == 403
    # neither header -> reject
    assert client.post("/api/act").status_code == 403
    # safe methods are not checked
    assert client.get("/api/me").status_code == 200


def test_cookie_secure_flag():
    from fastapi import Response
    r = Response()
    auth.set_session_cookie(r, "t", secure=True)
    assert "secure" in r.headers["set-cookie"].lower()


def test_cli_set_password(monkeypatch, tmp_path, capsys):
    from bot import cli
    url = f"sqlite:///{tmp_path}/cli.db"
    monkeypatch.setattr(cli, "get_env", lambda: type("E", (), {"database_url": url})())
    monkeypatch.setattr(cli, "require_mysql", lambda u: u)  # tes memakai SQLite sementara
    pws = iter([PW, PW])
    monkeypatch.setattr(cli.getpass, "getpass", lambda prompt="": next(pws))
    assert cli.main(["set-password", "--username", "owner"]) == 0
    pws = iter([PW, "different-password"])
    assert cli.main(["set-password", "--username", "owner"]) == 1
    e = make_engine(url)
    with make_session_factory(e)() as s:
        assert login(s, "owner", PW, NOW_REAL())
    e.dispose()


def test_cookie_is_secure_unless_switched_off():
    from bot.config import Env
    assert Env(_env_file=None).cookie_secure is True
