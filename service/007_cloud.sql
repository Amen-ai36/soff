-- SPEC-M3-CLOUD-001. Run as the owner of the dedicated A read schema.
CREATE TABLE IF NOT EXISTS soff_a_read.batch (
    version text PRIMARY KEY,
    report jsonb NOT NULL,
    total bigint NOT NULL CHECK (total > 0),
    verified boolean NOT NULL DEFAULT false
);
CREATE TABLE IF NOT EXISTS soff_a_read.paper (
    version text REFERENCES soff_a_read.batch,
    work_id text NOT NULL,
    external_id text NOT NULL,
    doi text,
    title text NOT NULL,
    folded text NOT NULL,
    year integer NOT NULL,
    authors text NOT NULL,
    PRIMARY KEY (version, work_id)
);
CREATE INDEX IF NOT EXISTS m3_recent ON soff_a_read.paper(version, year DESC, work_id);
CREATE INDEX IF NOT EXISTS m3_oldest ON soff_a_read.paper(version, year, work_id);
CREATE TABLE IF NOT EXISTS soff_a_read.current_batch (
    scope text PRIMARY KEY CHECK (scope = 'dblp-real'),
    version text NOT NULL REFERENCES soff_a_read.batch
);
GRANT USAGE ON SCHEMA soff_a_read TO soff_a_m3_reader;
GRANT SELECT ON soff_a_read.batch, soff_a_read.paper, soff_a_read.current_batch TO soff_a_m3_reader;
