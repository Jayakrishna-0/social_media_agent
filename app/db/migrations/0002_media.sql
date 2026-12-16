-- 0002: image, video and upload files, stored in the database.
--
-- storage_key is the name the records already use ("generated_images/gen_x.png",
-- "uploads/up_x.png", "generated_videos/exe_x_16x9.mp4"); records point to files by this key.
-- data is kept uncompressed out of line (EXTERNAL): images and videos are already compressed, and
-- Postgres can then read part of a value without decompressing all of it.
-- status / last_used_at / keep_forever / expired_at are for the media retention job (MEDIA_RETENTION_DAYS).

CREATE TABLE media_files (
    media_id      bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    storage_key   text NOT NULL UNIQUE,
    kind          text NOT NULL CHECK (kind IN ('image', 'upload', 'video', 'thumbnail')),
    mime_type     text NOT NULL,
    size_bytes    bigint NOT NULL,
    width         integer,
    height        integer,
    sha256        text NOT NULL,
    user_id       text,
    brand_id      text,
    data          bytea,                               -- NULL once expired
    thumbnail_media_id bigint REFERENCES media_files ON DELETE SET NULL,
    status        text NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'expired')),
    keep_forever  boolean NOT NULL DEFAULT false,
    last_used_at  timestamptz NOT NULL DEFAULT now(),
    expired_at    timestamptz,
    created_at    timestamptz NOT NULL DEFAULT now(),
    CHECK ((status = 'active') = (data IS NOT NULL))
);
ALTER TABLE media_files ALTER COLUMN data SET STORAGE EXTERNAL;

CREATE INDEX media_files_owner ON media_files (user_id, brand_id, created_at DESC);
CREATE INDEX media_files_sha ON media_files (sha256);
-- what the retention job scans
CREATE INDEX media_files_expiry ON media_files (last_used_at) WHERE status = 'active' AND NOT keep_forever;
