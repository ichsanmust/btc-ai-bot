"""FastAPI app: pages (behind login), /static, REST API and /ws; the lifespan runs the BotRunner."""
from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

from anyio import to_thread
from fastapi import Depends, FastAPI
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from starlette.datastructures import MutableHeaders

from bot.auth import LoginLimiter, require_user
from bot.web import api, ws

WEB_THREADS = 5  # endpoint `def` yang jalan bersamaan
STATIC = Path(__file__).resolve().parent / "static"
PAGES = {"/": "index", "/audit": "audit", "/performance": "performance", "/settings": "settings", "/process": "process"}


class _Static(StaticFiles):
    """Browser selalu bertanya ulang (304 bila sama), supaya JS lama dan baru tidak tercampur sesudah deploy. Kecuali
    pustaka yang alamatnya memuat nomor versi (`vendor/...?v=170`): isinya tidak pernah berubah, jadi disimpan."""

    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        kept = path.startswith("vendor/") and scope.get("query_string", b"").startswith(b"v=") and response.status_code in (200, 304)
        response.headers["Cache-Control"] = "public, max-age=31536000, immutable" if kept else "no-cache"
        return response


CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
       "connect-src 'self'; object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'")
SECURITY_HEADERS = {"Content-Security-Policy": CSP, "X-Frame-Options": "DENY", "X-Content-Type-Options": "nosniff",
                    "Referrer-Policy": "same-origin"}
HSTS = "max-age=15552000"  # 180 hari, hanya saat dibuka lewat HTTPS (cookie_secure)


class _SecurityHeaders:
    def __init__(self, app, env):
        self.app = app
        self.env = env

    async def __call__(self, scope, receive, send):
        async def with_headers(message):
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                for name, value in SECURITY_HEADERS.items():
                    headers[name] = value
                if getattr(self.env, "cookie_secure", False):
                    headers["Strict-Transport-Security"] = HSTS
            await send(message)

        await self.app(scope, receive, with_headers if scope["type"] == "http" else send)


def _page(name: str):
    path = STATIC / f"{name}.html"
    if path.is_file():
        return FileResponse(path)
    return HTMLResponse(f"<!DOCTYPE html><title>BTC AI Bot</title><p>{name}</p>")  # until the pages exist


def _page_route(name: str):
    async def page():
        return _page(name)
    return page


def create_app(session_factory, runner, hub, feed, env) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        # halaman web tidak boleh memakai semua koneksi database (15): pemrosesan harga akan ikut menunggu
        to_thread.current_default_thread_limiter().total_tokens = WEB_THREADS
        if runner is not None:
            await runner.start()
        try:
            yield
        finally:
            if runner is not None:
                await runner.stop()

    app = FastAPI(title="BTC AI Bot", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(_SecurityHeaders, env=env)
    app.state.session_factory = session_factory
    app.state.runner = runner
    app.state.hub = hub
    app.state.feed = feed
    app.state.env = env
    app.state.candle_cache = {}
    app.state.login_limiter = LoginLimiter()
    app.state.diag_last = {}  # connection-test cooldowns (Setting page)

    for route, name in PAGES.items():
        app.add_api_route(route, _page_route(name), methods=["GET"], include_in_schema=False,
                          dependencies=[Depends(require_user)])
    app.add_api_route("/login", _page_route("login"), methods=["GET"], include_in_schema=False)
    app.mount("/static", _Static(directory=STATIC, check_dir=False), name="static")
    app.include_router(api.router)
    app.include_router(ws.router)
    return app
