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


def _fernet(create: bool) -> Fernet:
    try:
        key = KEY_FILE.read_bytes().strip()
    except FileNotFoundError:
        if not create:
            raise SecretUnreadable("file kunci enkripsi tidak ada") from None
        KEY_FILE.parent.mkdir(parents=True, exist_ok=True)
        key = Fernet.generate_key()
        fd = os.open(KEY_FILE, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(key + b"\n")
    try:
        return Fernet(key)
    except ValueError:
        raise SecretUnreadable("file kunci enkripsi rusak") from None


def encrypt(text: str) -> str:
    return _fernet(create=True).encrypt(text.encode()).decode()


def decrypt(token: str) -> str:
    try:
        return _fernet(create=False).decrypt(token.encode()).decode()
    except InvalidToken:
        raise SecretUnreadable("dienkripsi dengan kunci lain") from None
