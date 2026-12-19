-- Enforce for new and updated rows. Never rewrite pre-existing sealed audit history.
DO $$
BEGIN
 IF NOT EXISTS (SELECT FROM pg_constraint WHERE conrelid='decision.decision_run'::regclass
                AND conname='cutoff_before_creation') THEN
   ALTER TABLE decision.decision_run ADD CONSTRAINT cutoff_before_creation
     CHECK (decision_as_of <= created_at) NOT VALID;
 END IF;
END $$;
CREATE INDEX IF NOT EXISTS ordinary_query_lookup ON audit.mcp_call_log
 (actor,source_env,(versions->>'hotel_id'),started_at DESC) WHERE decision_id IS NULL;
CREATE INDEX IF NOT EXISTS open_pricing ON decision.decision_run
 (actor,hotel_id,source_env,stay_date) WHERE status='open' AND mode='live';
