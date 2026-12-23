CREATE SCHEMA IF NOT EXISTS soff_a_etl;
CREATE TABLE IF NOT EXISTS soff_a_etl.release (
    data_version text PRIMARY KEY,
    dataset text NOT NULL,
    scope text NOT NULL,
    sequence_no bigint NOT NULL,
    manifest_sha text NOT NULL,
    rule_version text NOT NULL,
    snapshot_sha text NOT NULL,
    quality jsonb NOT NULL,
    archived_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (scope, sequence_no)
);
CREATE TABLE IF NOT EXISTS soff_a_etl.work (
    data_version text REFERENCES soff_a_etl.release,
    work_id text NOT NULL,
    simulated boolean NOT NULL,
    document jsonb NOT NULL,
    PRIMARY KEY (data_version, work_id)
);
CREATE TABLE IF NOT EXISTS soff_a_etl.published (
    scope text PRIMARY KEY,
    data_version text NOT NULL REFERENCES soff_a_etl.release
);
