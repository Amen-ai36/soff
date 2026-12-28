-- B-private search outbox. One row per immutable release, including a pre-upgrade active one.
CREATE TABLE b_search_job (
    release_id text PRIMARY KEY REFERENCES release(id) ON DELETE CASCADE,
    indexed_at timestamptz,
    index_name text
);
INSERT INTO b_search_job (release_id) SELECT id FROM release WHERE active;
ALTER TABLE scholar ADD COLUMN name_norm text;
CREATE INDEX b_work_author ON work USING gin ((payload->'author_ids'));
CREATE INDEX b_work_year ON work (release_id, ((payload->>'year')::int) DESC NULLS LAST, id);
CREATE INDEX b_work_type ON work (release_id, (payload->>'type'));
