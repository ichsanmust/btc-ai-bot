-- indeks_web
-- revision: 0009
-- Catatan migrasi Alembic; dijalankan lewat Alembic, bukan dengan mengimpor file ini.

-- Running upgrade 0008 -> 0009

CREATE INDEX ix_ai_decisions_account_ts ON ai_decisions (account, ts);

CREATE INDEX ix_ai_decisions_trade_id ON ai_decisions (trade_id);

CREATE INDEX ix_trade_events_ts ON trade_events (ts);

CREATE INDEX ix_plan_scenarios_state ON plan_scenarios (state);

UPDATE alembic_version SET version_num='0009' WHERE alembic_version.version_num = '0008';
