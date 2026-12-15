"""Notifier: one-way Telegram messages plus pure formatters (also used for web activity)."""
import logging

import httpx

log = logging.getLogger(__name__)
# httpx logs full request URLs at INFO; the bot token lives in the URL path.
logging.getLogger("httpx").setLevel(logging.WARNING)

API = "https://api.telegram.org"

GUARD_REASON_ID = {
    "invalid_number": "angka harga atau indikator tidak valid",
    "sl_wrong_side": "posisi SL berada di sisi yang salah terhadap entry",
    "tp_wrong_side": "posisi TP berada di sisi yang salah terhadap entry",
    "limit_wrong_side": "harga limit tidak di sisi pullback terhadap harga sekarang",
    "sl_too_close": "jarak SL terlalu dekat (< 0.5x ATR 1h)",
    "sl_too_far": "jarak SL terlalu lebar (> 3x ATR 1h)",
    "rr_too_low": "rasio R:R di bawah batas minimum setting",
    "leverage_impossible": "leverage melebihi batas atau terlalu dekat likuidasi",
    "not_tighter": "SL baru tidak lebih ketat dari SL sekarang (tidak boleh melebar)",
    "wrong_side": "SL baru melewati harga sekarang (salah sisi)",
    "too_close_to_price": "SL baru terlalu dekat dengan harga sekarang (< 0.3x ATR 1h)",
    "bep_zone": "area BEP — pada cek rutin, SL baru harus mengunci profit > +0.25R",
    "already_released": "TP sudah dilepas sebelumnya (trailing stop sudah aktif)",
    "not_enough_profit": "profit berjalan belum mencapai +1.5R untuk melepas TP",
    "partial_done": "tutup 50% hanya boleh sekali per posisi",
    "trade_closed": "posisi sudah tertutup sebelum aksi dijalankan",
    "max_entries": "batas maksimal entry harian sudah tercapai",
    "losing_streak": "batas rugi berturut-turut sudah tercapai",
    "daily_loss": "batas rugi harian sudah tercapai",
    "sl_cooldown": "masih dalam masa cooldown setelah kena SL",
    "bot_disabled": "bot sedang dinonaktifkan di Setting",
    "atr_unavailable": "data ATR 1h belum tersedia",
    "trade_active": "masih ada posisi atau order aktif",
}

_ACTION_LABEL = {
    "HOLD": "TAHAN",
    "CLOSE_NOW": "TUTUP SEKARANG",
    "PARTIAL_CLOSE": "TUTUP 50%",
    "TIGHTEN_SL": "PERKETAT SL",
    "RELEASE_TP": "LEPAS TP",
}


class Notifier:
    def __init__(self, token: str, chat_id: str, http: httpx.AsyncClient | None = None):
        self._token = token
        self._chat_id = chat_id
        self._http = http

    async def send(self, text: str) -> None:
        if not self._token or not self._chat_id:
            return
        url = f"{API}/bot{self._token}/sendMessage"
        data = {"chat_id": self._chat_id, "text": text}
        try:
            if self._http is not None:
                resp = await self._http.post(url, data=data)
            else:
                async with httpx.AsyncClient(timeout=10) as http:
                    resp = await http.post(url, data=data)
            if resp.status_code >= 300:
                log.warning("telegram send failed: HTTP %s", resp.status_code)
        except Exception as e:  # never raise into the trading loop
            log.warning("telegram send failed: %s: %s", type(e).__name__, self._scrub(str(e)))

    def _scrub(self, s: str) -> str:
        return s.replace(self._token, "***") if self._token else s


def _p(component: str, text: str) -> str:
    return f"[PAPER] {component}: {text}"


def _who(trade) -> str:
    return "T1 Baseline" if trade.account == "T1" else "Entry Agent"


def _px(v) -> str:
    return "-" if v is None else f"{v:,.1f}"


def _usdt(v, signed: bool = False) -> str:
    if v is None:
        return "-"
    return f"{v:+,.2f} USDT" if signed else f"{v:,.2f} USDT"


def _tid(trade) -> str:
    tid = getattr(trade, "id", None)
    return f"#{tid} " if tid is not None else ""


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
    return f" ({h}j {m}m)" if h > 0 else f" ({m}m)"


def _size_line(trade, price) -> str | None:
    qty = getattr(trade, "qty_open", None)
    if qty is None:
        qty = getattr(trade, "qty", None)
    lev = getattr(trade, "leverage", None)
    risk = getattr(trade, "risk_usdt", None)
    parts = []
    if qty is not None:
        parts.append(f"Size: {qty:.4f} BTC")
    if lev is not None:
        parts.append(f"{lev}x")
    if qty is not None and price is not None and lev:
        margin = (qty * price) / lev
        parts.append(f"Margin: {_usdt(margin)}")
    if risk is not None:
        parts.append(f"Risk: {_usdt(risk)}")
    return " · ".join(parts) if parts else None


def _explain_reason(reason: str) -> str:
    if not reason:
        return "-"
    if reason.startswith("reverse: "):
        inner = reason[9:]
        desc = GUARD_REASON_ID.get(inner)
        return f"Balik arah ditolak: {desc} ({inner})" if desc else reason
    desc = GUARD_REASON_ID.get(reason)
    return f"{desc} ({reason})" if desc else reason


def _decision_summary(decision) -> str:
    if decision is None:
        return ""
    act = getattr(decision, "action", "")
    if act in ("LONG", "SHORT"):
        return f"{act} @ {_px(getattr(decision, 'entry', None))} | SL {_px(getattr(decision, 'stop_loss', None))} | TP {_px(getattr(decision, 'take_profit', None))}"
    if act == "TIGHTEN_SL" and getattr(decision, "new_stop_loss", None) is not None:
        return f"PERKETAT SL → {_px(decision.new_stop_loss)}"
    return _ACTION_LABEL.get(act, act)


def fmt_order(trade) -> str:
    cat = getattr(trade, "category", "")
    meta = f" ({cat} · {trade.order_type})" if cat else f" ({trade.order_type})"
    entry = trade.entry_price
    lines = [
        _p(_who(trade), f"{_tid(trade)}order {trade.side}{meta}"),
        f"Entry: {_px(entry)} | SL: {_px(trade.sl_initial)} | TP: {_px(trade.tp_initial)}{_rr(entry, trade.sl_initial, trade.tp_initial)}",
    ]
    sz = _size_line(trade, entry)
    if sz:
        lines.append(sz)
    if getattr(trade, "ai_reason", None):
        lines.append(f"Alasan: {trade.ai_reason}")
    return "\n".join(lines)


def fmt_filled(trade) -> str:
    cat = getattr(trade, "category", "")
    meta = f" ({cat} · {trade.order_type})" if cat else f" ({trade.order_type})"
    entry = trade.fill_price if trade.fill_price is not None else trade.entry_price
    tp_txt = "trailing" if trade.tp is None else f"{_px(trade.tp)}{_rr(entry, trade.sl_initial, trade.tp)}"
    lines = [
        _p(_who(trade), f"{_tid(trade)}{trade.side} terisi{meta}"),
        f"Entry: {_px(entry)} | SL: {_px(trade.sl_current)} | TP: {tp_txt}",
    ]
    sz = _size_line(trade, entry)
    if sz:
        lines.append(sz)
    return "\n".join(lines)


def fmt_expired(trade) -> str:
    return _p(_who(trade), f"{_tid(trade)}order {trade.side} {trade.order_type} @ {_px(trade.entry_price)} kedaluwarsa")


def fmt_closed(trade, balance: float | None = None) -> str:
    r = trade.r_multiple if trade.r_multiple is not None else 0.0
    entry = trade.fill_price if getattr(trade, "fill_price", None) is not None else trade.entry_price
    dur = _dur(getattr(trade, "filled_ts", None), getattr(trade, "closed_ts", None))
    lines = [
        _p(_who(trade), f"{_tid(trade)}{trade.side} ditutup ({trade.exit_reason})"),
        f"Entry: {_px(entry)} → Exit: {_px(trade.exit_price)}{dur}",
    ]
    pnl = getattr(trade, "realized_pnl_usdt", None)
    fees = (getattr(trade, "fees_usdt", None) or 0.0) + (getattr(trade, "funding_usdt", None) or 0.0)
    res = f"Hasil: {r:+.2f}R"
    if pnl is not None:
        fee_txt = f" · fee/fund {fees:.2f} USDT" if fees else ""
        res += f" ({_usdt(pnl, signed=True)}{fee_txt})"
    lines.append(res)
    if balance is not None:
        lines.append(f"Saldo: {_usdt(balance)}")
    return "\n".join(lines)


def fmt_manage(trade, decision, outcome: str) -> str:
    label = _ACTION_LABEL.get(decision.action, decision.action)
    if decision.action == "TIGHTEN_SL" and getattr(decision, "new_stop_loss", None) is not None:
        label = f"{label} → {_px(decision.new_stop_loss)}"
    elif decision.action == "CLOSE_NOW" and getattr(decision, "reverse", None) is not None:
        label = f"{label} + BALIK {decision.reverse.action}"
    lines = [_p("Position Manager", f"{_tid(trade)}{trade.side} · {label} ({outcome})")]
    if getattr(decision, "reason", None):
        lines.append(f"Alasan: {decision.reason}")
    return "\n".join(lines)


def fmt_tp_released(trade) -> str:
    tp_init = getattr(trade, "tp_initial", None)
    init_txt = f" (TP awal {_px(tp_init)})" if tp_init is not None else ""
    return _p("Position Manager", f"{_tid(trade)}TP dilepas{init_txt}, trailing aktif, SL {_px(trade.sl_current)}")


def fmt_rejected(agent: str, decision, reason: str, trade_id: int | None = None) -> str:
    tid = f" (#{trade_id})" if trade_id is not None else ""
    lines = [f"[PAPER] Risk Guard menolak {agent}{tid}"]
    summary = _decision_summary(decision)
    if summary:
        lines.append(f"Aksi: {summary}")
    lines.append(f"Alasan tolak: {_explain_reason(reason)}")
    return "\n".join(lines)


def fmt_brakes(reason: str) -> str:
    return _p("Daily Brake", f"aktif — {_explain_reason(reason)}")


def fmt_error(text: str) -> str:
    return _p("Error", text)
