-- Run using psql as the B schema owner with the target search_path already set.
-- Variables are existing role names supplied by operations. No roles or passwords created.
BEGIN;
GRANT SELECT ON release, work, scholar, b_search_job, account TO :"web";
GRANT SELECT, INSERT, UPDATE, DELETE ON session, rate_bucket, idempotency TO :"web";
GRANT SELECT, INSERT, UPDATE ON claim, portal, display_selection TO :"web";
REVOKE INSERT, UPDATE ON evidence FROM :"web";
GRANT SELECT, INSERT(id,owner,media_type,payload,object_digest), UPDATE(payload,object_digest)
    ON evidence TO :"web";
GRANT SELECT, INSERT ON claim_evidence, governance TO :"web";
GRANT INSERT ON audit TO :"web";
GRANT SELECT, INSERT, DELETE ON b_object_receipt TO :"web";
REVOKE INSERT, UPDATE ON release FROM :"publisher";
GRANT SELECT, INSERT(id,upstream_token,published_at,real_count,simulated_count) ON release TO :"publisher";
GRANT UPDATE (real_count,simulated_count) ON release TO :"publisher";
GRANT SELECT, INSERT ON work, scholar, b_search_job TO :"publisher";
GRANT UPDATE (pending) ON b_search_job TO :"publisher";
GRANT SELECT ON release, work, b_search_job TO :"indexer";
GRANT UPDATE (indexed_at, index_name, pending) ON b_search_job TO :"indexer";
GRANT UPDATE (active) ON release TO :"indexer";
COMMIT;
