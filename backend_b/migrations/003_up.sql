-- B-only publication checkpoint and private evidence metadata.
ALTER TABLE release ALTER COLUMN active SET DEFAULT false;
ALTER TABLE b_search_job ADD COLUMN pending boolean NOT NULL DEFAULT false,
    ADD COLUMN input_hash text, ADD COLUMN source_version text,
    ADD COLUMN event_count bigint, ADD COLUMN last_event bigint, ADD COLUMN type_counts jsonb;
CREATE UNIQUE INDEX b_one_pending ON b_search_job(pending) WHERE pending;
ALTER TABLE evidence ADD COLUMN object_digest text,
    ADD COLUMN hold_reason text CHECK (length(trim(hold_reason)) > 0),
    ADD CONSTRAINT b_single_store CHECK (payload IS NULL OR object_digest IS NULL);
CREATE TABLE b_object_receipt (
    id text PRIMARY KEY, created_at timestamptz NOT NULL DEFAULT now()
);
