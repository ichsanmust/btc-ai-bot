-- rapor_lonjakan
-- revision: 0008
-- Catatan migrasi Alembic; dijalankan lewat Alembic, bukan dengan mengimpor file ini.

-- Running upgrade 0007 -> 0008

ALTER TABLE report_moves ADD COLUMN account VARCHAR(16) NOT NULL DEFAULT 'AIP';

UPDATE alembic_version SET version_num='0008' WHERE alembic_version.version_num = '0007';
