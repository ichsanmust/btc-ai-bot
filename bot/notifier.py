"""Notifier: one-way Telegram messages plus pure formatters (also used for web activity)."""
import logging

import httpx

log = logging.getLogger(__name__)
# httpx logs full request URLs at INFO; the bot token lives in the URL path.
logging.getLogger("httpx").setLevel(logging.WARNING)

API = "https://api.telegram.org"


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
    return "-" if v is None else f"{v:.1f}"


def fmt_order(trade) -> str:
    return _p(_who(trade), f"order {trade.side} {trade.order_type} @ {_px(trade.entry_price)}, "
              f"SL {_px(trade.sl_initial)}, TP {_px(trade.tp_initial)}"
              + (f" - {trade.ai_reason}" if trade.ai_reason else ""))


def fmt_filled(trade) -> str:
    return _p(_who(trade), f"{trade.side} terisi @ {_px(trade.fill_price)}, "
              f"SL {_px(trade.sl_current)}, TP {_px(trade.tp)}")


def fmt_expired(trade) -> str:
    return _p(_who(trade), f"order {trade.side} {trade.order_type} @ {_px(trade.entry_price)} kedaluwarsa")


def fmt_closed(trade, balance: float | None = None) -> str:
    r = trade.r_multiple if trade.r_multiple is not None else 0.0
    text = f"{trade.side} ditutup, alasan keluar {trade.exit_reason} @ {_px(trade.exit_price)}, {r:+.2f}R"
    if balance is not None:
        text += f", saldo {balance:.2f} USDT"
    return _p(_who(trade), text)


def fmt_manage(trade, decision, outcome: str) -> str:
    label = {"HOLD": "TAHAN", "CLOSE_NOW": "TUTUP SEKARANG", "PARTIAL_CLOSE": "TUTUP SEBAGIAN",
             "TIGHTEN_SL": "GESER SL", "RELEASE_TP": "LEPAS TP"}.get(decision.action, decision.action)
    return _p("Position Manager", f"{label} - {decision.reason} ({outcome})")


def fmt_tp_released(trade) -> str:
    return _p("Position Manager", f"TP dilepas, trailing aktif, SL {_px(trade.sl_current)}")


def fmt_rejected(agent: str, decision, reason: str) -> str:
    return f"[PAPER] Risk Guard menolak {agent}: {reason}"


def fmt_brakes(reason: str) -> str:
    return _p("Daily Brake", f"aktif - {reason}")


def fmt_error(text: str) -> str:
    return _p("Error", text)
