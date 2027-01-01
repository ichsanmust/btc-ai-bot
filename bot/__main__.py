"""python -m bot: migrate, assemble the components, serve the web app (one worker) with the BotRunner."""
import logging

import uvicorn
from fastapi import FastAPI
from sqlalchemy.orm import Session

from bot import env_settings, llm_connections
from bot.ai.agents import EntryAgent, PlannerAgent, PlannerPositionManager, PositionManager
from bot.broker import FeeConfig, PaperBroker
from bot.config import Env, get_env, require_mysql
from bot.db import make_engine, make_session_factory, run_migrations
from bot.engine.ai_runner import AIRunner
from bot.engine.follow import FollowRunner
from bot.engine.planner import PlannerRunner
from bot.engine.runner import BotRunner, LiveMarketView
from bot.engine.t1_baseline import T1L_ACCOUNT, T1Baseline
from bot.events import EventHub
from bot.market.feed import MarketFeed
from bot.market.flow import BinanceFlow
from bot.models import User
from bot.notifier import QueuedNotifier
from bot.process_log import ProcessLog
from bot.web.app import create_app

log = logging.getLogger("bot")


def startup_warnings(s: Session) -> list[str]:
    """Configuration gaps worth a log line at startup. Names settings only, never their values."""
    out = []
    if s.query(User).count() == 0:
        out.append("belum ada user login: jalankan python -m bot.cli set-password --username <nama>")
    try:
        llm_connections.client_for(llm_connections.find(s))
    except llm_connections.NotReady as e:
        out.append(f"{e}: panggilan AI akan gagal")
    return out


def build_app(env: Env) -> FastAPI:
    run_migrations(env.database_url)
    sf = make_session_factory(make_engine(env.database_url))
    with sf() as s:
        env_settings.init_from_env(s, env)  # sebelum komponen dibuat: semuanya membaca `env`
        llm_connections.init_from_env(s, env)
        for msg in startup_warnings(s):
            log.warning(msg)
    hub = EventHub()
    trace = ProcessLog(hub)
    feed = MarketFeed(env.mexc_base_url)
    fees = FeeConfig(env.taker_fee_pct, env.maker_fee_pct, env.slippage_pct)
    ai_broker, t1_broker = PaperBroker("AI", sf, fees), PaperBroker("T1", sf, fees)
    t1l_broker = PaperBroker(T1L_ACCOUNT, sf, fees)
    notifier = QueuedNotifier(env.telegram_bot_token, env.telegram_chat_id)
    market = LiveMarketView(feed, sf, BinanceFlow(base=lambda: env.binance_base_url))
    llm = llm_connections.ActiveLLM(sf)
    ai = AIRunner(sf, ai_broker, EntryAgent(llm, sf), PositionManager(llm, sf), notifier, hub, market, env,
                  trace)
    planner_broker = PaperBroker(PlannerRunner.account, sf, fees)
    planner = PlannerRunner(sf, planner_broker, PlannerAgent(llm, sf), PlannerPositionManager(llm, sf), notifier, hub,
                            market, env, trace)
    follow_broker = PaperBroker(FollowRunner.account, sf, fees)
    follow = FollowRunner(sf, follow_broker, notifier, hub, market, env, trace, planner)
    t1 = T1Baseline(sf, t1_broker, notifier, hub, lambda: market.mmr, env)
    t1l = T1Baseline(sf, t1l_broker, notifier, hub, lambda: market.mmr, env, long_only=True)
    runner = BotRunner(env, sf, feed, market, ai, t1, ai_broker, t1_broker, notifier, hub, t1l, t1l_broker,
                       trace, planner, planner_broker, follow, follow_broker)
    return create_app(sf, runner, hub, feed, env)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    env = get_env()
    require_mysql(env.database_url)
    app = build_app(env)
    uvicorn.run(app, host=env.app_host, port=env.app_port, workers=1, proxy_headers=True,
                forwarded_allow_ips="127.0.0.1")


if __name__ == "__main__":
    main()
