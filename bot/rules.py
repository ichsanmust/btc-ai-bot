"""Daftar aturan bot untuk halaman Proses. Nilainya dibaca dari konstanta dan Setting yang dipakai bot, dan
`sync_rules` mencatat setiap perubahan di bot_state (`rules_snapshot`, `rules_log`). Hanya membaca aturan:
tidak ada yang di sini memengaruhi keputusan trading. Token, chat ID, API key, dan alamat server tidak didaftarkan.
Aturan baru wajib ditambahkan ke RULES (dijaga tests/test_rules.py)."""
from __future__ import annotations

import hashlib
from collections.abc import Callable
from dataclasses import dataclass

from sqlalchemy.orm import Session

from bot import broker, decision_report, risk_guard, trailing
from bot.ai import agents, llm, prompts
from bot.engine import breakout, follow, pair, planner, scenario, spike, t1_baseline, trigger_watcher
from bot.market import context, feed, flow
from bot.settings_store import BotSettings, get_state, load_settings, set_state

SNAPSHOT_KEY = "rules_snapshot"
LOG_KEY = "rules_log"
LOG_MAX = 100
LOG_FIELDS = {"ts", "id", "name", "source", "kind", "old", "new"}

GROUPS = ("Entry Agent", "Position Manager", "Risk Guard dan ukuran posisi", "Daily Brake", "Trailing Stop",
          "Paper Broker", "AI Perencana", "Lonjakan", "T1 dan T1-LONG", "Notifikasi lonjakan")
ENTRY, MANAGE, GUARD, BRAKE, TRAIL, PAPER, PLAN, FOLLOW, T1, SPIKE = GROUPS

# Konstanta angka yang hanya urusan teknis, bukan aturan.
NOT_RULES = frozenset({
    "follow.SKIPS_KEPT",  # banyaknya sinyal yang diingat untuk rapor
    "risk_guard.RR_TOLERANCE",  # kelonggaran pembulatan R:R
    "context.H", "context.DAY", "context.ROUND_STEP",  # satuan waktu dan level angka bulat
    "scenario.CANDLE_S",  # panjang candle 15 menit
    "spike.N_15M", "spike.STEP_15M", "spike.H",  # jumlah dan panjang candle
    "breakout.STEP_15M", "breakout.H", "flow.STEP",
})


@dataclass(frozen=True)
class RuleCtx:
    settings: BotSettings
    env: object  # Env yang sedang berlaku


@dataclass(frozen=True)
class Rule:
    id: str
    group: str
    name: str
    source: str  # setting | code | ai
    value: Callable[[RuleCtx], str]
    info: str | None = None  # kosong untuk setting: halaman memakai teks dari halaman Setting
    setting: str | None = None
    covers: tuple[str, ...] = ()  # "modul.KONSTANTA"
    reasons: tuple[str, ...] = ()  # kode penolakan di guard_text.GUARD_REASON_ID


def _num(v) -> str:
    """Angka tanpa nol di belakang dan tanpa notasi ilmiah, dengan koma desimal."""
    return f"{float(v):.10f}".rstrip("0").rstrip(".").replace(".", ",")


def _setting(id: str, group: str, name: str, fmt: str = "{}", reasons: tuple[str, ...] = (),
             from_env: bool = False) -> Rule:
    def value(ctx: RuleCtx) -> str:
        return fmt.format(_num(getattr(ctx.env if from_env else ctx.settings, id)))

    return Rule(id, group, name, "setting", value, setting=id, reasons=reasons)


def _code(id: str, group: str, name: str, value: Callable[[], str], info: str, covers: tuple[str, ...] = (),
          reasons: tuple[str, ...] = ()) -> Rule:
    return Rule(id, group, name, "code", lambda ctx: value(), info, covers=covers, reasons=reasons)


def _prompt(id: str, group: str, name: str, attr: str, info: str) -> Rule:
    def value(ctx: RuleCtx) -> str:
        return hashlib.sha256(getattr(prompts, attr).encode()).hexdigest()[:8]

    return Rule(id, group, name, "ai", value, info)


RULES: tuple[Rule, ...] = (
    # ---- Entry Agent ----------------------------------------------------
    Rule("bot_enabled", ENTRY, "Bot aktif", "setting",
         lambda ctx: "Aktif" if ctx.settings.bot_enabled else "Nonaktif",
         "Bila nonaktif, AI tidak membuat order baru. Order limit yang sudah menunggu masih bisa terisi, posisi AI "
         "yang terbuka tetap dijaga, dan T1 serta T1-LONG tetap jalan.",
         setting="bot_enabled", reasons=("bot_disabled",)),
    Rule("ai_model", ENTRY, "Model AI", "setting", lambda ctx: ctx.settings.llm_model or "belum diatur",
         "Model yang menjawab Entry Agent dan Position Manager. Mengikuti koneksi AI yang aktif di Setting.",
         setting="llm_model"),
    _code("ai_failure", ENTRY, "Jawaban AI gagal",
          lambda: (f"ditunggu {llm.THINKING_TIMEOUT_S} detik ({llm.TIMEOUT_S} bila thinking mati), dicoba maks "
                   f"{agents.ANSWER_TRIES} kali, jeda {agents.RETRY_WAIT_S} detik, peringatan setelah {agents.FAILURE_ALERT} gagal"),
          "Berlaku saat koneksi ke AI gagal atau jawabannya tidak bisa dibaca. Bila tetap gagal, tidak ada entry dan "
          f"posisi terbuka ditahan. Gagal {agents.FAILURE_ALERT} kali berturut-turut mengirim peringatan Telegram, dan kabar lagi saat AI menjawab kembali.",
          covers=("agents.ANSWER_TRIES", "agents.RETRY_WAIT_S", "agents.FAILURE_ALERT")),
    _code("trend_filter", ENTRY, "Filter tren", lambda: "4 jam dan 1 hari harus searah",
          "Kode menilai tren 4 jam dan 1 hari sebelum bertanya ke AI. Bila tidak searah, AI tidak dipanggil, "
          "dan entry yang melawan tren ditolak. Tren 4 jam naik bila harga di atas EMA20 dan EMA20 di atas EMA50. "
          "Tren 1 hari naik bila harga tertinggi dan terendah candle harian terakhir lebih tinggi daripada candle "
          "2 hari sebelumnya. Tren turun kebalikannya.", reasons=("trend_mismatch",)),
    _code("ema_history", ENTRY, "Riwayat untuk EMA", lambda: f"{context.N_EMA} candle",
          "Jumlah candle 1 jam dan 4 jam yang dipakai menghitung EMA untuk AI dan filter tren, supaya EMA200 tidak "
          "meleset.", covers=("context.N_EMA",)),
    _code("hour_catch_up", ENTRY, "Cek per jam setelah restart",
          lambda: f"disusulkan sampai {_num(trigger_watcher.HOUR_CATCH_UP_S / 60)} menit setelah jamnya",
          "Bila bot sedang dimulai ulang di pergantian jam, Trailing Stop, penilaian posisi, dan pencarian entry jam "
          "itu dijalankan begitu harga live datang. Lebih lama dari ini, bot menunggu jam berikutnya.",
          covers=("trigger_watcher.HOUR_CATCH_UP_S",)),
    _prompt("entry_prompt", ENTRY, "Instruksi Entry Agent", "ENTRY_SYSTEM",
            "Instruksi yang dibaca AI saat memutuskan masuk LONG, SHORT, atau tidak masuk. "
            "Sebagian isinya juga dipaksa kode, seperti tren, jarak SL, dan R:R. Sisanya, seperti pemilihan level "
            "harga, hanya dinilai AI."),
    _prompt("reentry_prompt", ENTRY, "Instruksi re-entry", "REENTRY_NOTE",
            "Tambahan instruksi saat AI ditanya lagi setelah stop loss: apakah peluangnya masih ada atau "
            "pasar sudah berbalik."),
    _code("stop_hunt", ENTRY, "Re-entry setelah stop loss", 
          lambda: f"sekali per stop loss, paling cepat {trigger_watcher.STOP_HUNT_MIN_S} detik setelahnya",
          "Bila harga kembali melewati level SL ke arah semula di dalam jendela re-entry, bot mencoba entry sekali "
          "lagi tanpa menunggu cooldown. Hanya bila SL belum digeser melewati harga masuk, bukan Trailing Stop atau ditutup AI. Daily "
          "Brake lain dan filter tren tetap berlaku, dan bila ditahan kesempatan itu hangus.",
          covers=("trigger_watcher.STOP_HUNT_MIN_S",)),
    _setting("reentry_window_minutes", ENTRY, "Jendela re-entry", "{} menit"),
    # ---- Position Manager -------------------------------------------------
    _prompt("manage_prompt", MANAGE, "Instruksi Position Manager", "MANAGE_SYSTEM",
            "Instruksi yang dibaca AI saat menilai posisi terbuka: tahan, tutup, tutup sebagian, perketat SL, "
            "atau lepas TP. Dinilai AI."),
    _code("adverse_move", MANAGE, "Darurat: harga berbalik cepat",
          lambda: f"lebih dari {_num(trigger_watcher.ADVERSE_MOVE_ATR)}\u00d7 ATR 1 jam dalam "
                  f"{_num(trigger_watcher.ADVERSE_WINDOW_S / 60)} menit",
          "Bila harga bergerak melawan posisi sejauh ini dari titik terbaiknya di jendela waktu itu, AI dipanggil "
          "tanpa menunggu jam berikutnya.",
          covers=("trigger_watcher.ADVERSE_MOVE_ATR", "trigger_watcher.ADVERSE_WINDOW_S")),
    _code("near_sl", MANAGE, "Darurat: dekat stop loss",
          lambda: f"tersisa {_num(trigger_watcher.NEAR_SL_FRACTION * 100)}% jarak ke SL",
          "Bila harga tinggal sedekat ini ke SL, AI dipanggil untuk menilai posisi. Tidak berlaku bila SL sudah "
          "di harga masuk atau di sisi untung.", covers=("trigger_watcher.NEAR_SL_FRACTION",)),
    _code("volume_spike", MANAGE, "Darurat: volume melonjak",
          lambda: (f"lebih dari {_num(trigger_watcher.VOLUME_MULT)}\u00d7 rata-rata "
                   f"{trigger_watcher.VOLUME_LOOKBACK} candle 5 menit"),
          "Saat ada posisi AI, volume 5 menit yang jauh di atas biasanya memanggil Position Manager lebih cepat, hanya "
          "bila harganya bergerak melawan posisi. Di pergantian jam, pengecekan per jam yang menilainya.",
          covers=("trigger_watcher.VOLUME_MULT", "trigger_watcher.VOLUME_LOOKBACK")),
    _code("emergency_gap", MANAGE, "Jeda panggilan darurat",
          lambda: f"{_num(trigger_watcher.EMERGENCY_MIN_GAP_S / 60)} menit",
          "Panggilan darurat untuk posisi yang sama diberi jarak minimal ini, supaya AI tidak dipanggil "
          "terus menerus.", covers=("trigger_watcher.EMERGENCY_MIN_GAP_S",)),
    _code("sl_never_widens", MANAGE, "SL tidak boleh melebar", lambda: "hanya boleh diperketat",
          "Stop loss tidak pernah dijauhkan, supaya risiko tidak bertambah. SL baru dari AI juga tidak boleh "
          "melewati harga sekarang.", reasons=("not_tighter", "wrong_side")),
    _code("tighten_distance", MANAGE, "Jarak SL baru dari harga",
          lambda: f"minimal {_num(risk_guard.TIGHTEN_MIN_ATR)}\u00d7 ATR 1 jam",
          "SL yang diperketat AI harus berjarak minimal ini dari harga, supaya tidak tersentuh gerakan kecil. Bila "
          "terlalu dekat, SL digeser ke jarak minimal selama masih mengunci untung dan lolos aturan lain; selain itu "
          "ditolak.",
          covers=("risk_guard.TIGHTEN_MIN_ATR",), reasons=("too_close_to_price",)),
    _code("routine_tighten", MANAGE, "Perketat SL pada cek per jam",
          lambda: (f"untung minimal {_num(risk_guard.ROUTINE_TIGHTEN_MIN_R)}R, SL mengunci lebih dari "
                   f"{_num(risk_guard.BEP_MIN_R)}R"),
          "Pada cek per jam, SL baru boleh diperketat setelah untung cukup dan harus mengunci sebagian untung. "
          "R adalah risiko awal trade, dan cek darurat tidak terkena syarat ini.",
          covers=("risk_guard.ROUTINE_TIGHTEN_MIN_R", "risk_guard.BEP_MIN_R"),
          reasons=("r_too_low", "bep_zone")),
    _code("release_tp", MANAGE, "Lepas take profit",
          lambda: (f"untung minimal {_num(risk_guard.RELEASE_MIN_R)}R, SL mengunci minimal "
                   f"{_num(risk_guard.RELEASE_LOCK_R)}R, sekali per posisi"),
          "AI boleh melepas take profit supaya untung bisa berlanjut. SL langsung dipindah ke sisi untung, "
          "lalu Trailing Stop mengikuti harga. Batas lama posisi tetap berlaku.", covers=("risk_guard.RELEASE_MIN_R", "risk_guard.RELEASE_LOCK_R"),
          reasons=("not_enough_profit", "already_released")),
    _code("partial_close", MANAGE, "Tutup sebagian", lambda: f"{_num(broker.PARTIAL_FRACTION * 100)}%, sekali per posisi",
          "AI boleh menutup sebagian posisi untuk mengamankan hasil, hanya satu kali.",
          covers=("broker.PARTIAL_FRACTION",), reasons=("partial_done",)),
    _code("reverse_disabled", MANAGE, "Balik arah langsung", lambda: "Mati",
          "Setelah menutup posisi, AI tidak bisa langsung membuka arah sebaliknya. Jawaban balik arah dari AI "
          "diabaikan."),
    _code("closed_meanwhile", MANAGE, "Posisi sudah tertutup", lambda: "aksi dibatalkan",
          "Bila posisi tertutup saat AI masih berpikir, aksi dari AI tidak dijalankan.",
          reasons=("trade_closed",)),
    # ---- Risk Guard dan ukuran posisi -------------------------------------
    _setting("risk_per_trade_pct", GUARD, "Risiko per trade", "{}%"),
    _setting("max_leverage", GUARD, "Maks leverage", "{}\u00d7", reasons=("leverage_impossible",)),
    _setting("min_rr", GUARD, "Min R:R", reasons=("rr_too_low",)),
    _code("sl_distance", GUARD, "Jarak SL saat entry",
          lambda: f"{_num(risk_guard.SL_MIN_ATR)} sampai {_num(risk_guard.SL_MAX_ATR)}\u00d7 ATR 1 jam",
          "ATR adalah rata-rata gerak harga per jam. SL yang lebih dekat mudah tersentuh dan yang lebih jauh "
          "membuat target sulit tercapai, jadi keduanya ditolak.",
          covers=("risk_guard.SL_MIN_ATR", "risk_guard.SL_MAX_ATR"), reasons=("sl_too_close", "sl_too_far")),
    _code("level_sides", GUARD, "Arah SL, TP, dan limit", lambda: "harus di sisi yang benar",
          "Untuk LONG, SL di bawah harga masuk, TP di atasnya, dan order limit di bawah harga sekarang. "
          "SHORT sebaliknya.", reasons=("sl_wrong_side", "tp_wrong_side", "limit_wrong_side")),
    _code("market_band", GUARD, "Entry market atau limit",
          lambda: f"market bila jaraknya maks {_num(risk_guard.MARKET_BAND_ATR)}\u00d7 ATR 1 jam",
          "Entry yang dekat harga sekarang langsung dieksekusi, yang lebih jauh menjadi order limit yang menunggu. "
          "Bila R:R di harga sekarang kurang, order limit di harga pilihan AI dicoba.",
          covers=("risk_guard.MARKET_BAND_ATR",)),
    _setting("liq_buffer_pct", GUARD, "Jarak aman likuidasi", "{}%", from_env=True),
    _setting("mmr_fallback", GUARD, "MMR cadangan", from_env=True),
    _code("one_position", GUARD, "Satu posisi per akun", lambda: "1 posisi atau order",
          "Selama akun masih punya posisi atau order yang menunggu, tidak ada entry baru, supaya risiko tidak "
          "menumpuk.", reasons=("trade_active",)),
    _code("period_start", PAPER, "Mulai periode baru", lambda: "semua akun sekaligus",
          "Semua posisi ditutup di harga live dan order yang belum terisi dibatalkan, lalu saldo, Daily Brake, skenario, "
          "dan re-entry dimulai dari awal. Versi baru AI Perencana ikut dimulai bila versi yang berjalan sudah punya "
          "trade. Jawaban AI yang diminta sebelum itu dibuang. Level T1 dan T1-LONG tidak berubah.",
          reasons=("period_started",)),
    _code("price_gap", GUARD, "Harga putus saat AI menjawab", lambda: "jawaban dibatalkan",
          "Jawaban AI dijalankan pada harga berikutnya. Bila data harga sempat putus lebih dari 1 menit sejak AI "
          "ditanya, entry dibatalkan karena dinilai dari harga lama. Untuk posisi yang masih terbuka, "
          "harga selama putus itu diperiksa dulu, lalu AI ditanya ulang dengan data baru.", reasons=("price_gap",)),
    _code("late_price", GUARD, "Harga telat", lambda: f"keputusan ditahan di atas {feed.FEED_LATE_S} detik",
          "Saat transaksi MEXC terlalu ramai, harga bisa sampai terlambat. Entry, perubahan SL, dan tombol manual menunggu "
          "sampai harga terkini. SL dan TP tetap diperiksa berurutan. AI tidak ditanya dari harga yang telat. Bila telatnya "
          "lebih dari 1 menit atau berlangsung lebih dari 1 menit, jawaban AI yang tertahan dibatalkan.", covers=("feed.FEED_LATE_S",)),
    _code("failed_price", GUARD, "Harga gagal diproses", lambda: f"SL dan order menunggu paling lama {feed.FAILED_HOLD_S} detik",
          "Bila sebuah akun gagal memproses harga, misalnya database mati sebentar, masa itu diperiksa ulang dari candle "
          "1 menit dengan SL dan TP yang lama. Perubahan SL otomatis, jawaban AI, entry di candle 15 menit, level T1 akun itu, dan "
          "periode baru menunggu pemeriksaannya. Akun lain tetap jalan, kecuali Lonjakan dan AI Perencana yang bergantian di "
          "candle 15 menit.", covers=("feed.FAILED_HOLD_S",)),
    _code("valid_data", GUARD, "Angka harus lengkap", lambda: "harga dan ATR tersedia",
          "Order atau perubahan SL ditolak bila angkanya tidak valid atau ATR 1 jam belum tersedia.",
          reasons=("invalid_number", "atr_unavailable")),
    # ---- Daily Brake ------------------------------------------------------
    _setting("max_entries_per_day", BRAKE, "Maks entry per hari", reasons=("max_entries",)),
    _setting("max_losing_streak", BRAKE, "Maks rugi berturut", reasons=("losing_streak",)),
    _setting("max_daily_loss_pct", BRAKE, "Maks rugi harian", "{}%", reasons=("daily_loss",)),
    _setting("sl_cooldown_minutes", BRAKE, "Cooldown setelah SL", "{} menit", reasons=("sl_cooldown",)),
    # ---- Trailing Stop ----------------------------------------------------
    _code("trail_after_release", TRAIL, "Kapan Trailing Stop aktif", lambda: "setelah TP dilepas",
          "SL hanya digeser otomatis setelah Position Manager melepas take profit."),
    _code("trail_distance", TRAIL, "Jarak Trailing Stop", lambda: f"{_num(trailing.TRAIL_ATR)}\u00d7 ATR 1 jam",
          "Setiap candle 1 jam tutup, SL digeser mendekati harga terbaik dengan jarak ini. SL tidak pernah "
          "dilonggarkan.", covers=("trailing.TRAIL_ATR",)),
    # ---- Paper Broker -----------------------------------------------------
    _code("limit_ttl", PAPER, "Umur order limit", lambda: f"{_num(broker.LIMIT_TTL / 3600)} jam",
          "Order limit yang belum terisi setelah selama ini dibatalkan.", covers=("broker.LIMIT_TTL",)),
    _code("manual_close", PAPER, "Tutup manual", lambda: "hanya posisi AI",
          "Pemilik bisa menutup posisi AI atau membatalkan order limitnya dari Dashboard, di harga pasar dengan fee dan "
          "slippage biasa. Tidak memicu jeda setelah SL atau entry ulang, tetapi hasilnya ikut hitungan Daily Brake."),
    _code("price_source", PAPER, "Harga untuk SL dan TP", lambda: "setiap transaksi di MEXC",
          "SL, TP, dan entry diperiksa pada setiap transaksi yang terjadi, jadi sentuhan singkat ikut dihitung. Bila "
          f"tidak ada transaksi lebih dari {feed.DEAL_SILENT_S} detik, harga ticker yang dipakai."),
    _setting("max_hold_hours", PAPER, "Maks lama posisi", "{} jam"),
    _setting("taker_fee_pct", PAPER, "Fee taker", "{}%", from_env=True),
    _setting("maker_fee_pct", PAPER, "Fee maker", "{}%", from_env=True),
    _setting("slippage_pct", PAPER, "Slippage", "{}%", from_env=True),
    _code("funding", PAPER, "Funding", lambda: "mengikuti MEXC",
          "Biaya funding dihitung ke posisi yang terbuka saat jadwalnya tiba, bisa menambah atau mengurangi hasil."),
    _code("pessimistic_recovery", PAPER, "SL didahulukan setelah bot mati", lambda: "SL menang atas TP",
          "Saat mengejar data yang terlewat, candle 1 menit yang menyentuh SL dan TP sekaligus dianggap kena SL, "
          "supaya hasil simulasi tidak terlalu bagus."),
    _setting("paper_start_equity", PAPER, "Equity awal paper", "{} USDT"),
    # ---- AI Perencana -----------------------------------------------------
    Rule("planner_enabled", PLAN, "AI Perencana aktif", "setting",
         lambda ctx: "Aktif" if ctx.settings.planner_enabled else "Nonaktif",
         "Bila nonaktif, skenario dihapus dan tidak ada entry baru atau tambahan posisi. Posisi yang terbuka tetap "
         "dijaga. Akun ini juga berhenti bila Bot aktif dimatikan.",
         setting="planner_enabled", reasons=("planner_disabled",)),
    _code("plan_schedule", PLAN, "Kapan AI ditanya",
          lambda: (f"tiap jam, atau saat harga bergerak lebih dari {_num(planner.REPLAN_MOVE_ATR)}\u00d7 ATR 1 jam, jeda "
                   f"{_num(planner.REPLAN_MIN_GAP_S / 60)} menit"),
          "Rencana hanya diminta saat akun ini tidak punya posisi. Gerak harga tidak meminta rencana baru selama ada "
          "skenario yang menunggu konfirmasi, dan jawabannya dibuang bila zona tersentuh saat AI menjawab. Skenario tetap berlaku setelah bot "
          "dimulai ulang atau harga putus: harga yang terlewat diperiksa dari candle 1 menit. Bila konfirmasinya "
          "terlewat atau candle-nya tidak lengkap, skenario dihapus. Tanpa skenario, rencana diminta pada batas 15 "
          "menit berikutnya. Bila ada posisi, AI dipanggil tiap 15 menit untuk mengelolanya.",
          covers=("planner.REPLAN_MOVE_ATR", "planner.REPLAN_MIN_GAP_S"), reasons=("scenario_armed",)),
    _setting("planner_risk_pct", PLAN, "Risiko per trade AI Perencana", "{}%"),
    _setting("planner_max_entries", PLAN, "Maks entry per hari AI Perencana"),
    _setting("planner_max_losing_streak", PLAN, "Maks rugi berturut AI Perencana"),
    _setting("combined_risk_pct", PLAN, "Risiko gabungan maks", "{}%", reasons=("combined_risk",)),
    _code("combined_risk_rule", PLAN, "Risiko gabungan dengan Lonjakan",
          lambda: f"posisi kedua dikecilkan, ditolak bila sisanya di bawah {_num(risk_guard.RISK_MIN_PCT)}%",
          "Risiko posisi yang terbuka di AI Perencana dan Lonjakan dijumlahkan, arah apa pun: rugi bila SL sekarang kena, "
          "dibagi saldo akun itu. SL di harga masuk atau lebih baik berarti nol. Posisi baru memakai yang terkecil antara "
          "risiko per trade akunnya dan sisa batas gabungan. Tambah posisi tidak dibatasi, karena SL-nya mengunci untung. "
          "Akun AI, T1, dan T1-LONG tidak ikut dihitung.", covers=("risk_guard.RISK_MIN_PCT",)),
    _code("plan_warn", PLAN, "Peringatan total rugi", lambda: f"total hasil {_num(pair.WARN_TOTAL_R)}R",
          "Telegram mengabarkan sekali per versi, di AI Perencana dan di Lonjakan masing-masing. Bot tetap membuka "
          "posisi: yang menahan entry hanya Daily Brake, yang dihitung ulang setiap hari.",
          covers=("pair.WARN_TOTAL_R",)),
    _code("plan_same_candle", PLAN, "Satu gerak tidak dibeli dua kali", lambda: "skenario searah di candle yang sama ditolak",
          "Bila Lonjakan baru masuk di candle 15 menit ini dan candle yang sama mengonfirmasi skenario searah, skenario itu "
          "diakhiri dan rencana baru diminta. Skenario yang belum terkonfirmasi tetap menunggu.",
          reasons=("spike_same_candle",)),
    _code("plan_review", PLAN, "Pengingat penilaian", lambda: f"setelah {planner.REVIEW_TRADES} trade skenario",
          "Telegram mengingatkan sekali per versi bahwa sudah cukup trade untuk menilai metode ini diteruskan atau "
          "dihentikan.",
          covers=("planner.REVIEW_TRADES",)),
    _code("plan_report", PLAN, "Rapor keputusan",
          lambda: f"skenario dipantau {_num(decision_report.WATCH_S / 3600)} jam, gerak {_num(decision_report.SLOW_MOVE_PCT)}% dalam 24 jam",
          f"Hanya untuk halaman Performa, tidak memengaruhi trading. Skenario yang dibuang dinilai seolah tetap berlaku, dan "
          f"dibandingkan dengan aturan tanpa AI di support dan resistance terdekat. Rally dan crash dinilai "
          f"{_num(decision_report.MOVE_WAIT_S / 3600)} jam setelah terdeteksi. Disimpulkan setelah "
          f"{decision_report.MIN_RESULTS} hasil per kelompok. Dihitung per versi AI Perencana: skenario ikut versi yang menulisnya."),
    _code("plan_target_rr", PLAN, "Target R:R untuk AI", lambda: f"Min R:R ditambah {_num(planner.TARGET_RR_MARGIN)}",
          "AI diminta menulis TP sedikit lebih jauh dari batas, karena harga masuk bisa bergeser dari harga konfirmasi.",
          covers=("planner.TARGET_RR_MARGIN",)),
    _code("plan_against_spike", PLAN, "Tidak melawan lonjakan", lambda: f"{_num(spike.BLOCK_S / 3600)} jam",
          "Setelah lonjakan naik, SHORT ditolak; setelah lonjakan turun, LONG ditolak. Syarat lonjakannya sama dengan "
          "notifikasi lonjakan, dihitung dari lonjakan terakhir, dan diperiksa saat rencana ditulis serta tiap candle 15 "
          "menit tutup. Posisi yang sudah terbuka ditutup hanya bila akun Lonjakan masuk searah lonjakan itu.",
          covers=("spike.BLOCK_S",), reasons=("against_spike",)),
    _code("plan_weak_breakout", PLAN, "Tolak tembus bervolume lemah",
          lambda: f"volume di bawah {_num(breakout.VOLUME_MIN)}\u00d7 rata-rata {context.VOLUME_AVG_BARS // 96} hari",
          "Skenario AI yang candle konfirmasinya tutup di luar rentang 24 jam ditolak bila volumenya lemah, lalu rencana "
          "baru diminta. Skenario di dalam rentang, termasuk pullback, tidak terkena. Bila candle-nya tidak lengkap, "
          "skenario tetap boleh masuk.", reasons=("breakout_weak_volume",)),
    _code("plan_slip", PLAN, "Cadangan geser harga masuk", lambda: f"{_num(planner.ENTRY_SLIP_ATR)}\u00d7 ATR 1 jam",
          "Candle konfirmasi selalu tutup sedikit melewati harga konfirmasi. AI diminta memberi ruang sebesar ini pada "
          "TP dan batas SL, supaya entry yang sah tidak ditolak karena R:R. Batas Risk Guard sendiri tidak berubah.",
          covers=("planner.ENTRY_SLIP_ATR",)),
    _prompt("plan_prompt", PLAN, "Instruksi AI Perencana", "PLAN_SYSTEM",
            "Instruksi yang dibaca AI saat menulis rencana: skenario baru, teruskan yang lama, atau tidak ada peluang. "
            "Boleh LONG, SHORT, atau dua arah. Filter tren tidak dipakai dan tidak ditunjukkan ke AI."),
    _prompt("plan_manage_prompt", PLAN, "Instruksi pengelolaan posisi", "PLAN_MANAGE_SYSTEM",
            "Instruksi yang dibaca AI tiap 15 menit saat akun ini punya posisi: tahan, tutup, tutup sebagian, "
            "perketat SL, lepas TP, atau tambah posisi."),
    _code("plan_candles", PLAN, "Candle 15 menit untuk AI", lambda: f"{context.PLAN_15M} candle",
          "AI Perencana melihat data yang sama dengan akun AI, ditambah candle 15 menit sebanyak ini dan ringkasan volume.",
          covers=("context.PLAN_15M",)),
    _code("plan_flow", PLAN, "Ringkasan volume untuk AI",
          lambda: f"volume 1 dan 4 jam, delta 1, 4, dan 24 jam, DSS {context.DSS_PERIOD}/{context.DSS_SMOOTH}",
          "Volume dibanding rata-rata 7 hari dan DSS Bressert dihitung dari candle MEXC. Delta (CVD) adalah selisih beli "
          f"dan jual agresif di spot Binance, ditunggu paling lama {flow.TIMEOUT_S} detik. Semuanya hanya bahan "
          "pertimbangan. Yang tidak tersedia dikosongkan dan tidak pernah menahan entry.",
          covers=("context.DSS_PERIOD", "context.DSS_SMOOTH", "flow.TIMEOUT_S")),
    _code("plan_range", PLAN, "Letak harga untuk AI",
          lambda: f"rentang {_num(context.RANGE_15M / 4)} jam, ujungnya {context.RANGE_EDGE_PCT}%",
          "Saat menulis rencana, AI diberi tahu letak harga di rentang ini. Untuk SHORT di dekat dasar atau LONG di dekat "
          "puncak, AI diminta menyebut apa yang mendukung geraknya berlanjut, memasang zona lebih jauh, atau tidak membuat rencana. Kode "
          "tidak menolaknya, supaya rally dan crash tetap bisa diikuti.",
          covers=("context.RANGE_15M", "context.RANGE_EDGE_PCT")),
    _code("plan_recent", PLAN, "Trade terakhir untuk AI",
          lambda: f"{_num(planner.RECENT_S / 3600)} jam terakhir, maks {planner.RECENT_PER_SIDE} per arah",
          "Saat menulis rencana, AI melihat hasil dan letak masuk trade akun ini per arah. Bila belum ada, AI diberi tahu "
          "bahwa itu berarti belum diketahui. SL yang berakhir untung ditulis \"SL untung\", supaya tidak dikira rugi; akun AI "
          "dan Position Manager juga menerimanya begitu. Hanya bahan pertimbangan, bukan syarat masuk.",
          covers=("planner.RECENT_S", "planner.RECENT_PER_SIDE")),
    _code("plan_scenarios", PLAN, "Skenario",
          lambda: f"maks {scenario.MAX_SCENARIOS}, berlaku {_num(scenario.SCENARIO_TTL_S / 3600)} jam",
          "AI menulis skenario lebih dulu: zona entry, harga konfirmasi, SL, TP, dan harga batal. Skenario habis bila "
          "tidak diperpanjang AI selama ini.", covers=("scenario.MAX_SCENARIOS", "scenario.SCENARIO_TTL_S")),
    _code("plan_levels", PLAN, "Zona dan harga skenario",
          lambda: f"zona maks {_num(risk_guard.ZONE_MAX_ATR)}\u00d7 ATR 1 jam, urutan harga harus benar",
          "Untuk LONG, urutannya dari bawah: SL, harga batal, zona, harga konfirmasi, lalu TP. SHORT kebalikannya. "
          "Skenario yang melanggar dibuang. Jarak SL memakai batas yang sama dengan akun AI.",
          covers=("risk_guard.ZONE_MAX_ATR",),
          reasons=("zone_invalid", "zone_too_wide", "confirm_wrong_side", "invalid_level_wrong")),
    _code("plan_confirm", PLAN, "Kapan masuk", lambda: "candle 15 menit tutup melewati harga konfirmasi",
          "Harga harus menyentuh zona dulu, lalu candle 15 menit tutup melewati harga konfirmasi. Kode langsung masuk di "
          "harga pasar tanpa menunggu AI. Bila harga batal tersentuh lebih dulu, skenario berakhir."),
    _code("plan_net_rr", PLAN, "R:R setelah biaya", lambda: "minimal sebesar Min R:R",
          "Berbeda dari akun AI, fee dan slippage dikurangkan dulu. Diperiksa saat skenario ditulis, saat masuk, dan "
          "saat menambah posisi.", reasons=("net_rr_too_low",)),
    _code("plan_add", PLAN, "Tambah posisi",
          lambda: (f"{_num(broker.ADD_FRACTION * 100)}% ukuran awal, sekali, mulai untung "
                   f"{_num(risk_guard.ADD_MIN_R)}R"),
          "AI Perencana boleh menambah posisi yang sudah untung, tidak pernah yang rugi, dan tidak setelah ditutup "
          "sebagian. Akun lain tidak bisa menambah.", covers=("broker.ADD_FRACTION", "risk_guard.ADD_MIN_R"),
          reasons=("add_not_enough_profit", "add_done", "add_after_partial")),
    _code("plan_add_sl", PLAN, "SL setelah posisi ditambah",
          lambda: (f"mengunci minimal {_num(risk_guard.ADD_LOCK_R)}R, maks {_num(risk_guard.ADD_SL_GAP_R)}R dari "
                   "harga"),
          "SL seluruh posisi langsung dipindah saat menambah. Bila SL itu kena, trade tetap untung sekitar 0,25R "
          "sebelum biaya.", covers=("risk_guard.ADD_LOCK_R", "risk_guard.ADD_SL_GAP_R")),
    # ---- Lonjakan ---------------------------------------------------------
    Rule("spike_enabled", FOLLOW, "Akun Lonjakan aktif", "setting",
         lambda ctx: "Aktif" if ctx.settings.spike_enabled else "Nonaktif",
         "Bila nonaktif, tidak ada entry baru dan posisi AI Perencana yang melawan lonjakan tidak ditutup. Posisi yang "
         "terbuka tetap digeser SL-nya. Tidak bergantung pada AI Perencana. Akun ini juga berhenti bila Bot aktif dimatikan.",
         setting="spike_enabled", reasons=("spike_disabled",)),
    _setting("spike_risk_pct", FOLLOW, "Risiko per trade Lonjakan", "{}%"),
    _setting("spike_max_entries", FOLLOW, "Maks entry per hari Lonjakan"),
    _setting("spike_max_losing_streak", FOLLOW, "Maks rugi berturut Lonjakan"),
    _code("plan_spike_entry", FOLLOW, "Ikut lonjakan",
          lambda: f"SL {_num(risk_guard.SPIKE_SL_ATR)}\u00d7 ATR, trailing {_num(pair.SPIKE_TRAIL_R)}\u00d7 risiko awal",
          "Saat lonjakan terdeteksi di candle 15 menit yang baru tutup, kode langsung masuk market searah lonjakan tanpa "
          "bertanya ke AI dan tanpa TP. SL digeser tiap 5 menit mengikuti harga terbaik. AI tidak mengelola posisi ini. "
          "Posisi Lonjakan atau AI Perencana yang melawan lonjakan ditutup dulu, tetapi hanya bila entry barunya boleh: "
          "bila Daily Brake akun ini sudah habis, posisi lama tetap dikelola seperti biasa. Posisi Lonjakan ditutup lebih "
          "dulu. Bila ruginya sendiri yang mencapai batas, tidak ada entry baru dan posisi AI Perencana dibiarkan. Akun "
          "AI tidak terpengaruh.",
          covers=("risk_guard.SPIKE_SL_ATR", "pair.SPIKE_TRAIL_R")),
    _code("plan_volume_entry", FOLLOW, "Ikut tembus volume kuat",
          lambda: (f"volume {breakout.VOLUME_BARS / 4:g} jam minimal {_num(breakout.VOLUME_MIN)}\u00d7 rata-rata "
                   f"{context.VOLUME_AVG_BARS // 96} hari, menembus rentang {breakout.RANGE_BARS // 4} jam"),
          "Bila candle 15 menit tutup di luar rentang itu dengan volume sekuat ini, kode langsung masuk market searah "
          "tembus tanpa bertanya ke AI. SL, trailing, jeda per arah, dan batas lamanya sama dengan ikut lonjakan. Bila "
          "akun ini sudah punya posisi, tembus itu dilewati. Posisi AI Perencana tidak pernah ditutup karena ini, jadi "
          "kedua akun bisa berlawanan arah. Tidak berlaku melawan lonjakan yang masih ditahan, dan tidak berlaku bila "
          "candle 7 hari tidak lengkap.",
          covers=("breakout.VOLUME_MIN", "breakout.VOLUME_BARS", "breakout.RANGE_BARS", "context.VOLUME_AVG_BARS")),
    _code("plan_spike_limits", FOLLOW, "Batas ikut lonjakan",
          lambda: f"1 entry per arah tiap {_num(follow.SPIKE_EVERY_S / 3600)} jam, paling lama {follow.SPIKE_HOLD_H} jam",
          "Posisi yang belum kena SL ditutup di batas waktunya. Berlaku juga untuk ikut tembus volume, dan jedanya "
          "dihitung bersama. Sinyal yang baru diperiksa lebih dari "
          f"{_num(follow.SPIKE_LATE_S / 60)} menit setelah candle-nya tutup tidak dikejar.",
          covers=("follow.SPIKE_LATE_S", "follow.SPIKE_EVERY_S", "follow.SPIKE_HOLD_H")),
    _code("follow_old", FOLLOW, "Posisi lonjakan lama", lambda: "tetap di AI Perencana sampai selesai",
          "Posisi ikut lonjakan yang dibuka AI Perencana sebelum akun ini ada tetap digeser SL-nya di sana. Selama posisi "
          "itu terbuka, akun ini hanya masuk pada lonjakan yang berlawanan, setelah posisi lama itu ditutup."),
    # ---- T1 dan T1-LONG ---------------------------------------------------
    _code("t1_breakout", T1, "Aturan masuk dan keluar T1",
          lambda: (f"tembus {t1_baseline.T1_PARAMS['channel']} candle 4 jam, SL "
                   f"{_num(t1_baseline.T1_PARAMS['sl_atr'])}\u00d7 ATR 4 jam, TP "
                   f"{_num(t1_baseline.T1_PARAMS['tp_r'])}R, maks "
                   f"{_num(t1_baseline.T1_PARAMS['max_hours'] / 24)} hari"),
          "T1 masuk saat harga menembus harga tertinggi atau terendah dari sejumlah candle 4 jam terakhir. "
          "Setelah posisinya selesai, T1 menunggu candle 4 jam berikutnya, juga bila bot di-restart. "
          "Ini pembanding untuk hasil AI.", covers=("t1_baseline.T1_PARAMS",)),
    _code("t1_risk", T1, "Risiko per trade T1", lambda: f"{_num(t1_baseline.T1_RISK_PCT)}%",
          "T1 dan T1-LONG memakai risiko tetap ini, tidak mengikuti Setting Risiko per trade. Maks leverage, fee, dan "
          "slippage dari Setting tetap diikuti.",
          covers=("t1_baseline.T1_RISK_PCT",)),
    _code("t1_no_ai", T1, "Jalan tanpa AI", lambda: "tanpa AI dan tanpa Daily Brake",
          "T1 dan T1-LONG murni dijalankan kode, supaya jadi pembanding yang tetap. Keduanya tetap jalan walau "
          "bot dinonaktifkan."),
    _code("t1l_long_only", T1, "Arah T1-LONG", lambda: "hanya LONG",
          "T1-LONG memakai aturan T1 tetapi tidak pernah membuka SHORT."),
    # ---- Notifikasi lonjakan ----------------------------------------------
    _code("spike_move", SPIKE, "Syarat lonjakan",
          lambda: (f"lebih dari {_num(spike.MOVE_ATR)}\u00d7 ATR dalam {_num(spike.MOVE_BARS / 4)} jam, menembus "
                   f"rentang {_num(spike.RANGE_BARS / 4)} jam"),
          "Bila harga bergerak sangat cepat dan menembus harga tertinggi atau terendah sebelumnya, Telegram "
          "mengirim info. AI tidak dipanggil. Akun Lonjakan memakai syarat yang sama untuk masuk.",
          covers=("spike.MOVE_ATR", "spike.MOVE_BARS", "spike.RANGE_BARS")),
    _code("spike_cooldown", SPIKE, "Jeda notifikasi lonjakan",
          lambda: f"{_num(spike.COOLDOWN_S / 3600)} jam per arah",
          "Satu lonjakan cukup satu pesan, jadi arah yang sama diberi jeda.", covers=("spike.COOLDOWN_S",)),
)


def snapshot(ctx: RuleCtx) -> dict[str, dict]:
    return {r.id: {"name": r.name, "value": r.value(ctx), "source": r.source} for r in RULES}


def diff(old: dict, new: dict, now: int) -> list[dict]:
    def change(id: str, rule: dict, kind: str, before: str | None, after: str | None) -> dict:
        return {"ts": now, "id": id, "name": rule["name"], "source": rule["source"], "kind": kind,
                "old": before, "new": after}

    out = []
    for id, rule in new.items():
        if id not in old:
            out.append(change(id, rule, "new", None, rule["value"]))
        elif old[id]["value"] != rule["value"]:
            out.append(change(id, rule, "changed", old[id]["value"], rule["value"]))
    out += [change(id, rule, "removed", rule["value"], None) for id, rule in old.items() if id not in new]
    return out


def event_text(change: dict) -> str:
    name = change["name"]
    if change["kind"] == "removed":
        return f"{name} dihapus"
    if change["kind"] == "new":
        return f"{name}: aturan baru"
    if change["source"] == "ai":
        return f"{name} berubah"
    return f"{name}: {change['old']} menjadi {change['new']}"


def _stored_snapshot(session: Session) -> dict | None:
    """Snapshot yang rusak dianggap belum ada, supaya sinkron berikutnya menyimpannya ulang."""
    old = get_state(session, SNAPSHOT_KEY)
    ok = isinstance(old, dict) and all(isinstance(r, dict) and {"name", "value", "source"} <= r.keys()
                                       for r in old.values())
    return old if ok else None


def stored_log(session: Session) -> list[dict]:
    log = get_state(session, LOG_KEY)
    return [e for e in log if isinstance(e, dict) and LOG_FIELDS <= e.keys()] if isinstance(log, list) else []


def sync_rules(session: Session, env, now: int) -> list[dict]:
    """Bandingkan nilai semua aturan dengan yang tersimpan, simpan, dan tambahkan bedanya ke log (terbaru dulu).
    Sinkron pertama hanya menyimpan nilai awal."""
    new = snapshot(RuleCtx(load_settings(session), env))
    old = _stored_snapshot(session)
    changes = [] if old is None else diff(old, new, now)
    if old is None or changes:
        set_state(session, LOG_KEY, (changes + stored_log(session))[:LOG_MAX])
    if old != new:
        set_state(session, SNAPSHOT_KEY, new)
    return changes
