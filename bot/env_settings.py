"""Setting yang asalnya dari .env dan sekarang disimpan di tabel settings: biaya simulasi, buffer likuidasi,
Telegram, alamat MEXC, dan alamat Binance. Saat start, nilai .env disalin sekali ke database; sesudah itu database yang dipakai.
Token dan chat ID Telegram tidak pernah dikirim balik ke browser atau ditulis di pesan error."""
from __future__ import annotations

import json
import logging
import math
import re
from urllib.parse import urlsplit

from sqlalchemy.orm import Session

from bot.db import make_engine, make_session_factory
from bot.models import Setting

log = logging.getLogger(__name__)

RANGES = {
    "taker_fee_pct": (0, 1),
    "maker_fee_pct": (0, 1),
    "slippage_pct": (0, 1),
    "liq_buffer_pct": (0, 5),
    "mmr_fallback": (0.0001, 0.1),
}
SCHEMES = {"mexc_base_url": "https", "mexc_ws_url": "wss", "binance_base_url": "https"}
SECRETS = {"telegram_bot_token": r"\d+:[\w-]{10,}", "telegram_chat_id": r"-?\d+|@\w+"}
RESTART = {"mexc_base_url", "mexc_ws_url", "mmr_fallback"}  # dibaca sekali saat bot start
KEYS = (*RANGES, *SCHEMES, *SECRETS)
URL_MAX = 200


def _clean(key: str, value):
    if key in RANGES:
        lo, hi = RANGES[key]
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise ValueError(f"{key}: harus angka")
        if not lo <= value <= hi:
            raise ValueError(f"{key}: di luar rentang {lo}-{hi}")
        return float(value)
    if value is None and key in SECRETS:
        return ""  # hapus; tersimpan sebagai teks kosong supaya nilai .env lama tidak disalin lagi
    if not isinstance(value, str):
        raise ValueError(f"{key}: harus teks")
    value = value.strip()
    if key in SECRETS:
        if not re.fullmatch(SECRETS[key], value, re.ASCII):
            raise ValueError(f"{key}: format tidak dikenali")
        return value
    scheme = SCHEMES[key]
    try:
        u = urlsplit(value)
        ok = u.scheme == scheme and "." in (u.hostname or "") and not (u.username or u.query or u.fragment)
        _ = u.port
    except ValueError:
        ok = False
    if not ok or len(value) > URL_MAX or not re.fullmatch(r"[!-~]+", value):  # karakter tak terlihat bisa ikut saat menempel
        raise ValueError(f"{key}: harus alamat {scheme}://")
    return value.rstrip("/")


def validate(changes: dict) -> dict:
    return {k: _clean(k, v) for k, v in changes.items()}


def save(session: Session, clean: dict) -> None:
    """Simpan hasil `validate`."""
    for key, value in clean.items():
        session.merge(Setting(key=key, value=json.dumps(value)))
    session.commit()


def stored(session: Session) -> dict:
    return {r.key: json.loads(r.value) for r in session.query(Setting).filter(Setting.key.in_(KEYS))}


def init_from_env(session: Session, env) -> None:
    """Salin nilai .env yang belum ada di database, lalu isi `env` dengan nilai yang berlaku."""
    have = stored(session)
    new = {}
    for key in KEYS:
        value = getattr(env, key)
        if key in have or value == "":
            continue
        try:
            new[key] = _clean(key, value)
        except ValueError as e:
            log.warning("nilai .env tidak disalin ke Setting, tetap dipakai dari .env: %s", e)
    save(session, new)
    for key, value in (have | new).items():
        setattr(env, key, value)


def with_trading_from_db(env):
    """Salinan `env` dengan biaya, buffer likuidasi, dan MMR dari database bot (untuk replay; hanya membaca)."""
    engine = make_engine(env.database_url)
    try:
        with make_session_factory(engine)() as s:
            return env.model_copy(update={k: v for k, v in stored(s).items() if k in RANGES})
    finally:
        engine.dispose()


def public(session: Session, env) -> dict:
    """Nilai untuk halaman Setting. Rahasia hanya ditandai terisi atau belum."""
    values = {k: getattr(env, k) for k in KEYS} | stored(session)
    return {(f"{k}_set" if k in SECRETS else k): (bool(v) if k in SECRETS else v) for k, v in values.items()}
