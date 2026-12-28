"""SQLite 存储：任务账本、观测、规范成果、ID 注册、复核事项、快照与出站事件。

SQLite 只是本地候选实现的存储，不是已批准的公共数据库选型；
设计稿中 PostgreSQL 的 `FOR UPDATE SKIP LOCKED` 在此用条件 UPDATE 代替。
"""
import json
import sqlite3

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS task (
  id TEXT PRIMARY KEY,
  account_id TEXT NOT NULL,
  request_key TEXT NOT NULL,
  source_code TEXT NOT NULL,
  scope_hash TEXT NOT NULL,
  params_hash TEXT NOT NULL,
  manifest_path TEXT NOT NULL,
  manifest_hash TEXT NOT NULL,
  rule_version TEXT NOT NULL,
  mode TEXT NOT NULL DEFAULT 'live',
  status TEXT NOT NULL,
  stage TEXT NOT NULL DEFAULT 'queued',
  version INTEGER NOT NULL DEFAULT 1,
  attempt INTEGER NOT NULL DEFAULT 1,
  auto_retries INTEGER NOT NULL DEFAULT 0,
  checkpoint INTEGER NOT NULL DEFAULT 0,
  batch_no INTEGER NOT NULL DEFAULT 0,
  batch_size INTEGER NOT NULL,
  token INTEGER NOT NULL DEFAULT 0,
  lease_owner TEXT,
  lease_until REAL,
  next_attempt_at REAL,
  error_code TEXT,
  error_message TEXT,
  previous_task_id TEXT,
  counts TEXT NOT NULL DEFAULT '{}',
  data_version INTEGER,
  data_version_code TEXT,
  created_at REAL NOT NULL,
  updated_at REAL NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS task_active_scope ON task (source_code, scope_hash)
  WHERE status IN ('PENDING','RUNNING','RETRY_WAIT','STOPPING');
CREATE TABLE IF NOT EXISTS idempotency (
  account_id TEXT NOT NULL, operation TEXT NOT NULL, request_key TEXT NOT NULL,
  params_hash TEXT NOT NULL, task_id TEXT NOT NULL,
  PRIMARY KEY (account_id, operation, request_key)
);
CREATE TABLE IF NOT EXISTS task_run (
  task_id TEXT NOT NULL, attempt INTEGER NOT NULL, event TEXT NOT NULL,
  detail TEXT, at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS batch_receipt (
  task_id TEXT NOT NULL, batch_no INTEGER NOT NULL, receipt TEXT NOT NULL,
  PRIMARY KEY (task_id, batch_no)
);
CREATE TABLE IF NOT EXISTS observation (
  source TEXT NOT NULL, source_record_id TEXT NOT NULL,
  work_type TEXT NOT NULL, content_hash TEXT NOT NULL, disposition TEXT NOT NULL,
  work_id TEXT, simulated INTEGER NOT NULL, withdrawn INTEGER NOT NULL DEFAULT 0,
  payload TEXT NOT NULL, reasons TEXT NOT NULL DEFAULT '[]', task_id TEXT NOT NULL,
  rule_version TEXT NOT NULL, title_key TEXT, year INTEGER, acquired_at TEXT,
  PRIMARY KEY (source, source_record_id)
);
CREATE INDEX IF NOT EXISTS observation_work ON observation (work_id);
CREATE INDEX IF NOT EXISTS observation_weak ON observation (work_type, title_key, year);
CREATE TABLE IF NOT EXISTS id_registry (
  ns TEXT NOT NULL, value TEXT NOT NULL, work_id TEXT NOT NULL,
  PRIMARY KEY (ns, value)
);
CREATE INDEX IF NOT EXISTS id_registry_work ON id_registry (work_id);
CREATE TABLE IF NOT EXISTS quarantine (
  task_id TEXT NOT NULL, source TEXT NOT NULL, locator TEXT NOT NULL,
  reasons TEXT NOT NULL, payload TEXT NOT NULL,
  PRIMARY KEY (task_id, source, locator)
);
CREATE TABLE IF NOT EXISTS work (
  work_id TEXT PRIMARY KEY, work_type TEXT NOT NULL, simulated INTEGER NOT NULL,
  active INTEGER NOT NULL DEFAULT 1, title_key TEXT, year INTEGER,
  fields TEXT NOT NULL, public_fields TEXT NOT NULL, candidates TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS work_title ON work (work_type, title_key, year);
CREATE TABLE IF NOT EXISTS manual_title (
  work_id TEXT PRIMARY KEY, title TEXT NOT NULL, source_title_key TEXT,
  operator TEXT NOT NULL, reason TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS review (
  id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, source TEXT, source_record_id TEXT,
  work_ids TEXT NOT NULL, detail TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'open',
  task_id TEXT NOT NULL, UNIQUE (kind, source, source_record_id)
);
CREATE TABLE IF NOT EXISTS data_version (
  id INTEGER PRIMARY KEY AUTOINCREMENT, task_id TEXT NOT NULL, status TEXT NOT NULL,
  canonical_real INTEGER NOT NULL, canonical_simulated INTEGER NOT NULL, created_at REAL NOT NULL,
  code TEXT NOT NULL, group_code TEXT NOT NULL, scope_hash TEXT NOT NULL, publish_seq INTEGER NOT NULL,
  input_hash TEXT NOT NULL, rule_version TEXT NOT NULL, snapshot_hash TEXT NOT NULL,
  UNIQUE (group_code, scope_hash, publish_seq)
);
CREATE TABLE IF NOT EXISTS snapshot (
  version_id INTEGER NOT NULL, work_id TEXT NOT NULL, public TEXT NOT NULL,
  PRIMARY KEY (version_id, work_id)
);
CREATE TABLE IF NOT EXISTS work_redirect (
  old_id TEXT PRIMARY KEY, new_id TEXT NOT NULL, operator TEXT NOT NULL, reason TEXT NOT NULL,
  created_at REAL NOT NULL, active INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS work_merge_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT, survivor_id TEXT NOT NULL, merged_id TEXT NOT NULL,
  moved_observations TEXT NOT NULL, moved_ids TEXT NOT NULL, operator TEXT NOT NULL, reason TEXT NOT NULL,
  created_at REAL NOT NULL, undone_at REAL, undone_by TEXT, undo_reason TEXT
);
CREATE TABLE IF NOT EXISTS work_split_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT, source_work_id TEXT NOT NULL, new_work_id TEXT NOT NULL,
  moved_observations TEXT NOT NULL, moved_ids TEXT NOT NULL, operator TEXT NOT NULL, reason TEXT NOT NULL,
  created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS watermark (
  source TEXT PRIMARY KEY, watermark TEXT NOT NULL, task_id TEXT NOT NULL,
  version_id INTEGER, updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS outbox (
  id INTEGER PRIMARY KEY AUTOINCREMENT, version_id INTEGER, work_id TEXT NOT NULL,
  op TEXT NOT NULL, epoch INTEGER NOT NULL
);
"""


def connect(path):
    conn = sqlite3.connect(path, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA journal_mode=WAL" if path != ":memory:" else "PRAGMA journal_mode=MEMORY")
    conn.executescript(SCHEMA)
    return conn


def dumps(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def meta_get(conn, key, default=None):
    row = conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    return row["value"] if row else default


def meta_set(conn, key, value):
    conn.execute("INSERT INTO meta (key,value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                 (key, str(value)))
