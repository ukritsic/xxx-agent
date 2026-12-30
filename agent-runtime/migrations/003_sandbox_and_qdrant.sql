-- Spreadsheets are now read in the sandbox, and text is searched in Qdrant. Every file is
-- ingested again from its original, so nothing has to be uploaded a second time.
ALTER TABLE files DROP CONSTRAINT files_kind_check;
ALTER TABLE files ADD CONSTRAINT files_kind_check CHECK (kind IN ('pdf', 'text', 'excel', 'csv'));

WITH again AS (
    UPDATE files SET status = 'queued', capabilities = '{}', details = '{}'
    WHERE status = 'ready' RETURNING id
)
INSERT INTO jobs (kind, ref_id) SELECT 'ingest', id FROM again;
