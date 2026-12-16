-- 0003: meaning-based similarity (pgvector, EmbeddingGemma: 768 numbers per text) and keyword search.
--
-- Embeddings are filled in the background after a post is saved (app/embeddings/semantic.py); a row
-- whose text changes gets its embedding cleared by the trigger below, so a stale vector is never used.

ALTER TABLE posts
    ADD COLUMN angle_embedding    vector(768),   -- content_angle
    ADD COLUMN content_embedding  vector(768),   -- content_headline + generated_content
    ADD COLUMN embedding_model    text,
    ADD COLUMN search_tsv tsvector GENERATED ALWAYS AS (
        to_tsvector('english', coalesce(original_topic, '') || ' ' || coalesce(content_angle, '') || ' ' ||
                               coalesce(content_headline, '') || ' ' || coalesce(generated_content, ''))
    ) STORED;

CREATE INDEX posts_angle_embedding ON posts USING hnsw (angle_embedding vector_cosine_ops);
CREATE INDEX posts_content_embedding ON posts USING hnsw (content_embedding vector_cosine_ops);
CREATE INDEX posts_search ON posts USING gin (search_tsv);

CREATE OR REPLACE FUNCTION posts_clear_stale_embeddings() RETURNS trigger AS $$
BEGIN
    IF NEW.content_angle IS DISTINCT FROM OLD.content_angle
       AND NEW.angle_embedding IS NOT DISTINCT FROM OLD.angle_embedding THEN
        NEW.angle_embedding := NULL;
    END IF;
    IF (NEW.generated_content IS DISTINCT FROM OLD.generated_content
        OR NEW.content_headline IS DISTINCT FROM OLD.content_headline)
       AND NEW.content_embedding IS NOT DISTINCT FROM OLD.content_embedding THEN
        NEW.content_embedding := NULL;
    END IF;
    RETURN NEW;
END $$ LANGUAGE plpgsql;
CREATE TRIGGER posts_stale_embeddings BEFORE UPDATE ON posts
    FOR EACH ROW EXECUTE FUNCTION posts_clear_stale_embeddings();

-- Step 3 ideas shown to the user, so a later suggestion never repeats one in other words
CREATE TABLE idea_suggestions (
    idea_id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id          text,
    brand_id         text,
    title            text NOT NULL,
    description      text NOT NULL DEFAULT '',
    angle            text,
    audience         text,
    format           text,
    why_it_works     text,
    embedding        vector(768) NOT NULL,           -- title + angle
    embedding_model  text NOT NULL,
    created_at       timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX idea_suggestions_owner ON idea_suggestions (user_id, brand_id, created_at DESC);
CREATE INDEX idea_suggestions_embedding ON idea_suggestions USING hnsw (embedding vector_cosine_ops);
CREATE INDEX idea_suggestions_title_trgm ON idea_suggestions USING gin (title gin_trgm_ops);

-- Website / user text split into passages: the writer gets the passages relevant to the post
CREATE TABLE brand_knowledge_chunks (
    chunk_id         bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id          text,
    brand_id         text,
    source_url       text NOT NULL,
    chunk_index      integer NOT NULL,
    content          text NOT NULL,
    content_hash     text NOT NULL,
    embedding        vector(768) NOT NULL,
    embedding_model  text NOT NULL,
    search_tsv       tsvector GENERATED ALWAYS AS (to_tsvector('english', content)) STORED,
    fetched_at       timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX brand_knowledge_chunks_unique
    ON brand_knowledge_chunks (coalesce(user_id, ''), coalesce(brand_id, ''), source_url, content_hash);
CREATE INDEX brand_knowledge_chunks_source ON brand_knowledge_chunks (user_id, brand_id, source_url);
CREATE INDEX brand_knowledge_chunks_embedding ON brand_knowledge_chunks USING hnsw (embedding vector_cosine_ops);
CREATE INDEX brand_knowledge_chunks_search ON brand_knowledge_chunks USING gin (search_tsv);
