"""Enkripsi API key untuk disimpan di database. Kunci enkripsinya file terpisah (data/llm.key, chmod 600, tidak
masuk git), jadi salinan database saja tidak cukup untuk membaca API key. File itu dibuat saat pertama dipakai;
kalau hilang, API key yang tersimpan tidak bisa dibuka lagi dan harus diisi ulang di Setting."""
from __future__ import annotations

import os
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

KEY_FILE = Path(__file__).resolve().parent.parent / "data" / "llm.key"


class SecretUnreadable(Exception):
    pass


def _new_key() -> bytes:
    """Ditulis lengkap ke file sementara dulu, jadi data/llm.key tidak pernah setengah jadi."""
    key = Fernet.generate_key()
    tmp = KEY_FILE.with_name(f"{KEY_FILE.name}.{os.getpid()}.tmp")
    try:
        KEY_FILE.parent.mkdir(parents=True, exist_ok=True)
        with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as f:
            f.write(key + b"\n")
        try:
            os.link(tmp, KEY_FILE)  # gagal bila sudah ada: kunci lama tidak pernah tertimpa
        finally:
            os.unlink(tmp)
    except OSError as e:
        raise SecretUnreadable(f"file kunci enkripsi data/llm.key tidak bisa dibuat: {type(e).__name__}") from None
    return key


def _fernet(create: bool) -> Fernet:
    try:
        key = KEY_FILE.read_bytes().strip()
    except FileNotFoundError:
        if not create:
            raise SecretUnreadable("file kunci enkripsi data/llm.key tidak ada") from None
        key = _new_key()
    except OSError as e:
        raise SecretUnreadable(f"file kunci enkripsi data/llm.key tidak bisa dibaca: {type(e).__name__}") from None
    try:
        return Fernet(key)
    except ValueError:
        raise SecretUnreadable("file kunci enkripsi data/llm.key rusak; hapus file itu dulu") from None


def encrypt(text: str) -> str:
    return _fernet(create=True).encrypt(text.encode()).decode()


def decrypt(token: str) -> str:
    try:
        return _fernet(create=False).decrypt(token.encode()).decode()
    except InvalidToken:
        raise SecretUnreadable("dienkripsi dengan kunci lain") from None
