"""Satu sumber penjelasan kode penolakan Risk Guard / Daily Brake (Telegram dan web)."""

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
    "bep_zone": "area BEP — pada cek rutin, SL baru harus mengunci profit > +0.5R",
    "r_too_low": "pada cek rutin, SL baru boleh diperketat setelah posisi minimal +1.0R",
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
    "trend_mismatch": "arah entry tidak sesuai filter tren 4h+1d",
    "sl_level_invalid": "level dasar SL yang disebut AI tidak cocok dengan data",
}


def _n(v) -> str:
    """Harga/jarak dengan pemisah ribuan; satu desimal hanya bila perlu."""
    t = f"{float(v):,.1f}"
    return t[:-2] if t.endswith(".0") else t


def _x(v) -> str:
    return f"{float(v):.2f}"


def _g(v) -> str:
    return f"{float(v):g}"


def _minus(t: str) -> str:
    return t.replace("-", "\u2212")


def _signed(v) -> str:
    t = f"{float(v):+.2f}"
    return t[1:] if float(t) == 0 else t


def _need(d: dict, *keys) -> bool:
    return d is not None and all(d.get(k) is not None for k in keys)


def _rr(d):
    if not _need(d, "rr", "min_rr"):
        return None
    main = f"R:R {_x(d['rr'])} di bawah minimum {_x(d['min_rr'])}"
    calc = need = None
    if _need(d, "risk", "reward", "entry", "atr1h") and d["atr1h"]:
        where = (f"di harga live {_n(d['entry'])} (MARKET)" if d.get("order_type") == "MARKET"
                 else f"di entry limit {_n(d['entry'])} (LIMIT)")
        calc = (f"risiko {_n(d['risk'])} ({_x(d['risk'] / d['atr1h'])}\u00d7 ATR 1h), "
                f"target {_n(d['reward'])}, {where}")
    if _need(d, "tp_needed"):
        need = f"TP minimal {_n(d['tp_needed'])}"
    return main, calc, need


def _sl_band(kind):
    def f(d):
        if not _need(d, "sl_dist", "atr_mult", "limit_mult", "limit_dist"):
            return None
        if kind == "close":
            word, sign = "minimal", "\u2265"
        else:
            word, sign = "maksimal", "\u2264"
        return (f"jarak SL {_n(d['sl_dist'])} = {_x(d['atr_mult'])}\u00d7 ATR 1h, "
                f"{word} {_g(d['limit_mult'])}\u00d7 ({sign} {_n(d['limit_dist'])})"), None, None
    return f


def _wrong_side(noun):
    def f(d):
        if not _need(d, "side", "entry", "level"):
            return None
        below = (d["side"] == "LONG") == (noun == "SL")  # SL LONG & TP SHORT di bawah entry
        pos = "di bawah" if below else "di atas"
        return f"{noun} {_n(d['level'])} seharusnya {pos} entry {_n(d['entry'])} untuk {d['side']}", None, None
    return f


def _limit_wrong(d):
    if not _need(d, "side", "limit", "price"):
        return None
    pos = "di bawah" if d["side"] == "LONG" else "di atas"
    return f"limit {_n(d['limit'])} seharusnya {pos} harga sekarang {_n(d['price'])} untuk {d['side']}", None, None


def _lev(d):
    if not _need(d, "max_leverage", "sl_dist_pct"):
        return None
    return (f"SL hanya {_x(d['sl_dist_pct'])}% dari entry: dengan risiko per trade, leverage yang "
            f"dibutuhkan melebihi maksimal {_g(d['max_leverage'])}x atau terlalu dekat likuidasi"), None, None


def _not_tighter(d):
    if not _need(d, "sl_current", "new_sl", "side"):
        return None
    pos = "di atas" if d["side"] == "LONG" else "di bawah"
    return (f"SL baru {_n(d['new_sl'])} harus {pos} SL sekarang {_n(d['sl_current'])} "
            f"untuk {d['side']}"), None, None


def _wrong_side_sl(d):
    if not _need(d, "new_sl", "price", "side"):
        return None
    pos = "di bawah" if d["side"] == "LONG" else "di atas"
    return f"SL baru {_n(d['new_sl'])} harus {pos} harga sekarang {_n(d['price'])} untuk {d['side']}", None, None


def _too_close(d):
    if not _need(d, "dist", "atr_mult", "limit_mult", "limit_dist"):
        return None
    return (f"SL baru berjarak {_n(d['dist'])} = {_x(d['atr_mult'])}\u00d7 ATR 1h dari harga, "
            f"minimal {_g(d['limit_mult'])}\u00d7 (\u2265 {_n(d['limit_dist'])})"), None, None


def _bep(d):
    if not _need(d, "lock_r", "min_r"):
        return None
    return f"SL baru mengunci {_signed(d['lock_r'])}R, minimal {float(d['min_r']):+.2f}R pada cek rutin", None, None


def _r_low(d):
    if not _need(d, "r_now", "min_r"):
        return None
    return f"Posisi baru {_signed(d['r_now'])}R, minimal {float(d['min_r']):+.2f}R pada cek rutin", None, None


def _trend(d):
    if not _need(d, "action", "allowed", "trend_4h", "trend_1d"):
        return None
    return (f"AI memilih {d['action']}, filter tren hanya mengizinkan {d['allowed']} "
            f"(tren 4h {d['trend_4h']}, 1d {d['trend_1d']})"), None, None


def _sl_level(d):
    if not _need(d, "problem"):
        return None
    problem = d["problem"]
    if problem == "missing":
        return "nama atau harga level dasar SL tidak disebut AI", None, None
    if not _need(d, "level", "level_price"):
        return None
    if problem == "unknown":
        return f"level {d['level']} tidak dikenal atau belum ada di data", None, None
    if not _need(d, "actual", "side", "stop_loss", "entry"):
        return None
    if problem == "price":
        return f"AI menulis {d['level']} {_n(d['level_price'])}, sebenarnya {_n(d['actual'])}", None, None
    long = d["side"] == "LONG"
    order = "SL < level < entry" if long else "entry < level < SL"
    level = f"{d['level']} {_n(d['actual'])}"
    if (d["actual"] >= d["entry"]) if long else (d["actual"] <= d["entry"]):
        return (f"{level} tidak di {'bawah' if long else 'atas'} entry {_n(d['entry'])}",
                f"SL {_n(d['stop_loss'])}, urutan {d['side']} harus {order}", None)
    return (f"SL {_n(d['stop_loss'])} tidak di luar {level}",
            f"entry {_n(d['entry'])}, urutan {d['side']} harus {order}", None)


def _profit(d):
    if not _need(d, "profit_r", "need_r"):
        return None
    return (f"profit berjalan {float(d['profit_r']):+.2f}R, perlu \u2265 "
            f"{float(d['need_r']):+.2f}R untuk melepas TP"), None, None


def _entries(d):
    return (f"entry hari ini {d['entries']}/{d['max']}", None, None) if _need(d, "entries", "max") else None


def _streak(d):
    return (f"rugi berturut {d['streak']}/{d['max']}", None, None) if _need(d, "streak", "max") else None


def _daily(d):
    if not _need(d, "pnl_pct", "max_pct"):
        return None
    pnl = _x(d["pnl_pct"])
    pnl = "0.00" if float(pnl) == 0 else _minus(pnl)
    lim = -abs(float(d["max_pct"]))
    return f"PnL hari ini {pnl}%, batas {_minus(_g(lim)) if lim else '0'}%", None, None


def _cooldown(d):
    if not _need(d, "remaining_s", "cooldown_min"):
        return None
    return (f"cooldown setelah SL, sisa {max(1, int(-(-float(d['remaining_s']) // 60)))}m "
            f"(total {_g(d['cooldown_min'])}m)"), None, None


_BUILDERS = {
    "rr_too_low": _rr,
    "sl_too_close": _sl_band("close"),
    "sl_too_far": _sl_band("far"),
    "sl_wrong_side": _wrong_side("SL"),
    "tp_wrong_side": _wrong_side("TP"),
    "limit_wrong_side": _limit_wrong,
    "leverage_impossible": _lev,
    "not_tighter": _not_tighter,
    "wrong_side": _wrong_side_sl,
    "too_close_to_price": _too_close,
    "bep_zone": _bep,
    "r_too_low": _r_low,
    "trend_mismatch": _trend,
    "sl_level_invalid": _sl_level,
    "not_enough_profit": _profit,
    "max_entries": _entries,
    "losing_streak": _streak,
    "daily_loss": _daily,
    "sl_cooldown": _cooldown,
}


def _split(raw: str):
    """(prefix, kode, kalimat utama, hitungan, supaya lolos); utama None bila kode tak dikenal."""
    prefix, code = "", raw
    if raw.startswith("reverse: "):
        prefix, code = "Balik arah ditolak: ", raw[9:]
    desc = GUARD_REASON_ID.get(code)
    if desc is None:
        return prefix, code, None, None, None
    return prefix, code, desc, None, None


def _compose(raw: str, detail):
    prefix, code, desc, _, _ = _split(raw)
    if desc is None:
        return None
    main, calc, need = desc, None, None
    builder = _BUILDERS.get(code)
    if builder and detail:
        try:
            res = builder(detail)
        except (TypeError, ValueError, KeyError, ZeroDivisionError):
            res = None
        if res:
            main, calc, need = res
    return prefix, code, main, calc, need


def explain_guard_reason(raw: str, detail: dict | None = None) -> str:
    """Penjelasan Indonesia untuk kode penolakan; kode tak dikenal dikembalikan apa adanya."""
    if not raw:
        return ""
    c = _compose(raw, detail)
    if c is None:
        return raw
    prefix, code, main, calc, need = c
    parts = [f"{main} ({code})"]
    if calc:
        parts.append(calc)
    if need:
        parts.append(f"supaya lolos: {need}")
    return prefix + " \u00b7 ".join(parts)


def guard_lines(raw: str, detail: dict | None = None) -> list[str]:
    """Baris Telegram: alasan utama, lalu hitungan dan syarat lolos bila ada."""
    if not raw:
        return ["Alasan tolak: -"]
    c = _compose(raw, detail)
    if c is None:
        return [f"Alasan tolak: {raw}"]
    prefix, code, main, calc, need = c
    lines = [f"Alasan tolak: {prefix}{main} ({code})"]
    if calc:
        lines.append(f"Hitungan: {calc}")
    if need:
        lines.append(f"Supaya lolos: {need}")
    return lines
