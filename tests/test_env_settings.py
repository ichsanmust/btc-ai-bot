import json

import pytest
from sqlalchemy import insert
from sqlalchemy.exc import OperationalError

from bot import env_settings as es
from bot.config import Env
from bot.db import Base, make_engine, make_session_factory
from bot.models import Setting
from bot.settings_store import load_settings

TOKEN = "123456:ABC-def_GHIjkl"


def env(**kw):
    return Env(_env_file=None, **kw)


def test_env_copied_once_then_database_wins(session):
    es.init_from_env(session, env(taker_fee_pct=0.05, telegram_bot_token=TOKEN, telegram_chat_id="-1001"))
    assert es.stored(session)["taker_fee_pct"] == 0.05 and es.stored(session)["telegram_bot_token"] == TOKEN
    es.save(session, es.validate({"taker_fee_pct": 0.08}))
    e = env(taker_fee_pct=0.01)  # .env berubah atau barisnya dihapus: tidak berpengaruh lagi
    es.init_from_env(session, e)
    assert e.taker_fee_pct == 0.08 and e.telegram_bot_token == TOKEN and e.telegram_chat_id == "-1001"


def test_empty_env_values_not_stored_and_can_be_filled_later(session):
    es.init_from_env(session, env())
    assert "telegram_bot_token" not in es.stored(session)
    e = env(telegram_bot_token=TOKEN)
    es.init_from_env(session, e)
    assert es.stored(session)["telegram_bot_token"] == TOKEN


def test_invalid_env_value_kept_but_not_stored_and_not_logged(session, caplog):
    e = env(telegram_bot_token="RAHASIA salah", slippage_pct=9)
    es.init_from_env(session, e)
    assert e.slippage_pct == 9 and e.telegram_bot_token == "RAHASIA salah"
    assert not {"slippage_pct", "telegram_bot_token"} & set(es.stored(session))
    assert "slippage_pct" in caplog.text and "RAHASIA" not in caplog.text


@pytest.mark.parametrize("key,bad", [
    ("taker_fee_pct", -0.1), ("taker_fee_pct", True), ("slippage_pct", "0.02"), ("maker_fee_pct", float("nan")),
    ("mmr_fallback", 0), ("liq_buffer_pct", 6), ("mexc_base_url", "http://contract.mexc.fm"),
    ("binance_base_url", "http://api.binance.com"), ("binance_base_url", None), ("mexc_base_url", "https://"), ("mexc_base_url", "https://user:pw@contract.mexc.fm"),
    ("mexc_ws_url", "https://contract.mexc.fm/edge"), ("mexc_ws_url", "wss://contract.mexc.fm:abc/edge"),
    ("telegram_bot_token", "SALAH-RAHASIA"), ("telegram_bot_token", ""), ("telegram_chat_id", "a b"),
    ("telegram_chat_id", 5)])
def test_validation_names_the_field_never_the_secret(key, bad):
    with pytest.raises(ValueError, match=f"^{key}: ") as e:
        es.validate({key: bad})
    assert "RAHASIA" not in str(e.value)


def test_urls_and_ids_are_trimmed():
    assert es.validate({"mexc_base_url": " https://contract.mexc.fm/ ", "telegram_chat_id": " -100123 "}) == \
        {"mexc_base_url": "https://contract.mexc.fm", "telegram_chat_id": "-100123"}


def test_public_never_contains_secrets(session):
    e = env(telegram_bot_token=TOKEN, telegram_chat_id="-1001234")
    es.init_from_env(session, e)
    out = es.public(session, e)
    assert out["telegram_bot_token_set"] is True and out["telegram_chat_id_set"] is True
    assert TOKEN not in json.dumps(out) and "1001234" not in json.dumps(out)
    assert out["mexc_base_url"] == "https://contract.mexc.com" and out["mmr_fallback"] == 0.004


def test_other_settings_ignore_these_rows(session):
    es.init_from_env(session, env())
    assert session.get(Setting, "taker_fee_pct") is not None
    assert not hasattr(load_settings(session), "taker_fee_pct")


def test_database_errors_hide_the_token():
    engine = make_engine("sqlite://")  # tabel settings tidak ada, jadi INSERT gagal
    with pytest.raises(OperationalError) as e, make_session_factory(engine)() as s:
        s.execute(insert(Setting).values(key="telegram_bot_token", value=TOKEN))
    assert TOKEN not in str(e.value)


def test_replay_reads_only_trading_values_from_the_bot_database(tmp_path):
    url = f"sqlite:///{tmp_path}/bot.db"
    engine = make_engine(url)
    Base.metadata.create_all(engine)
    with make_session_factory(engine)() as s:
        es.save(s, es.validate({"taker_fee_pct": 0.08, "mmr_fallback": 0.005, "telegram_bot_token": TOKEN}))
    before = env(database_url=url, slippage_pct=0.03)
    e = es.with_trading_from_db(before)
    assert (e.taker_fee_pct, e.mmr_fallback, e.slippage_pct) == (0.08, 0.005, 0.03)  # belum tersimpan = tetap
    assert e.telegram_bot_token == "" and before.taker_fee_pct == 0.02


def test_cleared_secret_stays_empty_even_if_env_still_has_it(session):
    es.init_from_env(session, env(telegram_bot_token=TOKEN, telegram_chat_id="-1001"))
    es.save(session, es.validate({"telegram_bot_token": None}))
    e = env(telegram_bot_token=TOKEN)
    es.init_from_env(session, e)
    assert e.telegram_bot_token == "" and e.telegram_chat_id == "-1001"
    out = es.public(session, e)
    assert out["telegram_bot_token_set"] is False and out["telegram_chat_id_set"] is True


def test_only_secrets_can_be_cleared():
    for key in ("taker_fee_pct", "mexc_base_url"):
        with pytest.raises(ValueError, match=f"^{key}: "):
            es.validate({key: None})
