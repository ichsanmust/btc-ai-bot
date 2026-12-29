-- rapor_keputusan
-- revision: 0007
-- Catatan migrasi Alembic; dijalankan lewat Alembic, bukan dengan mengimpor file ini.

-- Running upgrade 0006 -> 0007

CREATE TABLE report_trades (
    id INTEGER NOT NULL AUTO_INCREMENT, 
    source VARCHAR(12) NOT NULL, 
    scenario_id INTEGER, 
    side VARCHAR(8) NOT NULL, 
    ts BIGINT NOT NULL, 
    stop_loss DOUBLE NOT NULL, 
    take_profit DOUBLE NOT NULL, 
    entry_ts BIGINT, 
    entry_price DOUBLE, 
    exit_ts BIGINT, 
    r DOUBLE, 
    note VARCHAR(64), 
    PRIMARY KEY (id), 
    UNIQUE (scenario_id)
);

CREATE TABLE report_moves (
    id INTEGER NOT NULL AUTO_INCREMENT, 
    ts BIGINT NOT NULL, 
    start_ts BIGINT NOT NULL, 
    side VARCHAR(8) NOT NULL, 
    pct DOUBLE NOT NULL, 
    kind VARCHAR(8) NOT NULL, 
    result VARCHAR(12) NOT NULL, 
    reason VARCHAR(255), 
    trade_id INTEGER, 
    PRIMARY KEY (id)
);

UPDATE alembic_version SET version_num='0007' WHERE alembic_version.version_num = '0006';
