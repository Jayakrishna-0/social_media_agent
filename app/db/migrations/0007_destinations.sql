-- 0007: Facebook Pages and Slack channels a user can post to, found from their connected accounts.
-- Works like whatsapp_groups (which stays as it is): only places the platform returned can be picked,
-- each user and brand keeps its own list, and "selected" + "enabled" ones receive posts.
-- store_key is "<platform>|<scope>|<destination id>" (scope = the user, or the brand).
-- Which Pages/channels a post or schedule goes to is kept in post_targets / schedule_targets
-- (platform + group_id), next to the WhatsApp groups.
CREATE TABLE destinations (
    store_key       text PRIMARY KEY,
    platform        text NOT NULL,
    destination_id  text NOT NULL,
    user_id         text,
    brand_id        text,
    name            text NOT NULL,
    kind            text NOT NULL DEFAULT 'channel',
    selected        boolean NOT NULL DEFAULT false,
    enabled         boolean NOT NULL DEFAULT true,
    available       boolean NOT NULL DEFAULT true,
    can_post        boolean NOT NULL DEFAULT true,
    problem         text,
    discovered_at   timestamptz NOT NULL DEFAULT now(),
    last_seen_at    timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX destinations_owner ON destinations (user_id, brand_id, platform);
