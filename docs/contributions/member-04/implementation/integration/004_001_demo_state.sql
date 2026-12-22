-- M4 private demo only. The shared backend database is never opened by this migration.
CREATE TABLE IF NOT EXISTS m4_state (
    singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
    payload TEXT NOT NULL
);
