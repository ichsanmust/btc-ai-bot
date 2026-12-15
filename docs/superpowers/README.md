# Spec dan plan

Hasil brainstorming untuk fitur yang cukup besar disimpan di sini:

- `specs/` berisi dokumen desain: apa yang dibuat dan kenapa. Ditulis setelah desain disetujui.
- `plans/` berisi rencana pengerjaan: bagaimana desain itu dibuat, dipecah jadi task.

Urutannya: brainstorming, lalu spec, lalu plan, lalu eksekusi jadi kode. Perubahan kecil (misalnya satu perbaikan) tidak membuat file di sini; cukup dicatat di [`docs/CHANGELOG.md`](../CHANGELOG.md).

## Status

Setiap spec dan plan punya baris `Status:` di bagian atas, dan tabel di bawah ini harus sama dengan baris itu.

| Status | Arti |
|---|---|
| Draft | sedang ditulis atau belum disetujui |
| Disetujui | sudah disetujui, belum mulai dikerjakan |
| Sedang dikerjakan | eksekusi plan sedang berjalan (sebut task terakhir yang selesai) |
| Selesai | semua task dikerjakan; sebut tanggal dan rentang commit |
| Dibatalkan | tidak jadi dikerjakan; sebut alasannya |

## Daftar

| Tanggal | Topik | Spec | Plan | Status | Commit |
|---|---|---|---|---|---|
| 2026-12-14 | BTC AI Bot (desain revisi 2) | [design](specs/2026-12-14-btc-ai-bot-design.md) | [plan](plans/2026-12-14-btc-ai-bot.md) | Selesai | `9391325..24fdade` |
