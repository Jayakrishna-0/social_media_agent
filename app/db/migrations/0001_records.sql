-- 0001: every record the app used to keep in data/*.json.
--
-- Column names match the pydantic field names (app/schemas, app/auth/users.py) so a record maps
-- to a row without renaming. user_id / brand_id stay NULL where the app stores None: a NULL owner
-- is the owner account, a NULL brand is the user's default brand (see app/auth/context.py).
-- Parent -> child links cascade; links between records (post -> topic, post -> schedule, ...) are
-- plain columns, because the app keeps those ids after the other record is deleted.

CREATE EXTENSION IF NOT EXISTS citext;
CREATE EXTENSION IF NOT EXISTS pg_trgm;
CREATE EXTENSION IF NOT EXISTS vector;

CREATE OR REPLACE FUNCTION touch_updated_at() RETURNS trigger AS $$
BEGIN NEW.updated_at = now(); RETURN NEW; END $$ LANGUAGE plpgsql;

-- ---------------------------------------------------------------------------------------------
-- Accounts
-- ---------------------------------------------------------------------------------------------
CREATE TABLE users (
    user_id           text PRIMARY KEY,
    email             citext UNIQUE,
    password_hash     text,
    composio_user_id  text NOT NULL,
    session_version   integer NOT NULL DEFAULT 0,
    email_verified    boolean NOT NULL DEFAULT false,
    created_at        timestamptz NOT NULL DEFAULT now(),
    updated_at        timestamptz NOT NULL DEFAULT now()
);
CREATE TRIGGER users_touch BEFORE UPDATE ON users FOR EACH ROW EXECUTE FUNCTION touch_updated_at();

-- The one live email code of a user (UserRecord.otp_*; times are epoch seconds, as in the app)
CREATE TABLE auth_codes (
    user_id         text PRIMARY KEY REFERENCES users ON DELETE CASCADE,
    otp_hash        text,
    otp_expires_at  double precision NOT NULL DEFAULT 0,
    otp_sent_at     double precision NOT NULL DEFAULT 0,
    otp_attempts    integer NOT NULL DEFAULT 0,
    otp_purpose     text NOT NULL DEFAULT 'verify' CHECK (otp_purpose IN ('verify', 'reset'))
);

-- ---------------------------------------------------------------------------------------------
-- Brands
-- ---------------------------------------------------------------------------------------------
CREATE TABLE brands (
    brand_id          text PRIMARY KEY,
    user_id           text NOT NULL,
    composio_user_id  text,
    is_default        boolean NOT NULL DEFAULT false,
    website_url       text,
    name              text NOT NULL,
    product           text NOT NULL DEFAULT '',
    audience          text NOT NULL DEFAULT '',
    voice             text NOT NULL DEFAULT '',
    avoid             text NOT NULL DEFAULT '',
    competitors       text[] NOT NULL DEFAULT '{}',
    content_pillars   text[] NOT NULL DEFAULT '{}',
    key_facts         text[] NOT NULL DEFAULT '{}',
    use_in_posts      boolean NOT NULL DEFAULT true,
    theme_color       text,
    logo_urls         text[] NOT NULL DEFAULT '{}',
    pillar_cursor     integer NOT NULL DEFAULT 0,
    brand_guide       text,                          -- replaces config/brand.md (not used yet)
    approved_claims   text[] NOT NULL DEFAULT '{}',  -- replaces config/approved_claims.md (not used yet)
    analyzed_at       timestamptz,
    created_at        timestamptz NOT NULL DEFAULT now(),
    updated_at        timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX brands_user ON brands (user_id);
CREATE UNIQUE INDEX brands_one_default ON brands (user_id) WHERE is_default;

-- ---------------------------------------------------------------------------------------------
-- Topics, WhatsApp groups, connector status
-- ---------------------------------------------------------------------------------------------
CREATE TABLE topics (
    topic_id              text PRIMARY KEY,
    user_id               text,
    brand_id              text,
    name                  text NOT NULL,
    topic_key             text NOT NULL,
    description           text,
    source_execution_ids  text[] NOT NULL DEFAULT '{}',
    created_at            timestamptz NOT NULL DEFAULT now(),
    updated_at            timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX topics_owner_key ON topics (user_id, brand_id, topic_key);
CREATE INDEX topics_name_trgm ON topics USING gin (name gin_trgm_ops);

-- store_key is the key the app uses ("<group>" or "<scope>:<group>")
CREATE TABLE whatsapp_groups (
    store_key      text PRIMARY KEY,
    group_id       text NOT NULL,
    user_id        text,
    brand_id       text,
    name           text NOT NULL,
    selected       boolean NOT NULL DEFAULT false,
    enabled        boolean NOT NULL DEFAULT true,
    available      boolean NOT NULL DEFAULT true,
    discovered_at  timestamptz NOT NULL DEFAULT now(),
    last_seen_at   timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX whatsapp_groups_owner ON whatsapp_groups (user_id, brand_id);

-- store_key is "status:<scope>:<platform>" (older rows: "status:<platform>")
CREATE TABLE connector_status (
    store_key             text PRIMARY KEY,
    user_id               text,
    brand_id              text,
    platform              text NOT NULL,
    mode                  text NOT NULL,
    state                 text NOT NULL,
    connected_account_id  text,
    capabilities          jsonb,
    error                 text,
    last_checked          timestamptz NOT NULL DEFAULT now()
);

-- ---------------------------------------------------------------------------------------------
-- Schedules
-- ---------------------------------------------------------------------------------------------
CREATE TABLE schedules (
    schedule_id                 text PRIMARY KEY,
    user_id                     text,
    brand_id                    text,
    source_execution_id         text,
    topic_id                    text,
    original_topic              text NOT NULL,
    topic_key                   text NOT NULL,
    input_type                  text NOT NULL,
    source_content_fingerprint  text,
    uploaded_image              text,
    website_url                 text,
    frequency                   text NOT NULL,
    weekdays                    text[] NOT NULL DEFAULT '{}',
    timezone                    text NOT NULL,
    start_date                  date NOT NULL,
    end_date                    date,
    start_at                    timestamptz,
    end_at                      timestamptz,
    preferences                 jsonb NOT NULL DEFAULT '{}',
    status                      text NOT NULL DEFAULT 'ACTIVE',
    last_execution_id           text,
    last_execution_slot_id      text,
    last_execution_status       text,
    last_execution_at           timestamptz,
    next_execution              timestamptz,
    execution_count             integer NOT NULL DEFAULT 0,
    created_at                  timestamptz NOT NULL DEFAULT now(),
    updated_at                  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX schedules_owner ON schedules (user_id, brand_id);
CREATE INDEX schedules_due ON schedules (next_execution) WHERE status = 'ACTIVE';

CREATE TABLE schedule_slots (
    schedule_id  text NOT NULL REFERENCES schedules ON DELETE CASCADE,
    position     integer NOT NULL,
    slot_id      text NOT NULL,
    time         text NOT NULL,                      -- HH:MM
    PRIMARY KEY (schedule_id, position)
);

-- Where each run posts: one row per platform (group_id NULL) and one per WhatsApp group
CREATE TABLE schedule_targets (
    schedule_id  text NOT NULL REFERENCES schedules ON DELETE CASCADE,
    position     integer NOT NULL,
    platform     text NOT NULL,
    group_id     text,
    PRIMARY KEY (schedule_id, position)
);

-- ---------------------------------------------------------------------------------------------
-- Posts (ExecutionRecord: one row per workflow run)
-- ---------------------------------------------------------------------------------------------
CREATE TABLE posts (
    execution_id          text PRIMARY KEY,
    user_id               text,
    brand_id              text,
    execution_type        text NOT NULL,
    status                text NOT NULL DEFAULT 'PENDING',
    schedule_id           text,
    slot_id               text,
    source_execution_id   text,
    topic_id              text,
    original_topic        text,
    topic_key             text,
    input_type            text NOT NULL,
    website_url           text,
    website_title         text,
    content_angle         text,
    angle_reserved_at     timestamptz,
    generated_content     text,
    content_headline      text,
    content_fingerprint   text,
    content_approved      boolean NOT NULL DEFAULT false,
    content_description   text,
    content_descriptions  jsonb NOT NULL DEFAULT '{}',
    content_version_id    text,                     -- id of the text version in use
    caption               text,
    whatsapp_message      text,
    instagram_caption     text,
    twitter_text          text,
    hashtags              text[] NOT NULL DEFAULT '{}',
    image_status          text,
    image_path            text,
    image_variants        jsonb NOT NULL DEFAULT '{}',
    image_slides          text[] NOT NULL DEFAULT '{}',
    image_version_id      text,                     -- id of the picture in use
    image_provider        text,
    image_model           text,
    image_concept         text,
    image_art_style       text,
    uploaded_image        text,
    preferences           jsonb NOT NULL DEFAULT '{}',
    request_snapshot      jsonb NOT NULL DEFAULT '{}',
    pending_payloads      jsonb,
    pending_schedule      jsonb,
    retry_info            jsonb NOT NULL DEFAULT '{}',
    errors                text[] NOT NULL DEFAULT '{}',
    warnings              text[] NOT NULL DEFAULT '{}',
    recurring_decision    text,
    feed_state            text,
    planned_for           timestamptz,
    scheduled_time        timestamptz,
    created_at            timestamptz NOT NULL DEFAULT now(),
    started_at            timestamptz,
    finished_at           timestamptz,
    updated_at            timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX posts_owner_recent ON posts (user_id, brand_id, created_at DESC);
CREATE INDEX posts_topic ON posts (topic_key, created_at DESC);
CREATE INDEX posts_schedule ON posts (schedule_id, created_at DESC) WHERE schedule_id IS NOT NULL;
CREATE INDEX posts_feed_due ON posts (planned_for) WHERE feed_state = 'kept';
CREATE INDEX posts_in_flight ON posts (status) WHERE status IN ('PENDING', 'RUNNING');
CREATE INDEX posts_angle_trgm ON posts USING gin (content_angle gin_trgm_ops);

CREATE TABLE post_targets (
    execution_id  text NOT NULL REFERENCES posts ON DELETE CASCADE,
    position      integer NOT NULL,
    platform      text NOT NULL,
    group_id      text,
    PRIMARY KEY (execution_id, position)
);

CREATE TABLE post_steps (
    execution_id  text NOT NULL REFERENCES posts ON DELETE CASCADE,
    position      integer NOT NULL,
    step          text NOT NULL,
    status        text NOT NULL,
    started_at    timestamptz,                      -- for step timing (not recorded yet)
    finished_at   timestamptz,
    error         text,
    PRIMARY KEY (execution_id, step)
);

CREATE TABLE content_versions (
    execution_id       text NOT NULL REFERENCES posts ON DELETE CASCADE,
    position           integer NOT NULL,
    id                 text NOT NULL,
    label              text NOT NULL,
    headline           text,
    body               text,
    caption            text,
    whatsapp_message   text,
    instagram_caption  text,
    twitter_text       text,
    hashtags           text[] NOT NULL DEFAULT '{}',
    description        text,
    created_at         timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (execution_id, position)
);

-- ContentVersion.texts / .descriptions: one row per platform
CREATE TABLE content_version_texts (
    execution_id      text NOT NULL,
    version_position  integer NOT NULL,
    platform          text NOT NULL,
    text              text,
    description       text,
    PRIMARY KEY (execution_id, version_position, platform),
    FOREIGN KEY (execution_id, version_position) REFERENCES content_versions ON DELETE CASCADE
);

CREATE TABLE image_versions (
    execution_id  text NOT NULL REFERENCES posts ON DELETE CASCADE,
    position      integer NOT NULL,
    id            text NOT NULL,
    label         text NOT NULL,
    status        text NOT NULL,
    concept       text,
    alt_text      text,
    provider      text,
    model         text,
    formats       jsonb NOT NULL DEFAULT '{}',
    created_at    timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (execution_id, position)
);

-- The files of one picture version: its main image, a variant per platform, carousel slides
CREATE TABLE image_version_files (
    execution_id      text NOT NULL,
    version_position  integer NOT NULL,
    role              text NOT NULL CHECK (role IN ('main', 'variant', 'slide')),
    platform          text NOT NULL DEFAULT '',     -- variants only
    slide_index       integer NOT NULL DEFAULT 0,   -- slides only
    path              text NOT NULL,
    PRIMARY KEY (execution_id, version_position, role, platform, slide_index),
    FOREIGN KEY (execution_id, version_position) REFERENCES image_versions ON DELETE CASCADE
);

CREATE TABLE post_videos (
    execution_id          text PRIMARY KEY REFERENCES posts ON DELETE CASCADE,
    video_status          text,
    video_path            text,
    video_summary         text,
    video_claims_needing_check text[] NOT NULL DEFAULT '{}',
    video_cost_usd        double precision,
    transcript            text                      -- narration script (not recorded yet)
);

CREATE TABLE research_sources (
    execution_id  text NOT NULL REFERENCES posts ON DELETE CASCADE,
    position      integer NOT NULL,
    fact          text NOT NULL,
    source_url    text,
    source_title  text,
    PRIMARY KEY (execution_id, position)
);

CREATE TABLE post_destinations (
    execution_id        text NOT NULL REFERENCES posts ON DELETE CASCADE,
    position            integer NOT NULL,
    destination_id      text NOT NULL,
    platform            text NOT NULL,
    target_id           text,
    target_name         text,
    status              text NOT NULL DEFAULT 'PENDING',
    external_post_id    text,
    error               text,
    error_kind          text,
    attempts            integer NOT NULL DEFAULT 0,
    needs_verification  boolean NOT NULL DEFAULT false,
    idempotency_key     text NOT NULL DEFAULT '',
    published_at        timestamptz,
    warnings            text[] NOT NULL DEFAULT '{}',
    PRIMARY KEY (execution_id, destination_id)
);
-- one publish per idempotency key, across every post
CREATE UNIQUE INDEX post_destinations_idempotency ON post_destinations (idempotency_key) WHERE idempotency_key <> '';

-- kind: 'step' (token_usage), 'agent' (token_usage_by_agent) or 'total' (total_token_usage)
CREATE TABLE token_usage (
    execution_id   text NOT NULL REFERENCES posts ON DELETE CASCADE,
    kind           text NOT NULL CHECK (kind IN ('step', 'agent', 'total')),
    name           text NOT NULL,
    input_tokens   integer NOT NULL DEFAULT 0,
    output_tokens  integer NOT NULL DEFAULT 0,
    total_tokens   integer NOT NULL DEFAULT 0,
    llm_calls      integer NOT NULL DEFAULT 0,
    PRIMARY KEY (execution_id, kind, name)
);
