-- Run using psql as the B schema owner with the target search_path already set.
-- Variables are existing role names supplied by operations. No roles or passwords created.
BEGIN;
GRANT SELECT ON release, work, scholar, b_search_job, account TO :"web";
GRANT SELECT, INSERT, UPDATE, DELETE ON session, rate_bucket, idempotency TO :"web";
GRANT SELECT, INSERT, UPDATE ON claim, portal, evidence, display_selection TO :"web";
GRANT SELECT, INSERT ON claim_evidence, governance TO :"web";
GRANT INSERT ON audit TO :"web";
GRANT SELECT, INSERT, UPDATE ON release TO :"publisher";
GRANT SELECT, INSERT ON work, scholar, b_search_job TO :"publisher";
GRANT SELECT ON release, work, b_search_job TO :"indexer";
GRANT UPDATE (indexed_at, index_name) ON b_search_job TO :"indexer";
COMMIT;
