-- Do not detach live objects, holds or unfinished publication work.
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM evidence WHERE object_digest IS NOT NULL OR hold_reason IS NOT NULL)
       OR EXISTS (SELECT 1 FROM b_object_receipt)
       OR EXISTS (SELECT 1 FROM b_search_job WHERE pending)
    THEN RAISE EXCEPTION 'Resolve pending jobs and protected evidence before downgrade';
    END IF;
END $$;
DROP TABLE b_object_receipt;
ALTER TABLE release ALTER COLUMN active DROP DEFAULT;
ALTER TABLE evidence DROP CONSTRAINT b_single_store, DROP COLUMN object_digest, DROP COLUMN hold_reason;
DROP INDEX b_one_pending;
ALTER TABLE b_search_job DROP COLUMN pending, DROP COLUMN input_hash,
    DROP COLUMN source_version, DROP COLUMN event_count, DROP COLUMN last_event, DROP COLUMN type_counts;
