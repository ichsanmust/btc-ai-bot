from sqlalchemy import BigInteger, Boolean, Double, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from bot.db import Base

# Trade AI Perencana yang dibuka kode tanpa AI, tanpa TP, keluar hanya lewat trailing stop: ikut lonjakan dan ikut
# tembus rentang 24 jam dengan volume kuat. Daftar yang sama di browser: FOLLOW pada bot/web/static/labels.js.
FOLLOW_CATEGORIES = ("SPIKE", "VOLUME")


class Setting(Base):
    __tablename__ = "settings"
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(Text)


class LLMConnection(Base):
    __tablename__ = "llm_connections"
    __table_args__ = (UniqueConstraint("name"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(60))
    kind: Mapped[str] = mapped_column(String(16))  # openai|anthropic
    base_url: Mapped[str] = mapped_column(String(255))
    model: Mapped[str] = mapped_column(String(100))
    thinking: Mapped[str] = mapped_column(String(8))  # auto|on|off
    api_key_enc: Mapped[str] = mapped_column(Text)  # bot/secret_box.py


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
    category: Mapped[str] = mapped_column(String(16))  # FIRST|REENTRY|FLIP|T1|T1L|PLAN|SPIKE|VOLUME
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
    # Hanya bila posisi ditambah: fill_price lalu menjadi harga rata-rata, dan R tetap dihitung dari base_price.
    base_price: Mapped[float | None] = mapped_column(Double, nullable=True)
    added_ts: Mapped[int | None] = mapped_column(BigInteger, nullable=True)


class TradeEvent(Base):
    __tablename__ = "trade_events"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    trade_id: Mapped[int] = mapped_column(Integer, index=True)
    ts: Mapped[int] = mapped_column(BigInteger, index=True)
    kind: Mapped[str] = mapped_column(String(32))
    actor: Mapped[str] = mapped_column(String(32))
    price: Mapped[float | None] = mapped_column(Double, nullable=True)
    detail: Mapped[str] = mapped_column(Text, default="{}")
    decision_id: Mapped[int | None] = mapped_column(Integer, nullable=True)


class AIDecision(Base):
    __tablename__ = "ai_decisions"
    # keputusan terakhir satu akun (menu Proses, tiap pembaruan) dan semua keputusan satu trade
    __table_args__ = (Index("ix_ai_decisions_account_ts", "account", "ts"), Index("ix_ai_decisions_trade_id", "trade_id"))
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    ts: Mapped[int] = mapped_column(BigInteger, index=True)
    role: Mapped[str] = mapped_column(String(12))  # ENTRY|REENTRY|PLAN|MANAGE
    agent: Mapped[str] = mapped_column(String(32))  # Entry Agent|AI Perencana|Position Manager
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
    account: Mapped[str] = mapped_column(String(16), default="AI", server_default="AI")  # AI|AIP


class PlanScenario(Base):
    """Satu skenario AI Perencana, dari ditulis sampai selesai (bot/engine/scenario.py)."""
    __tablename__ = "plan_scenarios"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    decision_id: Mapped[int] = mapped_column(Integer, index=True)
    ts: Mapped[int] = mapped_column(BigInteger)
    renewed_ts: Mapped[int] = mapped_column(BigInteger)
    side: Mapped[str] = mapped_column(String(8))
    zone_low: Mapped[float] = mapped_column(Double)
    zone_high: Mapped[float] = mapped_column(Double)
    confirm_price: Mapped[float] = mapped_column(Double)
    stop_loss: Mapped[float] = mapped_column(Double)
    take_profit: Mapped[float] = mapped_column(Double)
    invalid_price: Mapped[float] = mapped_column(Double)
    reason: Mapped[str] = mapped_column(Text)
    state: Mapped[str] = mapped_column(String(12), index=True)
    touched_ts: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    ended_ts: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    end_reason: Mapped[str | None] = mapped_column(String(255), nullable=True)
    trade_id: Mapped[int | None] = mapped_column(Integer, nullable=True)


class ReportTrade(Base):
    """Satu hasil di rapor keputusan (bot/decision_report.py). `r` kosong: tidak jadi masuk, sebabnya di `note`."""
    __tablename__ = "report_trades"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    source: Mapped[str] = mapped_column(String(12))  # ENTERED|SKIPPED|BASELINE
    scenario_id: Mapped[int | None] = mapped_column(Integer, nullable=True, unique=True)  # plan_scenarios.id
    side: Mapped[str] = mapped_column(String(8))
    ts: Mapped[int] = mapped_column(BigInteger)  # skenario berakhir, atau pembanding ditulis
    stop_loss: Mapped[float] = mapped_column(Double)
    take_profit: Mapped[float] = mapped_column(Double)
    entry_ts: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    entry_price: Mapped[float | None] = mapped_column(Double, nullable=True)
    exit_ts: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    r: Mapped[float | None] = mapped_column(Double, nullable=True)
    note: Mapped[str | None] = mapped_column(String(64), nullable=True)


class ReportMove(Base):
    """Satu rally atau crash dan apa yang dilakukan satu akun, AIP atau SPK (bot/decision_report.py)."""
    __tablename__ = "report_moves"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    account: Mapped[str] = mapped_column(String(16), default="AIP", server_default="AIP")
    ts: Mapped[int] = mapped_column(BigInteger)  # terdeteksi
    start_ts: Mapped[int] = mapped_column(BigInteger)
    side: Mapped[str] = mapped_column(String(8))  # LONG: rally, SHORT: crash
    pct: Mapped[float] = mapped_column(Double)
    kind: Mapped[str] = mapped_column(String(8))  # FAST: lonjakan 1 jam, SLOW: gerak 24 jam
    result: Mapped[str] = mapped_column(String(12))  # CAUGHT|WRONG_SIDE|REJECTED|MISSED
    reason: Mapped[str | None] = mapped_column(String(255), nullable=True)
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
    # failed_count dan locked_until tidak dipakai lagi: percobaan login dihitung per alamat (bot/auth.py)
    failed_count: Mapped[int] = mapped_column(Integer, default=0)
    locked_until: Mapped[int | None] = mapped_column(BigInteger, nullable=True)


class UserSession(Base):
    __tablename__ = "user_sessions"
    token: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, index=True)
    created_ts: Mapped[int] = mapped_column(BigInteger)
    expires_ts: Mapped[int] = mapped_column(BigInteger)
