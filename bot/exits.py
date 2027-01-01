"""Cara sebuah trade berakhir: satu daftar untuk broker, notifikasi, dan API. Labelnya di browser ada di
`EXIT` pada bot/web/static/labels.js, dan test menjaga kodenya tetap sama."""

EXIT_TEXT = {
    "SL": "kena SL",
    "TP": "kena TP",
    "TRAIL": "kena trailing stop",
    "LIQUIDATION": "likuidasi",
    "TIME": "batas waktu habis",
    "AI_CLOSE": "ditutup AI",
    "MANUAL": "ditutup manual",
    "SPIKE_FLIP": "ditutup, melawan lonjakan",
    "PERIOD_END": "ditutup, periode baru dimulai",
}
CLOSE_KINDS = tuple(EXIT_TEXT)
