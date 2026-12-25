"""Koneksi LLM yang dikelola di halaman Setting: nama, tipe API, alamat, model, mode berpikir, dan API key
terenkripsi. Satu koneksi aktif dipakai bot; menggantinya berlaku di panggilan AI berikutnya tanpa restart.
API key tidak pernah dikirim balik ke browser."""
from __future__ import annotations

import json
import logging
import re
from urllib.parse import urlsplit

import httpx
from sqlalchemy import func
from sqlalchemy.orm import Session

from bot import secret_box
from bot.ai.llm import AnthropicClient, LLMClient, LLMError, LLMResult
from bot.db import make_engine, make_session_factory
from bot.models import LLMConnection, Setting

log = logging.getLogger(__name__)

KINDS = {"openai": LLMClient, "anthropic": AnthropicClient}
THINKING = ("auto", "on", "off")
ACTIVE_KEY = "llm_connection_id"  # di tabel settings, selalu ditulis bersama `llm_model`
_CHAT_PATH = "/chat/completions"


class NotReady(Exception):
    """Koneksi tidak bisa dipakai: belum ada yang aktif, tidak ditemukan, atau API key tidak terbaca."""


# ---- validasi ------------------------------------------------------------------------------
def _text(data: dict, key: str, limit: int) -> str:
    v = data.get(key)
    if not isinstance(v, str) or not v.strip():
        raise ValueError(f"{key}: wajib diisi")
    v = v.strip()
    if len(v) > limit or not v.isprintable():
        raise ValueError(f"{key}: teks maks {limit} karakter")
    return v


def _url(kind: str, raw: str) -> str:
    """Alamat dasar maupun alamat lengkap diterima; disimpan dalam bentuk yang dipakai kliennya."""
    try:
        u = urlsplit(raw)
        ok = u.scheme == "https" and "." in (u.hostname or "") and not (u.username or u.password or u.query or u.fragment)
        _ = u.port
        httpx.URL(raw)  # menolak host yang tidak bisa dihubungi
    except (ValueError, httpx.InvalidURL):
        ok = False
    if not ok or re.search(r"\s", raw):
        raise ValueError("base_url: harus alamat https://")
    url = raw.rstrip("/")
    if kind == "openai":
        return url if url.endswith(_CHAT_PATH) else url + _CHAT_PATH
    return re.sub(r"/v1(/messages)?$", "", url)  # SDK menambahkan /v1/messages sendiri


def _clean(data: dict) -> dict:
    kind, thinking = data.get("kind"), data.get("thinking")
    if kind not in KINDS:
        raise ValueError("kind: pilih openai atau anthropic")
    if thinking not in THINKING:
        raise ValueError("thinking: pilih auto, on, atau off")
    return {"name": _text(data, "name", 60), "kind": kind, "base_url": _url(kind, _text(data, "base_url", 200)),
            "model": _text(data, "model", 100), "thinking": thinking}


def _clean_key(raw) -> str:
    if raw is None or raw == "":
        return ""
    if not isinstance(raw, str) or not re.fullmatch(r"[\x21-\x7e]{8,500}", raw.strip()):
        raise ValueError("api_key: format tidak dikenali")
    return raw.strip()


# ---- kelola --------------------------------------------------------------------------------
def get(s: Session, conn_id: int) -> LLMConnection:
    c = s.get(LLMConnection, conn_id)
    if c is None:
        raise NotReady("koneksi tidak ditemukan")
    return c


def active_id(s: Session) -> int | None:
    row = s.get(Setting, ACTIVE_KEY)
    return None if row is None else json.loads(row.value)


def _point_to(s: Session, c: LLMConnection) -> None:
    s.merge(Setting(key=ACTIVE_KEY, value=json.dumps(c.id)))
    s.merge(Setting(key="llm_model", value=json.dumps(c.model)))  # model yang dicatat di setiap keputusan AI


def save(s: Session, data: dict, conn_id: int | None = None) -> LLMConnection:
    """Tambah (conn_id None) atau ubah. API key kosong saat mengubah = tetap memakai yang tersimpan."""
    clean, key = _clean(data), _clean_key(data.get("api_key"))
    c = LLMConnection() if conn_id is None else get(s, conn_id)
    same = s.query(LLMConnection).filter(func.lower(LLMConnection.name) == clean["name"].lower()).first()
    if same is not None and same.id != conn_id:
        raise ValueError("name: sudah dipakai koneksi lain")
    if not key:
        if conn_id is None:
            raise ValueError("api_key: wajib diisi")
        if urlsplit(clean["base_url"]).netloc != urlsplit(c.base_url).netloc:
            # key lama tidak boleh ikut terkirim ke server lain
            raise ValueError("api_key: isi ulang karena alamat servernya berubah")
    for k, v in clean.items():
        setattr(c, k, v)
    if key:
        try:
            c.api_key_enc = secret_box.encrypt(key)
        except secret_box.SecretUnreadable as e:
            raise NotReady(f"API key tidak bisa dienkripsi: {e}") from None
    s.add(c)
    s.flush()
    if c.id == active_id(s):
        _point_to(s, c)
    s.commit()
    return c


def activate(s: Session, conn_id: int) -> LLMConnection:
    c = get(s, conn_id)
    client_for(c)  # API key harus terbaca
    _point_to(s, c)
    s.commit()
    return c


def delete(s: Session, conn_id: int) -> None:
    c = get(s, conn_id)
    if c.id == active_id(s):
        raise ValueError("koneksi ini sedang dipakai; aktifkan koneksi lain dulu")
    s.delete(c)
    s.commit()


def _readable(c: LLMConnection) -> bool:
    try:
        secret_box.decrypt(c.api_key_enc)
    except secret_box.SecretUnreadable:
        return False
    return True


def public(s: Session) -> list[dict]:
    now = active_id(s)
    return [{"id": c.id, "name": c.name, "kind": c.kind, "base_url": c.base_url, "model": c.model,
             "thinking": c.thinking, "active": c.id == now, "key_ok": _readable(c)}
            for c in s.query(LLMConnection).order_by(LLMConnection.id)]


# ---- pakai ---------------------------------------------------------------------------------
def client_for(c: LLMConnection):
    try:
        key = secret_box.decrypt(c.api_key_enc)
    except secret_box.SecretUnreadable as e:
        raise NotReady(f"API key koneksi {c.name} tidak terbaca ({e}); isi ulang di Setting") from None
    return KINDS[c.kind](c.base_url, key, thinking=c.thinking)


def find(s: Session, name: str | None = None) -> LLMConnection:
    """Koneksi bernama `name`, atau yang aktif."""
    if name is None:
        cid = active_id(s)
        c = None if cid is None else s.get(LLMConnection, cid)
        if c is None:
            raise NotReady("belum ada koneksi LLM aktif; isi di Setting")
        return c
    c = s.query(LLMConnection).filter(func.lower(LLMConnection.name) == name.lower()).first()
    if c is None:
        raise NotReady(f"koneksi LLM '{name}' tidak ada")
    return c


def open_from_db(database_url: str, name: str | None = None):
    """(koneksi, klien) untuk replay dan skrip; hanya membaca database."""
    engine = make_engine(database_url)
    try:
        with make_session_factory(engine)() as s:
            c = find(s, name)
            return c, client_for(c)
    finally:
        engine.dispose()


class ActiveLLM:
    """LLM bot live: koneksi aktif dibaca dari database di setiap panggilan."""

    def __init__(self, session_factory):
        self.session_factory = session_factory

    async def chat(self, model: str, system: str, user: str) -> LLMResult:
        with self.session_factory() as s:
            try:
                c = find(s)
                client = client_for(c)
            except NotReady as e:
                raise LLMError(str(e)) from None
            if c.model != model:  # diganti tepat di antara dua percobaan; pemicu berikutnya memakai yang baru
                raise LLMError("koneksi LLM baru saja diganti")
        return await client.chat(model, system, user)


def init_from_env(s: Session, env) -> None:
    """Sekali saja: jadikan setelan LLM lama di .env koneksi pertama. Sesudah itu .env tidak dibaca lagi."""
    if active_id(s) is not None or s.query(LLMConnection).first() is not None or not env.nanogpt_api_key:
        return
    row = s.get(Setting, "llm_model")
    model = (json.loads(row.value) if row else "") or env.llm_model
    if not model:
        return
    host = urlsplit(env.llm_base_url).hostname or ""
    label = "NanoGPT" if "nano-gpt" in host else host
    try:
        c = save(s, {"name": f"{label} - {model.rsplit('/', 1)[-1]}"[:60], "kind": "openai", "base_url": env.llm_base_url,
                     "model": model, "thinking": "auto", "api_key": env.nanogpt_api_key})
        activate(s, c.id)
    except (ValueError, NotReady) as e:
        log.warning("setelan LLM di .env tidak bisa dijadikan koneksi: %s", e)
