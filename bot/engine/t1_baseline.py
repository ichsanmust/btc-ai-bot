"""T1 Baseline: the old project's validated Donchian breakout (4h channel 55, SL 2 ATR, TP 5R, 7 days) as a
benchmark account on the same Paper Broker. No Daily Brake and no 24h limit (spec 6.8).
The same class runs T1-LONG (account "T1L"): identical rules, but the lower stop is ignored, so only longs open
(backtest 2026-12-21: docs/superpowers/specs/2026-12-21-backtest-t1-long-design.md)."""
from __future__ import annotations

import logging
from dataclasses import asdict, dataclass

from sqlalchemy import func

from bot.broker import BrokerEvent, PaperBroker
from bot.engine.ai_runner import _TRADE_FIELDS
from bot.events import EventHub, activity
from bot.exits import CLOSE_KINDS
from bot.market.feed import STEP
from bot.market.indicators import atr_simple
from bot.market.types import Candle
from bot.models import Account, Trade
from bot.notifier import Notifier, fmt_closed, fmt_expired, fmt_filled
from bot.position_sizer import size_order
from bot.process_log import ProcessLog, trace_call
from bot.settings_store import get_state, load_settings, put_state, set_state

log = logging.getLogger(__name__)

ACCOUNT = "T1"
STATE_KEY = "t1_arm"
T1L_ACCOUNT = "T1L"
LABELS = {"T1": "T1 Baseline", T1L_ACCOUNT: "T1-LONG"}
T1_PARAMS = {"channel": 55, "sl_atr": 2.0, "tp_r": 5.0, "max_hours": 168}
T1_RISK_PCT = 1.0


@dataclass(frozen=True)
class Arm:
    hi: float
    lo: float
    risk: float
    sig_ts: int


def t1_arm(c4h_closed: list[Candle]) -> Arm | None:
    """Stop levels armed at a 4h close: Donchian(55) high/low and risk = 2 x ATR14, as the legacy run_breakout."""
    n = T1_PARAMS["channel"]
    k = len(c4h_closed) - 1
    if k < n:
        return None
    atr = atr_simple(c4h_closed)[k]
    if not atr:
        return None
    window = c4h_closed[k - n + 1:k + 1]
    return Arm(max(c.high for c in window), min(c.low for c in window), T1_PARAMS["sl_atr"] * atr,
               c4h_closed[k].time)


class T1Baseline:
    def __init__(self, session_factory, broker: PaperBroker, notifier: Notifier, hub: EventHub, mmr_getter, env,
                 long_only: bool = False):
        self.account = broker.account
        self.label = LABELS.get(self.account, self.account)
        self.state_key = STATE_KEY if self.account == ACCOUNT else f"{self.account.lower()}_arm"
        self.seen_key = f"{self.state_key}_ts"
        self.trade_key = f"{self.state_key}_trade"  # trade terakhir saat level dipasang: ada yang lebih baru = level terpakai
        self.long_only = long_only
        self.category = "T1" if self.account == ACCOUNT else self.account  # kategori trade: T1 / T1L
        self.session_factory = session_factory
        self.broker = broker
        self.notifier = notifier
        self.hub = hub
        self.mmr_getter = mmr_getter
        self.env = env
        self.trace = ProcessLog()  # BotRunner memasang yang dipakai bersama
        with session_factory() as s:
            raw = get_state(s, self.state_key)
            seen = get_state(s, self.seen_key)
            before = get_state(s, self.trade_key)
            used = before is not None and self._last_trade(s) != before
        self._arm: Arm | None = Arm(**raw) if raw else None
        # candle 4 jam terakhir yang levelnya sudah dipasang atau dilepas: start ulang tidak memasangnya lagi
        self._seen: int | None = seen if seen is not None else self._arm.sig_ts if self._arm else None
        if used:
            self._arm = None  # bot mati tepat setelah order dari level ini tersimpan

    def armed(self) -> Arm | None:
        return self._arm

    def _last_trade(self, s) -> int:
        return s.query(func.max(Trade.id)).filter(Trade.account == self.account).scalar() or 0

    def _set_arm(self, arm: Arm | None) -> None:
        self._arm = arm
        with self.session_factory() as s:
            put_state(s, self.trade_key, self._last_trade(s))
            put_state(s, self.seen_key, self._seen)
            set_state(s, self.state_key, None if arm is None else asdict(arm))

    def on_4h_close(self, c4h_closed: list[Candle], now: int) -> None:
        """Flat: (re)arm both stops from the closed candles; in a position: drop the arm. Once per 4h candle, also when
        a restart asks again: a level that was used stays used."""
        arm = t1_arm(c4h_closed)
        if arm is not None:
            if self._seen is not None and arm.sig_ts <= self._seen:
                return
            self._seen = arm.sig_ts
        self._set_arm(arm if self.broker.active_trade() is None else None)

    async def on_tick(self, price: float, now: int) -> None:
        # Exit checks first; every message below is built from a snapshot before the first await.
        msgs = self._event_msgs(self.broker.on_tick(price, now))
        if self.broker.active_trade() is None and self._arm is not None:
            side = "LONG" if price >= self._arm.hi else \
                "SHORT" if (not self.long_only and price <= self._arm.lo) else None
            if side is not None:
                msgs += self._fill(side, price, now)
        if msgs:  # every fill/exit/skip yields a message; quiet ticks publish nothing
            self.publish_position()
        for text, ts, trade_id, telegram in msgs:
            if telegram:
                await self.notifier.send(text)
            self.hub.publish("activity", activity(self.label, text, ts, trade_id=trade_id))
            trace_call(self.trace, "event", "order", text.split("\n")[0], ts)

    def replay_candle(self, c: Candle, end: int | None = None) -> list[BrokerEvent]:
        """Recovery from a 1m candle: exits for an open trade, else a fill at the gap-aware stop price.
        A candle touching both stops does not fill (order of prices unknown). Silent: no Telegram."""
        if self.broker.active_trade() is not None:
            events = self.broker.replay_candle(c, end)
        else:
            events = []
            arm = self._arm
            if arm is not None and c.time < arm.sig_ts + STEP["Hour4"]:
                arm = None  # candle dari sebelum level ini ada: bisa jadi justru yang membentuknya
            low_hit = arm is not None and not self.long_only and c.low <= arm.lo
            if arm is not None and (c.high >= arm.hi) != low_hit:
                if c.high >= arm.hi:
                    self._fill("LONG", max(c.open, arm.hi), c.time)
                else:
                    self._fill("SHORT", min(c.open, arm.lo), c.time)
        self.publish_position()
        return events

    def _fill(self, side: str, price: float, now: int) -> list[tuple]:
        arm = self._arm
        d = 1 if side == "LONG" else -1
        with self.session_factory() as s:
            equity = s.get(Account, self.account).balance
            max_leverage = load_settings(s).max_leverage
        order = size_order(side, "MARKET", price, price - d * arm.risk, price + d * T1_PARAMS["tp_r"] * arm.risk,
                           equity, T1_RISK_PCT, max_leverage, self.mmr_getter(), self.env.liq_buffer_pct)
        if order is None:
            self._set_arm(None)
            log.warning("%s %s @ %.2f skipped: leverage/liquidation guard", self.account, side, price)
            return [(f"{self.label}: {side} @ {price:.1f} dilewati (leverage/likuidasi)", now, None, False)]
        t = self.broker.open(order, self.category, T1_PARAMS["max_hours"], now, price=price)
        self._set_arm(None)  # setelah order tersimpan: bila itu gagal, levelnya masih bisa dipakai
        return [(fmt_filled(t), now, t.id, True)]

    def _event_msgs(self, events: list[BrokerEvent]) -> list[tuple]:
        msgs = []
        for ev in events:
            with self.session_factory() as s:
                t = s.get(Trade, ev.trade_id)
                balance = s.get(Account, self.account).balance
            if ev.kind == "FILLED":
                msgs.append((fmt_filled(t), ev.ts, t.id, True))
            elif ev.kind == "EXPIRED":
                msgs.append((fmt_expired(t), ev.ts, t.id, True))
            elif ev.kind in CLOSE_KINDS:
                msgs.append((fmt_closed(t, balance=balance), ev.ts, t.id, True))
            else:
                msgs.append((f"{ev.kind} @ {ev.price:.1f}", ev.ts, t.id, False))
        return msgs

    def publish_position(self) -> None:
        t = self.broker.active_trade()
        data = None if t is None else {k: getattr(t, k) for k in _TRADE_FIELDS}
        self.hub.publish("position", {"account": self.account, "trade": data})
