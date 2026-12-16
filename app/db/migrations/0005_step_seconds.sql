-- 0005: how long each workflow step took (ExecutionRecord.step_timings; started_at, finished_at and
-- error were added in 0001 and are now filled in too).
ALTER TABLE post_steps ADD COLUMN seconds double precision;
