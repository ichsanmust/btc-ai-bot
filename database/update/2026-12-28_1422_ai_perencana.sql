-- ai_perencana
-- revision: 0006
-- Catatan migrasi Alembic; dijalankan lewat Alembic, bukan dengan mengimpor file ini.

-- Running upgrade 0005 -> 0006

ALTER TABLE ai_decisions ADD COLUMN account VARCHAR(16) NOT NULL DEFAULT 'AI';

ALTER TABLE trades ADD COLUMN base_price DOUBLE;

ALTER TABLE trades ADD COLUMN added_ts BIGINT;

CREATE TABLE plan_scenarios (
    id INTEGER NOT NULL AUTO_INCREMENT, 
    decision_id INTEGER NOT NULL, 
    ts BIGINT NOT NULL, 
    renewed_ts BIGINT NOT NULL, 
    side VARCHAR(8) NOT NULL, 
    zone_low DOUBLE NOT NULL, 
    zone_high DOUBLE NOT NULL, 
    confirm_price DOUBLE NOT NULL, 
    stop_loss DOUBLE NOT NULL, 
    take_profit DOUBLE NOT NULL, 
    invalid_price DOUBLE NOT NULL, 
    reason TEXT NOT NULL, 
    state VARCHAR(12) NOT NULL, 
    touched_ts BIGINT, 
    ended_ts BIGINT, 
    end_reason VARCHAR(255), 
    trade_id INTEGER, 
    PRIMARY KEY (id)
);

CREATE INDEX ix_plan_scenarios_decision_id ON plan_scenarios (decision_id);

UPDATE alembic_version SET version_num='0006' WHERE alembic_version.version_num = '0005';
