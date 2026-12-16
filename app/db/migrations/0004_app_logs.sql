-- 0004: warnings and errors of the app (replaces logs/app.log and logs/errors.log when DATABASE_URL is
-- set; everything still goes to the console). Rows older than APP_LOGS_RETENTION_DAYS are deleted daily.

CREATE TABLE app_logs (
    log_id        bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    created_at    timestamptz NOT NULL DEFAULT now(),
    level         text NOT NULL,                       -- WARNING / ERROR / CRITICAL
    logger        text NOT NULL,                       -- e.g. app.agents.orchestrator
    message       text NOT NULL,                       -- secrets already redacted
    execution_id  text,                                -- the post being worked on, when there is one
    user_id       text
);
CREATE INDEX app_logs_recent ON app_logs (created_at DESC);
CREATE INDEX app_logs_execution ON app_logs (execution_id) WHERE execution_id IS NOT NULL;
