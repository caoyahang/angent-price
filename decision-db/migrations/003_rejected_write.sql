-- Append-only operational audit. No FK to a possibly absent/unauthorized task.
CREATE TABLE IF NOT EXISTS audit.rejected_write (
 rejection_id uuid PRIMARY KEY,
 rejected_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 actor text NOT NULL, hotel_id integer NOT NULL, source_env text NOT NULL, mode text NOT NULL,
 decision_id uuid, operation text NOT NULL, request_hash text NOT NULL,
 error_code text NOT NULL, refs jsonb NOT NULL CHECK(jsonb_typeof(refs)='array')
);
CREATE INDEX IF NOT EXISTS rejection_by_task ON audit.rejected_write
 (actor,hotel_id,source_env,mode,decision_id,rejected_at DESC);
