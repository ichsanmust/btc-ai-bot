"""Notifier: one-way Telegram messages plus pure formatters (also used for web activity)."""
import asyncio
import json
import logging
import time
from collections import deque

import httpx

from bot.exits import EXIT_TEXT
from bot.guard_text import format_number, guard_lines
from bot.models import FOLLOW_CATEGORIES

log = logging.getLogger(__name__)
# httpx logs full request URLs at INFO; the bot token lives in the URL path.
logging.getLogger("httpx").setLevel(logging.WARNING)

API = "https://api.telegram.org"


APP_NAME = "BTC AI Bot"  # judul setiap pesan: bot Telegram dipakai bersama aplikasi lain
RETRY_WAIT_S = (5, 15, 60, 300)  # jeda sebelum pesan yang gagal dicoba lagi, makin lama
GIVE_UP_S = 24 * 3600  # pesan yang belum terkirim selama ini dibuang
REFUSED = {400, 401, 403, 404, 413}  # ditolak Telegram: percobaan berikutnya akan ditolak juga
MAX_LEN = 4096  # batas teks sendMessage, dihitung dalam unit UTF-16


def _utf16(s: str) -> int:
    return len(s.encode("utf-16-le")) // 2


def payload(text: str) -> dict:
    """Judul aplikasi, baris pertama pesan, lalu rincian setelah satu baris kosong. Judul dan baris pertama tebal
    lewat entities (teks polos), jadi teks AI dan error tidak perlu di-escape."""
    first, _, rest = text.partition("\n")
    head = f"{APP_NAME}\n{first}"
    text = f"{head}\n\n{rest}" if rest else head
    if _utf16(text) > MAX_LEN:
        cut = text.encode("utf-16-le")[:(MAX_LEN - 3) * 2].decode("utf-16-le", errors="ignore")
        text = cut.rstrip() + "..."
    bold = min(_utf16(head), _utf16(text))
    return {"text": text, "entities": json.dumps([{"type": "bold", "offset": 0, "length": bold}])}


def _retry_after(resp: httpx.Response) -> float | None:
    try:
        return min(float(resp.json()["parameters"]["retry_after"]), GIVE_UP_S)
    except (ValueError, KeyError, TypeError):
        return None


class Notifier:
    def __init__(self, token: str, chat_id: str, http: httpx.AsyncClient | None = None):
        self.configure(token, chat_id)
        self._http = http

    def configure(self, token: str, chat_id: str) -> None:
        self._token = token
        self._chat_id = chat_id

    async def send(self, text: str) -> bool:
        """True once Telegram accepted the message."""
        return await self._post(text) is True

    async def _post(self, text: str) -> bool | float | None:
        """True: accepted. False: refused or not configured, no use trying again. None: failed, a later try may work.
        A number: the same, and Telegram asks to wait that many seconds."""
        if not self._token or not self._chat_id:
            return False
        url = f"{API}/bot{self._token}/sendMessage"
        data = {"chat_id": self._chat_id, **payload(text)}
        try:
            if self._http is not None:
                resp = await self._http.post(url, data=data)
            else:
                async with httpx.AsyncClient(timeout=10) as http:
                    resp = await http.post(url, data=data)
            if resp.status_code >= 300:
                log.warning("telegram send failed: HTTP %s", resp.status_code)
                if resp.status_code == 429:
                    return _retry_after(resp)
                return False if resp.status_code in REFUSED else None
            return True
        except Exception as e:  # never raise into the trading loop
            log.warning("telegram send failed: %s: %s", type(e).__name__, self._scrub(str(e)))
            return None

    async def close(self) -> None:
        """Nothing to flush: send() already waited for Telegram."""

    def _scrub(self, s: str) -> str:
        return s.replace(self._token, "***") if self._token else s


class QueuedNotifier(Notifier):
    """send() only queues: one background task talks to Telegram, in order, so a slow Telegram never holds up
    price processing. A message that fails is tried again, later and later, before the ones behind it; after a timeout
    Telegram may have it already, so it can arrive twice. A full queue drops its oldest message."""

    def __init__(self, token: str, chat_id: str, http: httpx.AsyncClient | None = None, maxsize: int = 200,
                 close_timeout: float = 5.0):
        super().__init__(token, chat_id, http)
        self._maxsize = maxsize
        self._close_timeout = close_timeout
        self._queue: deque[tuple[float, str]] = deque()  # (saat dikirim bot, pesan)
        self._sending = 0  # 1 selagi sebuah pesan diambil dari antrean dan belum terkirim
        self._closing = asyncio.Event()
        self._task: asyncio.Task | None = None

    async def send(self, text: str) -> None:
        if len(self._queue) >= self._maxsize:
            self._queue.popleft()
            log.warning("telegram queue full: oldest message dropped")
        self._queue.append((time.monotonic(), text))
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._drain())

    async def _drain(self) -> None:
        while self._queue:
            at, text = self._queue.popleft()
            self._sending = 1
            await self._deliver(at, text)
            self._sending = 0

    async def _deliver(self, at: float, text: str) -> None:
        tries = 0
        while True:
            out = await self._post(text)
            if out is True or out is False:
                return
            if self._closing.is_set() or time.monotonic() - at >= GIVE_UP_S:
                log.warning("telegram: message given up: %s", text.split("\n")[0])
                return
            await self._wait(RETRY_WAIT_S[min(tries, len(RETRY_WAIT_S) - 1)] if out is None else out)
            tries += 1

    async def _wait(self, seconds: float) -> None:
        """Until the next try; shutting down ends it at once."""
        try:
            await asyncio.wait_for(self._closing.wait(), seconds)
        except asyncio.TimeoutError:
            pass

    async def close(self) -> None:
        """Send what is left, at most close_timeout seconds."""
        self._closing.set()
        if self._task is None or self._task.done():
            return
        try:
            await asyncio.wait_for(self._task, self._close_timeout)
        except asyncio.TimeoutError:
            log.warning("telegram: %d messages unsent at shutdown", len(self._queue) + self._sending)


_CATEGORY_NOTE = {"REENTRY": " (entry ulang)", "FLIP": " (balik arah)", "SPIKE": " (ikut lonjakan)",
                  "VOLUME": " (ikut tembus volume kuat)"}


ACCOUNT_NAME = {"AIP": "AI Perencana", "SPK": "Lonjakan"}  # akun lain memakai kodenya


def _who(trade) -> str:
    if trade.account == "T1L":
        return "T1-LONG"  # selalu LONG
    return f"{ACCOUNT_NAME.get(trade.account, trade.account)} {trade.side}"


def _px(v) -> str:
    return "-" if v is None else format_number(v)


def _usdt(v, signed: bool = False) -> str:
    if v is None:
        return "-"
    return f"{v:+,.2f} USDT" if signed else f"{v:,.2f} USDT"


def _head(trade, text: str) -> str:
    """Baris pertama: akun, arah, nomor trade, kejadian. Ini yang terlihat di notifikasi HP."""
    tid = getattr(trade, "id", None)
    return _who(trade) + (f" #{tid}" if tid is not None else "") + f": {text}"


def _note(trade) -> str:
    return _CATEGORY_NOTE.get(getattr(trade, "category", ""), "")


def _rr(entry, sl, tp) -> str:
    if entry is None or sl is None or tp is None:
        return ""
    risk = abs(entry - sl)
    if risk <= 0:
        return ""
    return f" ({abs(tp - entry) / risk:.2f}R)"


def _dur(start, end) -> str:
    if start is None or end is None or end < start:
        return ""
    sec = int(end - start)
    h, m = sec // 3600, (sec % 3600) // 60
    return f" (setelah {h}j {m}m)" if h > 0 else f" (setelah {m}m)"


def _size_lines(trade, price) -> list[str]:
    qty = getattr(trade, "qty_open", None)
    if not qty:  # sudah ditutup di harga yang sama dengan saat terisi
        qty = getattr(trade, "qty", None)
    lev = getattr(trade, "leverage", None)
    risk = getattr(trade, "risk_usdt", None)
    lines = []
    if risk is not None:
        lines.append(f"Risiko: {_usdt(risk)}")
    if qty is not None:
        lines.append(f"Ukuran: {qty:.4f} BTC")
    if qty is not None and price is not None and lev:
        lines.append(f"Margin: {_usdt(qty * price / lev)} ({lev}x)")
    return lines


def fmt_order(trade) -> str:
    entry = trade.entry_price
    lines = [
        _head(trade, f"order {trade.order_type.lower()} {_px(entry)}{_note(trade)}"),
        f"SL: {_px(trade.sl_initial)}",
        "TP: trailing" if trade.category in FOLLOW_CATEGORIES else
        f"TP: {_px(trade.tp_initial)}{_rr(entry, trade.sl_initial, trade.tp_initial)}",
        *_size_lines(trade, entry),
    ]
    if getattr(trade, "ai_reason", None):
        lines.append(f"Alasan: {trade.ai_reason}")
    return "\n".join(lines)


def fmt_filled(trade) -> str:
    entry = trade.fill_price if trade.fill_price is not None else trade.entry_price
    tp = "trailing" if trade.tp is None else f"{_px(trade.tp)}{_rr(entry, trade.sl_initial, trade.tp)}"
    return "\n".join([
        _head(trade, f"terisi {trade.order_type.lower()} di {_px(entry)}{_note(trade)}"),
        f"SL: {_px(trade.sl_current)}",
        f"TP: {tp}",
        *_size_lines(trade, entry),
    ])


def fmt_expired(trade) -> str:
    return _head(trade, f"order {trade.order_type.lower()} {_px(trade.entry_price)} kedaluwarsa")


def fmt_cancelled(trade) -> str:
    return _head(trade, f"order {trade.order_type.lower()} {_px(trade.entry_price)} dibatalkan manual")


def fmt_closed(trade, balance: float | None = None) -> str:
    r = trade.r_multiple if trade.r_multiple is not None else 0.0
    entry = trade.fill_price if getattr(trade, "fill_price", None) is not None else trade.entry_price
    dur = _dur(getattr(trade, "filled_ts", None), getattr(trade, "closed_ts", None))
    pnl = getattr(trade, "realized_pnl_usdt", None)
    fees = (getattr(trade, "fees_usdt", None) or 0.0) + (getattr(trade, "funding_usdt", None) or 0.0)
    result = f"{r:+.2f}R" + (f" ({_usdt(pnl, signed=True)})" if pnl is not None else "")
    lines = [
        _head(trade, f"{EXIT_TEXT.get(trade.exit_reason, f'ditutup ({trade.exit_reason})')}, {result}"),
        f"Entry: {_px(entry)}",
        f"Keluar: {_px(trade.exit_price)}{dur}",
    ]
    if fees:
        lines.append(f"Fee dan funding: {_usdt(fees)}")
    if balance is not None:
        lines.append(f"Saldo: {_usdt(balance)}")
    return "\n".join(lines)


def fmt_manage(trade, decision, sl: float | None = None) -> str:
    """Aksi Position Manager yang sudah diterima Risk Guard. `sl`: SL yang dipasang untuk TIGHTEN_SL."""
    act = decision.action
    if act == "TIGHTEN_SL":
        asked = decision.new_stop_loss
        what = f"SL diperketat ke {_px(asked if sl is None else sl)}"
        if sl not in (None, asked):
            what += f" (AI meminta {_px(asked)}, terlalu dekat dengan harga)"
    else:
        what = {"CLOSE_NOW": "ditutup Position Manager", "PARTIAL_CLOSE": "tutup 50%",
                "RELEASE_TP": "TP dilepas", "ADD": "posisi ditambah"}.get(act, act)
    return _with_pm_reason(_head(trade, what), decision)


def fmt_added(trade, price: float) -> str:
    """Kejadian broker ADDED; `trade` sudah berisi ukuran gabungan."""
    return "\n".join([
        _head(trade, f"tambahan terisi di {_px(price)}"),
        f"Harga masuk rata-rata: {_px(trade.fill_price)}",
        f"SL: {_px(trade.sl_current)}",
        f"TP: {'trailing' if trade.tp is None else _px(trade.tp)}",
        *[x for x in _size_lines(trade, trade.fill_price) if not x.startswith("Risiko")],
    ])


def fmt_hold(trade, decision, trigger: str) -> str:
    """Hanya untuk feed web: HOLD tidak dikirim ke Telegram."""
    return _with_pm_reason(_head(trade, f"tahan ({trigger})"), decision)


def _with_pm_reason(head: str, decision) -> str:
    reason = getattr(decision, "reason", None)
    return f"{head}\nPosition Manager: {reason}" if reason else head


def fmt_tp_released(trade) -> str:
    head = _head(trade, f"trailing aktif, SL {_px(trade.sl_current)}")
    tp_init = getattr(trade, "tp_initial", None)
    return f"{head}\nTP awal: {_px(tp_init)} (dilepas)" if tp_init is not None else head


def _rejected_action(decision, reason: str) -> str:
    act = decision.action
    if act in ("LONG", "SHORT"):
        word = "balik arah" if reason.startswith("reverse: ") else "entry"
        return f"{word} {_px(decision.entry)}"
    if act == "TIGHTEN_SL":
        return f"perketat SL ke {_px(decision.new_stop_loss)}"
    return {"CLOSE_NOW": "tutup posisi", "PARTIAL_CLOSE": "tutup 50%", "RELEASE_TP": "lepas TP", "ADD": "tambah posisi"}.get(act, act)


def fmt_rejected(decision, reason: str, trade_id: int | None = None, detail: dict | None = None,
                 side: str | None = None, account: str = "AI") -> str:
    """`side`: arah posisi yang dikelola; untuk entry, arahnya dari keputusan itu sendiri."""
    is_entry = decision.action in ("LONG", "SHORT")
    tid = f"#{trade_id}" if trade_id is not None else None
    who = " ".join(x for x in (ACCOUNT_NAME.get(account, account), decision.action if is_entry else side, tid) if x)
    lines = [f"{who}: {_rejected_action(decision, reason)} ditolak Risk Guard", *guard_lines(reason, detail)]
    if is_entry:
        lines += [f"SL: {_px(decision.stop_loss)}", f"TP: {_px(decision.take_profit)}"]
    return "\n".join(lines)


def fmt_brakes(reason: str, detail: dict | None = None, account: str = "AI") -> str:
    return "\n".join([f"{ACCOUNT_NAME.get(account, account)}: entry ditahan Daily Brake", *guard_lines(reason, detail)])


def fmt_spike(spike) -> str:
    word, edge = ("naik", "high") if spike.side == "UP" else ("turun", "low")
    return "\n".join([
        f"BTC {word} {spike.move_atr:.1f}× ATR dalam 1 jam, sekarang {_px(spike.close)}",
        f"Menembus {edge} 24 jam: {_px(spike.level)}",
        "Pesan ini hanya info. Akun Lonjakan bisa masuk mengikuti lonjakan ini bila aktif.",
    ])


def fmt_error(text: str) -> str:
    return f"Error: {text}"
