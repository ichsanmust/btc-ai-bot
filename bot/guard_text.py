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


def explain_guard_reason(raw: str) -> str:
    """Penjelasan Indonesia untuk kode penolakan; kode tak dikenal dikembalikan apa adanya."""
    if not raw:
        return ""
    if raw.startswith("reverse: "):
        inner = raw[9:]
        desc = GUARD_REASON_ID.get(inner)
        return f"Balik arah ditolak: {desc} ({inner})" if desc else raw
    desc = GUARD_REASON_ID.get(raw)
    return f"{desc} ({raw})" if desc else raw
