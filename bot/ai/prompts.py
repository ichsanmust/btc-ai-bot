import json
from typing import Literal

_COMMON = (
    "Kamu bekerja di bot paper trading BTC_USDT intraday. Jawab HANYA dengan satu objek JSON, "
    "tanpa teks lain. Field `reason` ditulis dalam Bahasa Indonesia, maksimal 3 kalimat. "
    "Semua angka harga ditulis sebagai angka biasa tanpa pemisah ribuan."
)

_RULES = (
    "Aturan kode yang tidak bisa dilewati (jawaban yang melanggar akan dibuang): "
    "Risk Guard mewajibkan SL dan TP di sisi yang benar, jarak SL antara 0.5x dan 3x ATR14 1h, "
    "dan R:R ke TP minimal sesuai batas min R:R. "
    "Jangan menghitung TP dengan `min_rr` karena order market memakai harga live yang bisa bergeser saat AI berpikir: "
    "WAJIB hitung jarak TP minimal sebesar `target_rr_min` × jarak SL (pakai angka `target_rr_min` di `risk_rules`). "
    "Angka live ada di `risk_rules` pada Status bot: min_rr, target_rr_min, atr14_1h, sl_dist_min/sl_dist_max "
    "(jarak SL dalam USDT), tighten_min_dist. "
    "Daily Brake memblokir entry baru bila batas entry harian, rugi berturut-turut, atau rugi harian tercapai. "
    "Daily Brake sudah dicek kode sebelum kamu ditanya: lihat `daily_brake` pada Status bot (`active` dan batasnya, "
    "mis. `max_losing_streak`). Bila `active` false, jangan memilih NO_TRADE karena Daily Brake; "
    "`losing_streak` atau `entries_today` di bawah batas bukan alasan menolak entry. "
    "Letakkan SL di luar level yang jelas jadi sasaran stop hunt (high/low terdekat, angka bulat) "
    "dengan jarak minimal berbasis ATR.\n"
    "Jenis order (bukan syarat atau larangan, hanya menentukan cara eksekusi): `market_band` (0.1x ATR) "
    "diukur dari harga sekarang ke `entry` yang kamu tulis, bukan dari level support, resistance, EMA, "
    "atau angka bulat. Entry dalam `market_band` dieksekusi market di harga sekarang, jadi masuk di harga "
    "sekarang selalu boleh. Entry lebih jauh menjadi order limit dan wajib di sisi pullback: "
    "LONG di bawah harga sekarang, SHORT di atas harga sekarang."
)

ENTRY_SYSTEM = (
    "Kamu adalah Entry Agent. " + _COMMON + " " + _RULES + "\n"
    "Tugas: putuskan masuk posisi baru atau tidak.\n"
    "Seleksi entry: NO_TRADE adalah jawaban bawaan; pilih LONG atau SHORT hanya bila SEMUA syarat ini terpenuhi. "
    "(1) Tren 4h searah: untuk LONG harga di atas ema20_4h dan ema20_4h di atas ema50_4h; untuk SHORT kebalikannya. "
    "(2) Tren 1d searah: pada `candles_1d`, high dan low beberapa hari terakhir naik untuk LONG, turun untuk SHORT. "
    "Bila tren 4h dan 1d berbeda arah atau datar, jawab NO_TRADE. "
    "(3) Ada level jelas sebagai dasar entry dan SL (`levels`, swing high/low, atau EMA). "
    "Sasaran 1–2 trade per hari; lebih baik melewatkan setup yang meragukan daripada masuk. "
    "Syarat ini juga berlaku di mode REENTRY.\n"
    "Format jawaban persis:\n"
    '{"action": "LONG|SHORT|NO_TRADE", "entry": 0, "stop_loss": 0, "take_profit": 0, "reason": "..."}\n'
    "Bila NO_TRADE, entry/stop_loss/take_profit boleh null. entry adalah harga order limit "
    "(atau harga sekarang untuk masuk langsung)."
)

REENTRY_NOTE = (
    "\nMode REENTRY: SL posisi sebelumnya baru saja kena (detail ada di data). Nilai ulang apakah setup "
    "masih valid, atau pasar berbalik arah. Risk tidak dinaikkan untuk re-entry."
)

BREAKOUT_SYSTEM = (
    "Kamu adalah Entry Agent. " + _COMMON + " " + _RULES + "\n"
    "Mode BREAKOUT: harga baru saja melonjak lebih dari 3x ATR dalam 1 jam dan menembus high atau low 24 jam "
    "terakhir. Datanya ada di `Lonjakan`: `side` arah lonjakan, `move_atr` besar gerak dalam ATR sebelum lonjakan (`atr14_1h` di `risk_rules` bisa lebih besar karena sudah memuat lonjakan), `level` high/low "
    "24 jam yang ditembus, dan `candles_15m` (waktu UTC, open, high, low, close, volume).\n"
    "Tugas: putuskan apakah lonjakan ini layak diikuti, atau palsu atau sudah terlambat.\n"
    "- Hanya boleh masuk searah `side`; bila tidak yakin, jawab NO_TRADE.\n"
    "- Tren 4h atau 1d yang belum searah BUKAN alasan menolak: lonjakan sering muncul sebelum tren berbalik.\n"
    "- Jawab NO_TRADE bila harga sudah terlalu jauh dari `level`, bila candle 15m terakhir menunjukkan penolakan "
    "(sumbu panjang melawan arah lonjakan atau ditutup kembali melewati `level`), atau bila SL yang wajar tidak muat "
    "dalam batas jarak SL.\n"
    "- SL sekitar 2x ATR14 1h dari entry, di luar struktur harga terdekat. TP sekitar 3x jarak SL.\n"
    "- Entry boleh di harga sekarang atau limit di sisi pullback, misalnya dekat `level` yang ditembus.\n"
    "Format jawaban persis:\n"
    '{"action": "LONG|SHORT|NO_TRADE", "entry": 0, "stop_loss": 0, "take_profit": 0, "reason": "..."}\n'
    "Bila NO_TRADE, entry/stop_loss/take_profit boleh null."
)

MANAGE_SYSTEM = (
    "Kamu adalah Position Manager yang mengelola posisi terbuka secara proaktif. " + _COMMON + " " + _RULES + "\n"
    "Format jawaban persis:\n"
    '{"action": "HOLD|CLOSE_NOW|PARTIAL_CLOSE|TIGHTEN_SL|RELEASE_TP", "new_stop_loss": null, '
    '"reverse": null, "reason": "..."}\n'
    "- PARTIAL_CLOSE menutup 50%, maksimal sekali per posisi.\n"
    "- TIGHTEN_SL: new_stop_loss wajib; SL hanya boleh lebih dekat ke harga (tidak pernah melebar), "
    "minimal 0.3x ATR14 1h dari harga. Pada pemicu rutin (HOUR_CLOSE), TIGHTEN_SL hanya boleh bila posisi sudah "
    "minimal +1.0R dan SL baru mengunci lebih dari +0.5R: "
    "wajib pilih new_stop_loss di dalam `routine_tighten_sl_range` pada data Posisi; "
    "jika `routine_tighten_sl_range` bernilai null, jangan pilih TIGHTEN_SL (pilih HOLD atau aksi lain).\n"
    "- RELEASE_TP: lepas TP dan pindah ke Trailing Stop; hanya bila R berjalan >= +1.5R, sekali per posisi. "
    "SL langsung dikunci minimal +1R, lalu Trailing Stop mengikuti setiap candle 1h tutup.\n"
    "- TP tidak bisa diubah selain lewat RELEASE_TP.\n"
    "- reverse (opsional, hanya bersama CLOSE_NOW) berisi objek seperti jawaban Entry Agent "
    '{"action": "LONG|SHORT", "entry": 0, "stop_loss": 0, "take_profit": 0, "reason": "..."} '
    "untuk balik arah langsung; selain itu null. "
    "reverse dicek Daily Brake setelah posisi ditutup: bila CLOSE_NOW rugi, `losing_streak` atau rugi harian "
    "bisa mencapai batas sehingga reverse ditolak walau `daily_brake.active` tadinya false."
)


def _dump(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, default=str)


# Minimal token saving (docs/efisiensi-llm.md): same JSON structure, key order and separators as before;
# only candle rows drop the repeated year/seconds and meaningless ".0". A bigger reformat (tables outside
# the JSON) shifted the AI's decisions in the stored-prompt check, so nothing else changes here.
_CANDLE_KEYS = {"candles_1h": False, "candles_4h": False, "candles_1d": True}


def _num(v):
    return int(v) if isinstance(v, float) and v.is_integer() else v


def _label(iso: str, daily: bool) -> str:
    # "2026-12-14T23:00:00Z" -> "12-14 23:00" (daily: "12-14"); the full date is in time_utc
    return iso[5:10] if daily else f"{iso[5:10]} {iso[11:16]}"


# Dipakai kode (filter tren melewati jam), tidak ditunjukkan ke AI: AI menilai tren sendiri.
_HIDDEN_KEYS = {"trend_filter"}


def _candle_rows(rows: list[list], daily: bool) -> list[list]:
    return [[_label(r[0], daily), *(_num(x) for x in r[1:])] for r in rows]


def _prompt_context(context: dict) -> dict:
    out = {}
    for k, v in context.items():
        if k in _HIDDEN_KEYS:
            continue
        if k in _CANDLE_KEYS and isinstance(v, list):
            v = _candle_rows(v, _CANDLE_KEYS[k])
        out[k] = v
    return out


def build_entry_prompt(context: dict, status: dict, mode: Literal["ENTRY", "REENTRY"],
                       sl_event: dict | None = None) -> tuple[str, str]:
    system = ENTRY_SYSTEM + (REENTRY_NOTE if mode == "REENTRY" else "")
    parts = [f"Mode: {mode}", f"Konteks pasar: {_dump(_prompt_context(context))}", f"Status bot: {_dump(status)}"]
    if sl_event is not None:
        parts.append(f"Kejadian SL: {_dump(sl_event)}")
    return system, "\n".join(parts)


def build_breakout_prompt(context: dict, status: dict, breakout: dict) -> tuple[str, str]:
    spike = breakout | {"candles_15m": _candle_rows(breakout["candles_15m"], daily=False)}
    return BREAKOUT_SYSTEM, "\n".join([
        "Mode: BREAKOUT",
        f"Lonjakan: {_dump(spike)}",
        f"Konteks pasar: {_dump(_prompt_context(context))}",
        f"Status bot: {_dump(status)}",
    ])


def build_manage_prompt(context: dict, status: dict, position: dict, trigger: str) -> tuple[str, str]:
    user = "\n".join([
        f"Pemicu: {trigger}",
        f"Posisi: {_dump(position)}",
        f"Konteks pasar: {_dump(_prompt_context(context))}",
        f"Status bot: {_dump(status)}",
    ])
    return MANAGE_SYSTEM, user
