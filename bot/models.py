from sqlalchemy import BigInteger, Boolean, Double, Integer, String, Text, UniqueConstraint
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
    started_ts: Mapped[int] = mapped_column(BigInteger)


class Account(Base):
    __tablename__ = "accounts"
    name: Mapped[str] = mapped_column(String(16), primary_key=True)
    balance: Mapped[float] = mapped_column(Double)


class Trade(Base):
    __tablename__ = "trades"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    period_id: Mapped[int] = mapped_column(Integer, index=True)
    account: Mapped[str] = mapped_column(String(16), index=True)
    category: Mapped[str] = mapped_column(String(16))  # FIRST|REENTRY|FLIP|T1|T1L
    side: Mapped[str] = mapped_column(String(8))  # LONG|SHORT
    order_type: Mapped[str] = mapped_column(String(8))  # MARKET|LIMIT
    status: Mapped[str] = mapped_column(String(12), index=True)  # PENDING|OPEN|CLOSED|CANCELLED|EXPIRED
    entry_price: Mapped[float] = mapped_column(Double)
    fill_price: Mapped[float | None] = mapped_column(Double, nullable=True)
    sl_initial: Mapped[float] = mapped_column(Double)
    sl_current: Mapped[float] = mapped_column(Double)
    tp_initial: Mapped[float] = mapped_column(Double)
    tp: Mapped[float | None] = mapped_column(Double, nullable=True)
    trail_active: Mapped[bool] = mapped_column(Boolean, default=False)
    trail_best: Mapped[float | None] = mapped_column(Double, nullable=True)
    qty: Mapped[float] = mapped_column(Double)
    qty_open: Mapped[float] = mapped_column(Double)
    leverage: Mapped[int] = mapped_column(Integer)
    liq_price: Mapped[float] = mapped_column(Double)
    risk_usdt: Mapped[float] = mapped_column(Double)
    max_hold_hours: Mapped[int] = mapped_column(Integer)
    created_ts: Mapped[int] = mapped_column(BigInteger)
    expires_ts: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    filled_ts: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    deadline_ts: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    closed_ts: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    exit_price: Mapped[float | None] = mapped_column(Double, nullable=True)
    exit_reason: Mapped[str | None] = mapped_column(String(32), nullable=True)
    fees_usdt: Mapped[float] = mapped_column(Double, default=0.0)
    funding_usdt: Mapped[float] = mapped_column(Double, default=0.0)
    realized_pnl_usdt: Mapped[float] = mapped_column(Double, default=0.0)
    r_multiple: Mapped[float | None] = mapped_column(Double, nullable=True)
    partial_done: Mapped[bool] = mapped_column(Boolean, default=False)
    ai_reason: Mapped[str] = mapped_column(Text, default="")
    entry_decision_id: Mapped[int | None] = mapped_column(Integer, nullable=True)


class TradeEvent(Base):
    __tablename__ = "trade_events"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    trade_id: Mapped[int] = mapped_column(Integer, index=True)
    ts: Mapped[int] = mapped_column(BigInteger)
    kind: Mapped[str] = mapped_column(String(32))
    actor: Mapped[str] = mapped_column(String(32))
    price: Mapped[float | None] = mapped_column(Double, nullable=True)
    detail: Mapped[str] = mapped_column(Text, default="{}")
    decision_id: Mapped[int | None] = mapped_column(Integer, nullable=True)


class AIDecision(Base):
    __tablename__ = "ai_decisions"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    ts: Mapped[int] = mapped_column(BigInteger, index=True)
    role: Mapped[str] = mapped_column(String(12))  # ENTRY|REENTRY|MANAGE
    agent: Mapped[str] = mapped_column(String(32))  # Entry Agent|Position Manager
    trigger: Mapped[str] = mapped_column(String(64))
    model: Mapped[str] = mapped_column(String(100))
    prompt: Mapped[str] = mapped_column(Text)
    raw_response: Mapped[str] = mapped_column(Text)
    parsed: Mapped[str | None] = mapped_column(Text, nullable=True)
    action: Mapped[str] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(12))  # PENDING|ACCEPTED|REJECTED|FAILED|NO_ACTION
    guard_reason: Mapped[str | None] = mapped_column(String(255), nullable=True)
    guard_detail: Mapped[str | None] = mapped_column(Text, nullable=True)  # JSON: numbers behind guard_reason
    prompt_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    completion_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    trade_id: Mapped[int | None] = mapped_column(Integer, nullable=True)


class Counterfactual(Base):
    __tablename__ = "counterfactuals"
    trade_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    first_action: Mapped[str] = mapped_column(String(32))
    first_action_ts: Mapped[int] = mapped_column(BigInteger)
    actual_r: Mapped[float | None] = mapped_column(Double, nullable=True)
    hold_r: Mapped[float | None] = mapped_column(Double, nullable=True)
    resolved: Mapped[bool] = mapped_column(Boolean, default=False)


class EquitySnapshot(Base):
    __tablename__ = "equity_snapshots"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    ts: Mapped[int] = mapped_column(BigInteger, index=True)
    account: Mapped[str] = mapped_column(String(16))
    balance: Mapped[float] = mapped_column(Double)
    unrealized: Mapped[float] = mapped_column(Double, default=0.0)


class OISnapshot(Base):
    __tablename__ = "oi_snapshots"
    ts: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    hold_vol: Mapped[float] = mapped_column(Double)
    price: Mapped[float] = mapped_column(Double)


class User(Base):
    __tablename__ = "users"
    __table_args__ = (UniqueConstraint("username"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    username: Mapped[str] = mapped_column(String(64))
    password_hash: Mapped[str] = mapped_column(String(255))
    failed_count: Mapped[int] = mapped_column(Integer, default=0)
    locked_until: Mapped[int | None] = mapped_column(BigInteger, nullable=True)


class UserSession(Base):
    __tablename__ = "user_sessions"
    token: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, index=True)
    created_ts: Mapped[int] = mapped_column(BigInteger)
    expires_ts: Mapped[int] = mapped_column(BigInteger)


class MarketCandle(Base):
    """Tabel lama halaman Cycle (dihapus 2026-12-22). Tidak dibaca atau ditulis; model dipertahankan supaya
    tabel dan datanya tidak ikut terhapus oleh migrasi."""
    __tablename__ = "market_candles"
    interval: Mapped[str] = mapped_column(String(4), primary_key=True)  # 1w|1d|4h|1h
    time: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)  # open, unix s UTC
    open: Mapped[float] = mapped_column(Double)
    high: Mapped[float] = mapped_column(Double)
    low: Mapped[float] = mapped_column(Double)
    close: Mapped[float] = mapped_column(Double)
    volume: Mapped[float] = mapped_column(Double)
