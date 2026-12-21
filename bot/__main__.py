"""python -m bot: migrate, assemble the components, serve the web app (one worker) with the BotRunner."""
import logging

import uvicorn
from fastapi import FastAPI
from sqlalchemy.orm import Session

from bot.ai.agents import EntryAgent, PositionManager
from bot.ai.llm import LLMClient
from bot.broker import FeeConfig, PaperBroker
from bot.config import Env, get_env
from bot.db import make_engine, make_session_factory, run_migrations
from bot.engine.ai_runner import AIRunner
from bot.engine.runner import BotRunner, LiveMarketView
from bot.engine.t1_baseline import T1L_ACCOUNT, T1Baseline
from bot.events import EventHub
from bot.market.feed import MarketFeed
from bot.models import User
from bot.notifier import Notifier
from bot.settings_store import load_settings
from bot.web.app import create_app

log = logging.getLogger("bot")


def startup_warnings(env: Env, s: Session) -> list[str]:
    """Configuration gaps worth a log line at startup. Names settings only, never their values."""
    out = []
    if s.query(User).count() == 0:
        out.append("belum ada user login: jalankan python -m bot.cli set-password --username <nama>")
    if not env.nanogpt_api_key:
        out.append("NANOGPT_API_KEY kosong: panggilan AI akan gagal")
    if not (load_settings(s).llm_model or env.llm_model):
        out.append("LLM_MODEL kosong (env dan Setting): panggilan AI akan gagal")
    return out


def build_app(env: Env) -> FastAPI:
    run_migrations(env.database_url)
    sf = make_session_factory(make_engine(env.database_url))
    with sf() as s:
        for msg in startup_warnings(env, s):
            log.warning(msg)
    hub = EventHub()
    feed = MarketFeed(env.mexc_base_url)
    fees = FeeConfig(env.taker_fee_pct, env.maker_fee_pct, env.slippage_pct)
    ai_broker, t1_broker = PaperBroker("AI", sf, fees), PaperBroker("T1", sf, fees)
    t1l_broker = PaperBroker(T1L_ACCOUNT, sf, fees)
    notifier = Notifier(env.telegram_bot_token, env.telegram_chat_id)
    market = LiveMarketView(feed, sf)
    llm = LLMClient(env.llm_base_url, env.nanogpt_api_key)
    ai = AIRunner(sf, ai_broker, EntryAgent(llm, sf), PositionManager(llm, sf), notifier, hub, market, env)
    t1 = T1Baseline(sf, t1_broker, notifier, hub, lambda: market.mmr, env)
    t1l = T1Baseline(sf, t1l_broker, notifier, hub, lambda: market.mmr, env, long_only=True)
    runner = BotRunner(env, sf, feed, market, ai, t1, ai_broker, t1_broker, notifier, hub, t1l, t1l_broker)
    # Cycle pindah ke aplikasi BTC Crypto Trade and Investment: layanan Cycle tidak dibuat di sini, tidak ada sync
    # Binance dan tidak ada alert Telegram Cycle. Kode bot/cycle/ masih ada untuk dibuang nanti.
    return create_app(sf, runner, hub, feed, env)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    env = get_env()
    app = build_app(env)
    uvicorn.run(app, host=env.app_host, port=env.app_port, workers=1, proxy_headers=True,
                forwarded_allow_ips="127.0.0.1")


if __name__ == "__main__":
    main()
