from sqlalchemy import Boolean, Float, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from bot.db import Base


class Setting(Base):
    __tablename__ = "settings"
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(Text)


class BotState(Base):
    __tablename__ = "bot_state"
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(Text)


class PaperPeriod(Base):
    __tablename__ = "paper_periods"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    started_ts: Mapped[int] = mapped_column(Integer)


class Account(Base):
    __tablename__ = "accounts"
    name: Mapped[str] = mapped_column(String(16), primary_key=True)
    balance: Mapped[float] = mapped_column(Float)


class Trade(Base):
    __tablename__ = "trades"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    period_id: Mapped[int] = mapped_column(Integer, index=True)
    account: Mapped[str] = mapped_column(String(16), index=True)
    category: Mapped[str] = mapped_column(String(16))  # FIRST|REENTRY|FLIP|T1
    side: Mapped[str] = mapped_column(String(8))  # LONG|SHORT
    order_type: Mapped[str] = mapped_column(String(8))  # MARKET|LIMIT
    status: Mapped[str] = mapped_column(String(12), index=True)  # PENDING|OPEN|CLOSED|CANCELLED|EXPIRED
    entry_price: Mapped[float] = mapped_column(Float)
    fill_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    sl_initial: Mapped[float] = mapped_column(Float)
    sl_current: Mapped[float] = mapped_column(Float)
    tp_initial: Mapped[float] = mapped_column(Float)
    tp: Mapped[float | None] = mapped_column(Float, nullable=True)
    trail_active: Mapped[bool] = mapped_column(Boolean, default=False)
    trail_best: Mapped[float | None] = mapped_column(Float, nullable=True)
    qty: Mapped[float] = mapped_column(Float)
    qty_open: Mapped[float] = mapped_column(Float)
    leverage: Mapped[int] = mapped_column(Integer)
    liq_price: Mapped[float] = mapped_column(Float)
    risk_usdt: Mapped[float] = mapped_column(Float)
    max_hold_hours: Mapped[int] = mapped_column(Integer)
    created_ts: Mapped[int] = mapped_column(Integer)
    expires_ts: Mapped[int | None] = mapped_column(Integer, nullable=True)
    filled_ts: Mapped[int | None] = mapped_column(Integer, nullable=True)
    deadline_ts: Mapped[int | None] = mapped_column(Integer, nullable=True)
    closed_ts: Mapped[int | None] = mapped_column(Integer, nullable=True)
    exit_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    exit_reason: Mapped[str | None] = mapped_column(String(32), nullable=True)
    fees_usdt: Mapped[float] = mapped_column(Float, default=0.0)
    funding_usdt: Mapped[float] = mapped_column(Float, default=0.0)
    realized_pnl_usdt: Mapped[float] = mapped_column(Float, default=0.0)
    r_multiple: Mapped[float | None] = mapped_column(Float, nullable=True)
    partial_done: Mapped[bool] = mapped_column(Boolean, default=False)
    ai_reason: Mapped[str] = mapped_column(Text, default="")
    entry_decision_id: Mapped[int | None] = mapped_column(Integer, nullable=True)


class TradeEvent(Base):
    __tablename__ = "trade_events"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    trade_id: Mapped[int] = mapped_column(Integer, index=True)
    ts: Mapped[int] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(String(32))
    actor: Mapped[str] = mapped_column(String(32))
    price: Mapped[float | None] = mapped_column(Float, nullable=True)
    detail: Mapped[str] = mapped_column(Text, default="{}")
    decision_id: Mapped[int | None] = mapped_column(Integer, nullable=True)


class AIDecision(Base):
    __tablename__ = "ai_decisions"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    ts: Mapped[int] = mapped_column(Integer, index=True)
    role: Mapped[str] = mapped_column(String(12))  # ENTRY|REENTRY|MANAGE
    agent: Mapped[str] = mapped_column(String(32))  # Entry Agent|Position Manager
    trigger: Mapped[str] = mapped_column(String(64))
    model: Mapped[str] = mapped_column(String(100))
    prompt: Mapped[str] = mapped_column(Text)
    raw_response: Mapped[str] = mapped_column(Text)
    parsed: Mapped[str | None] = mapped_column(Text, nullable=True)
    action: Mapped[str] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(12))  # ACCEPTED|REJECTED|FAILED|NO_ACTION
    guard_reason: Mapped[str | None] = mapped_column(String(255), nullable=True)
    prompt_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    completion_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    trade_id: Mapped[int | None] = mapped_column(Integer, nullable=True)


class Counterfactual(Base):
    __tablename__ = "counterfactuals"
    trade_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    first_action: Mapped[str] = mapped_column(String(32))
    first_action_ts: Mapped[int] = mapped_column(Integer)
    actual_r: Mapped[float | None] = mapped_column(Float, nullable=True)
    hold_r: Mapped[float | None] = mapped_column(Float, nullable=True)
    resolved: Mapped[bool] = mapped_column(Boolean, default=False)


class EquitySnapshot(Base):
    __tablename__ = "equity_snapshots"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    ts: Mapped[int] = mapped_column(Integer, index=True)
    account: Mapped[str] = mapped_column(String(16))
    balance: Mapped[float] = mapped_column(Float)
    unrealized: Mapped[float] = mapped_column(Float, default=0.0)


class OISnapshot(Base):
    __tablename__ = "oi_snapshots"
    ts: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    hold_vol: Mapped[float] = mapped_column(Float)
    price: Mapped[float] = mapped_column(Float)


class User(Base):
    __tablename__ = "users"
    __table_args__ = (UniqueConstraint("username"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    username: Mapped[str] = mapped_column(String(64))
    password_hash: Mapped[str] = mapped_column(String(255))
    failed_count: Mapped[int] = mapped_column(Integer, default=0)
    locked_until: Mapped[int | None] = mapped_column(Integer, nullable=True)


class UserSession(Base):
    __tablename__ = "user_sessions"
    token: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, index=True)
    created_ts: Mapped[int] = mapped_column(Integer)
    expires_ts: Mapped[int] = mapped_column(Integer)
