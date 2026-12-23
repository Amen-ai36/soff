CREATE TABLE IF NOT EXISTS etl_deploy_task (
    task_id TEXT PRIMARY KEY REFERENCES etl_task(id),
    dataset TEXT NOT NULL,
    manifest_sha TEXT NOT NULL,
    previous_task_id TEXT REFERENCES etl_deploy_task(task_id),
    revision INTEGER NOT NULL DEFAULT 1,
    updated_at TEXT NOT NULL,
    data_version TEXT,
    failure TEXT
);
CREATE TABLE IF NOT EXISTS etl_deploy_request (
    actor TEXT NOT NULL, operation TEXT NOT NULL, request_key TEXT NOT NULL,
    fingerprint TEXT NOT NULL, result TEXT NOT NULL, created_at INTEGER NOT NULL,
    PRIMARY KEY (actor, operation, request_key)
);
CREATE TABLE IF NOT EXISTS etl_deploy_history (
    task_id TEXT NOT NULL REFERENCES etl_deploy_task(task_id),
    revision INTEGER NOT NULL,
    state TEXT NOT NULL,
    processed_count INTEGER NOT NULL,
    failure TEXT,
    recorded_at TEXT NOT NULL,
    PRIMARY KEY (task_id, revision)
);
CREATE TRIGGER IF NOT EXISTS etl_deploy_record AFTER UPDATE OF revision ON etl_deploy_task
BEGIN
    INSERT INTO etl_deploy_history
    SELECT NEW.task_id,NEW.revision,
        CASE WHEN NEW.failure IS NOT NULL THEN 'FAILED'
             WHEN t.status='SUCCEEDED' AND NEW.data_version IS NULL THEN 'RUNNING'
             WHEN t.status='QUEUED' THEN 'PENDING'
             WHEN t.status='PARTIAL_SUCCESS' THEN 'FAILED'
             WHEN t.status='CANCELLED' THEN 'STOPPED'
             ELSE t.status END,
        t.checkpoint,COALESCE(NEW.failure,t.error),NEW.updated_at
    FROM etl_task t WHERE t.id=NEW.task_id;
END;
CREATE TRIGGER IF NOT EXISTS etl_deploy_revision AFTER UPDATE OF status ON etl_task
WHEN OLD.status <> NEW.status
BEGIN
    UPDATE etl_deploy_task SET revision=revision+1,
        updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE task_id=NEW.id;
END;
