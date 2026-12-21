-- 0006: media retention counts from when a file was created, not from when it was last used.
-- The retention job now scans active files by created_at, so its index follows.
DROP INDEX IF EXISTS media_files_expiry;
CREATE INDEX media_files_expiry ON media_files (created_at) WHERE status = 'active' AND NOT keep_forever;
