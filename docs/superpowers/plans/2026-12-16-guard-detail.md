# Pesan penolakan Risk Guard yang informatif — rencana pengerjaan

Status: Selesai, dikerjakan 2026-12-16, commit `12ca85f..8a28885`

**Goal:** Setiap penolakan Risk Guard / Daily Brake menyebut angka sebenarnya, batasnya, dan (bila bisa dihitung) apa yang perlu diubah supaya lolos. Teks yang sama dipakai di Telegram dan web (`guard_text`). **Aturan lolos/tolak tidak berubah.**

**Tech Stack:** Python 3, SQLAlchemy, Alembic (`migrations/versions/`, revisi terakhir `0001`), FastAPI, pytest (`.venv/bin/pytest`).

Pembagian disetujui pemilik repo: T1 dan T2 di usulan awal (keduanya opus) digabung jadi Task 1 karena detail harus dialirkan lewat jalur yang sama; Task 2 = format teks (sonnet); Task 3 = dokumen (haiku).

## Global Constraints

- Keputusan lolos/tolak, urutan pengecekan, dan kode alasan (`rr_too_low`, dst.) **tidak berubah**. Hanya ditambah data angka (`detail`).
- `detail` adalah `dict` JSON-serializable (angka float/int dan string pendek) atau `None`. Kode tanpa detail tetap valid (fallback ke teks lama).
- Antarmuka di bawah dikunci; Task 1 dan Task 2 jalan bersamaan dan hanya boleh bergantung pada ini.

### Kunci `detail` per kode

| Kode | Kunci |
|---|---|
| `rr_too_low` | `rr`, `min_rr`, `order_type` ("MARKET"/"LIMIT"), `entry`, `risk`, `reward`, `atr1h`, `tp_needed` (TP minimal agar R:R ≥ `min_rr`), `side` |
| `sl_too_close`, `sl_too_far` | `sl_dist`, `atr1h`, `atr_mult` (= sl_dist/atr1h), `limit_mult` (0.5 / 3), `limit_dist` (= limit_mult × atr1h), `entry`, `order_type` |
| `sl_wrong_side`, `tp_wrong_side` | `side`, `entry`, `level` (SL atau TP), `order_type` |
| `limit_wrong_side` | `side`, `limit`, `price` |
| `leverage_impossible` | `max_leverage`, `sl_dist_pct` (jarak SL dalam % dari entry) |
| `not_tighter` | `sl_current`, `new_sl`, `side` |
| `wrong_side` | `new_sl`, `price`, `side` |
| `too_close_to_price` | `dist`, `atr1h`, `atr_mult`, `limit_mult` (0.3), `limit_dist` |
| `bep_zone` | `lock_r` (R yang dikunci SL baru), `min_r` (0.25) |
| `not_enough_profit` | `profit_r`, `need_r` (1.5) |
| `max_entries` | `entries`, `max` |
| `losing_streak` | `streak`, `max` |
| `daily_loss` | `pnl_pct` (negatif, % dari equity awal hari), `max_pct` |
| `sl_cooldown` | `remaining_s`, `cooldown_min` |

Awalan balik arah selalu `reverse: <kode>` (dengan titik dua); `detail` sama dengan kode di dalamnya.

### Fungsi yang dikunci

- `bot/guard_text.py`: `explain_guard_reason(raw: str, detail: dict | None = None) -> str` — satu baris untuk web. `guard_lines(raw: str, detail: dict | None = None) -> list[str]` — baris untuk Telegram.
- `bot/notifier.py`: `fmt_rejected(agent, decision, reason, trade_id=None, detail=None)`, `fmt_brakes(reason, detail=None)`.
- `bot/events.py`: `activity(..., guard_reason=None, guard_detail=None)`; `guard_text = explain_guard_reason(guard_reason, guard_detail)`.

## Task 1 — Detail angka dari Risk Guard dan Daily Brake, dialirkan dan disimpan
Tingkat: sulit · Model: opus · File: `bot/risk_guard.py`, `bot/daily_brake.py`, `bot/engine/ai_runner.py`, `bot/ai/agents.py` (`mark`), `bot/models.py`, `migrations/versions/0002_guard_detail.py`, `bot/events.py`, `bot/web/api.py`, tests

- `GuardResult` dapat `detail: dict | None = None`; `_reject(reason, **detail)`. `check_tighten_sl` dan `check_release_tp` mengembalikan `tuple[str, dict] | None` (atau dataclass setara) — sesuaikan semua pemanggil. `brakes_block` mengembalikan `tuple[str, dict] | None` (atau setara) dengan kunci di tabel; `bot_disabled`, `atr_unavailable`, `trade_active`, `trade_closed`, `partial_done` tanpa detail.
- Angka dihitung dari nilai yang sama yang dipakai keputusan (jangan hitung ulang dengan rumus berbeda). `rr_too_low` pada entry MARKET yang dicek ulang sebagai LIMIT: detail dari hasil yang akhirnya dikembalikan.
- `AIDecision.guard_detail` (Text, nullable, JSON) + migrasi Alembic `0002` (down_revision `0001`), bisa jalan di SQLite dan MySQL. `mark(decision_id, status, guard_reason=None, guard_detail=None)`.
- `ai_runner`: detail dialirkan ke `mark`, `_rejected` → `fmt_rejected(..., detail=detail)`, `_brake_notice` → `fmt_brakes(reason, detail)`, dan `activity(..., guard_detail=detail)`. Penolakan balik arah memakai `reverse: <kode>` di semua tempat (perbaiki `f"reverse {reason}"`).
- `bot/web/api.py`: setiap `guard_text` dihitung dengan `explain_guard_reason(d.guard_reason, json.loads(d.guard_detail) if d.guard_detail else None)`; boleh juga mengirim `guard_detail`.
- Sampai Task 2 selesai, `explain_guard_reason`, `fmt_rejected`, `fmt_brakes` mungkin belum menerima `detail`: Task 1 **tidak** mengedit `guard_text.py`/`notifier.py`; tulis test Task 1 untuk risk_guard/daily_brake/penyimpanan, bukan untuk teks.
- Test: untuk setiap kode di tabel, detail berisi kunci yang disebut dengan angka yang benar (contoh `rr_too_low`: entry 100, SL 90, TP 112, min_rr 1.5 → rr 1.2, tp_needed 115); keputusan lolos/tolak semua test lama tetap sama; migrasi naik di SQLite.

## Task 2 — Teks penolakan yang informatif
Tingkat: sedang · Model: sonnet · File: `bot/guard_text.py`, `bot/notifier.py`, `tests/test_guard_text.py`, `tests/test_notifier*.py`

- Implementasikan fungsi yang dikunci. Format (angka harga pakai pemisah ribuan seperti formatter harga yang sudah ada di `notifier.py`; R:R dan R 2 desimal; kelipatan ATR 2 desimal):
  - `rr_too_low`: `R:R 1.20 di bawah minimum 1.50` · `risiko 10 (0.50× ATR 1h), target 12, di harga live 100 (MARKET)` (atau `di entry limit 100 (LIMIT)`) · `supaya lolos: TP minimal 115`.
  - `sl_too_close`: `jarak SL 120 = 0.24× ATR 1h, minimal 0.5× (≥ 250)`; `sl_too_far`: `... maksimal 3× (≤ 1,500)`.
  - `bep_zone`: `SL baru mengunci +0.10R, minimal +0.25R pada cek rutin`.
  - `not_enough_profit`: `profit berjalan +1.10R, perlu ≥ +1.50R untuk melepas TP`.
  - `max_entries`: `entry hari ini 5/5`; `losing_streak`: `rugi berturut 3/3`; `daily_loss`: `PnL hari ini −5.20% (batas −5%)`; `sl_cooldown`: `cooldown setelah SL, sisa 42m (total 60m)`.
  - Kode lain: buat kalimat singkat serupa dari kuncinya.
  - Tanpa detail atau kunci kurang: teks lama (`GUARD_REASON_ID`) seperti sekarang. Kode selalu ditulis di akhir dalam kurung, mis. `(rr_too_low)`. Awalan `reverse: ` → `Balik arah ditolak: ...`.
- `explain_guard_reason`: bagian-bagian digabung dengan ` · ` dalam satu baris. `guard_lines`: baris `Alasan tolak: <kalimat utama> (<kode>)`, lalu `Hitungan: ...` bila ada, lalu `Supaya lolos: ...` bila ada.
- `fmt_rejected` memakai `guard_lines`; `fmt_brakes(reason, detail)` memakai kalimat utama. Tanpa detail, teks Telegram **identik** dengan sekarang (test lama harus lolos).
- Test untuk setiap kode di tabel (dengan dan tanpa detail) dan untuk awalan `reverse: `.

## Task 3 — Dokumen
Tingkat: gampang · Model: haiku · File: `docs/CHANGELOG.md`, status plan ini, tabel `docs/superpowers/README.md`
