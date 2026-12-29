-- Explicit opt-in on a dedicated writable copy of the B ETL store.
BEGIN IMMEDIATE;
CREATE TABLE IF NOT EXISTS b_public_gate (
    singleton INTEGER PRIMARY KEY CHECK(singleton=1),
    identity TEXT NOT NULL, epoch INTEGER NOT NULL
);
INSERT OR IGNORE INTO b_public_gate VALUES(1,lower(hex(randomblob(16))),0);
CREATE TRIGGER IF NOT EXISTS b_work_changed AFTER UPDATE ON work
WHEN OLD.active=1 AND (NEW.active<>1 OR NEW.public_fields<>OLD.public_fields OR NEW.fields<>OLD.fields
    OR NEW.simulated<>OLD.simulated OR NEW.work_type<>OLD.work_type OR NEW.work_id<>OLD.work_id)
BEGIN UPDATE b_public_gate SET epoch=epoch+1; END;
CREATE TRIGGER IF NOT EXISTS b_work_removed AFTER DELETE ON work WHEN OLD.active=1
BEGIN UPDATE b_public_gate SET epoch=epoch+1; END;
CREATE TRIGGER IF NOT EXISTS b_observation_lost AFTER UPDATE ON observation
WHEN OLD.withdrawn=0 AND OLD.disposition='valid' AND (NEW.withdrawn<>0 OR NEW.disposition<>'valid'
    OR NEW.work_id IS NOT OLD.work_id OR NEW.source<>OLD.source OR NEW.source_record_id<>OLD.source_record_id)
BEGIN UPDATE b_public_gate SET epoch=epoch+1; END;
CREATE TRIGGER IF NOT EXISTS b_observation_removed AFTER DELETE ON observation
WHEN OLD.withdrawn=0 AND OLD.disposition='valid'
BEGIN UPDATE b_public_gate SET epoch=epoch+1; END;
COMMIT;
