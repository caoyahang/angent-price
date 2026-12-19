-- Execute transactionally as schema owner. Local grants are applied separately.
CREATE SCHEMA IF NOT EXISTS decision;
CREATE SCHEMA IF NOT EXISTS audit;
CREATE TABLE decision.decision_run (
 decision_id uuid PRIMARY KEY, actor text NOT NULL, request_id text NOT NULL, request_hash text NOT NULL,
 hotel_id integer NOT NULL, stay_date date NOT NULL, product jsonb NOT NULL, scope_key text NOT NULL,
 decision_as_of timestamptz NOT NULL, mode text NOT NULL CHECK(mode IN ('live','blind','trace','reevaluate','reconciliation')),
 source_env text NOT NULL CHECK(source_env IN ('synthetic','business')),
 trigger_type text NOT NULL, reason text NOT NULL, event_source text, event_id text, versions jsonb NOT NULL,
 prior_decision_id uuid REFERENCES decision.decision_run, supersedes_decision_id uuid REFERENCES decision.decision_run,
 parent_decision_id uuid REFERENCES decision.decision_run, report_only boolean NOT NULL,
 status text NOT NULL DEFAULT 'open' CHECK(status IN ('open','submitted','deferred','completed','cancelled','failed')),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(), closed_at timestamptz,
 manifest jsonb, manifest_hash text, close_reason text, UNIQUE(actor,request_id),
 CHECK((mode IN ('trace','reevaluate'))=(parent_decision_id IS NOT NULL)),
 CHECK((status='open')=(closed_at IS NULL))
);
CREATE INDEX decision_lookup ON decision.decision_run(hotel_id,stay_date,scope_key,created_at);
CREATE UNIQUE INDEX event_once ON decision.decision_run(source_env,scope_key,trigger_type,event_source,event_id)
 WHERE mode='live' AND event_id IS NOT NULL;

CREATE TABLE audit.mcp_call_log (
 call_id uuid PRIMARY KEY, decision_id uuid REFERENCES decision.decision_run, call_seq integer,
 original_call_id uuid REFERENCES audit.mcp_call_log, actor text NOT NULL, tool text NOT NULL, arguments jsonb NOT NULL,
 source_env text NOT NULL, begin_hash text NOT NULL, finish_hash text, versions jsonb NOT NULL,
 status text NOT NULL DEFAULT 'running' CHECK(status IN ('running','succeeded','failed','timeout')),
 started_at timestamptz NOT NULL DEFAULT clock_timestamp(), deadline timestamptz NOT NULL,
 ended_at timestamptz, elapsed_ms integer, error_code text,
 snapshot jsonb, visible jsonb, snapshot_hash text, visible_hash text, fields jsonb,
 UNIQUE(decision_id,call_seq), UNIQUE(decision_id,call_id),
 CHECK((status='running')=(ended_at IS NULL)), CHECK((decision_id IS NULL)=(call_seq IS NULL))
);
CREATE INDEX pending_deadlines ON audit.mcp_call_log(deadline) WHERE status='running';

CREATE TABLE decision.decision_evidence (
 decision_id uuid NOT NULL, evidence_id uuid PRIMARY KEY, call_id uuid NOT NULL, pointer text NOT NULL,
 metric text NOT NULL, value jsonb NOT NULL, metadata jsonb NOT NULL,
 UNIQUE(decision_id,call_id,pointer), UNIQUE(decision_id,evidence_id),
 FOREIGN KEY(decision_id,call_id) REFERENCES audit.mcp_call_log(decision_id,call_id)
);
CREATE TABLE decision.decision_judgment (
 decision_id uuid NOT NULL REFERENCES decision.decision_run, judgment_id uuid PRIMARY KEY,
 request_id text NOT NULL, request_hash text NOT NULL, body jsonb NOT NULL,
 UNIQUE(decision_id,request_id), UNIQUE(decision_id,judgment_id)
);
CREATE TABLE decision.decision_candidate (
 decision_id uuid NOT NULL REFERENCES decision.decision_run, candidate_id uuid PRIMARY KEY,
 request_id text NOT NULL, request_hash text NOT NULL, kind text NOT NULL CHECK(kind IN ('baseline','alternative')),
 price numeric(14,2) NOT NULL CHECK(price>0), currency char(3) NOT NULL, body jsonb NOT NULL,
 UNIQUE(decision_id,request_id), UNIQUE(decision_id,candidate_id)
);
CREATE UNIQUE INDEX one_baseline ON decision.decision_candidate(decision_id) WHERE kind='baseline';
CREATE TABLE decision.decision_result (
 decision_id uuid UNIQUE NOT NULL REFERENCES decision.decision_run, result_id uuid PRIMARY KEY,
 request_id text NOT NULL, request_hash text NOT NULL, candidate_id uuid,
 body jsonb NOT NULL, rendered text NOT NULL, content_hash text NOT NULL,
 submitted_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 FOREIGN KEY(decision_id,candidate_id) REFERENCES decision.decision_candidate(decision_id,candidate_id)
);

CREATE FUNCTION decision.guard_archive() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE task_state text;
BEGIN
 IF TG_OP='DELETE' THEN RAISE EXCEPTION 'immutable'; END IF;
 IF TG_TABLE_NAME='decision_run' THEN
   IF TG_OP='INSERT' THEN
     IF NEW.status <> 'open' THEN RAISE EXCEPTION 'invalid initial status'; END IF;
   ELSE
     IF OLD.status <> 'open' OR NEW.status='open' THEN RAISE EXCEPTION 'sealed'; END IF;
     IF EXISTS(SELECT FROM audit.mcp_call_log WHERE decision_id=NEW.decision_id AND status='running')
       THEN RAISE EXCEPTION 'calls_pending'; END IF;
     IF NEW.status IN ('completed','submitted','deferred') AND
       (NEW.manifest_hash IS NULL OR NOT EXISTS(SELECT FROM decision.decision_result WHERE decision_id=NEW.decision_id))
       THEN RAISE EXCEPTION 'incomplete archive'; END IF;
   END IF;
   RETURN NEW;
 END IF;
 IF NEW.decision_id IS NOT NULL THEN
   SELECT status INTO task_state FROM decision.decision_run WHERE decision_id=NEW.decision_id FOR UPDATE;
   IF task_state IS DISTINCT FROM 'open' THEN RAISE EXCEPTION 'sealed'; END IF;
 END IF;
 IF TG_TABLE_NAME='mcp_call_log' THEN
   IF TG_OP='INSERT' AND NEW.status <> 'running' THEN RAISE EXCEPTION 'invalid call'; END IF;
   IF TG_OP='UPDATE' AND (OLD.status <> 'running' OR NEW.status='running') THEN RAISE EXCEPTION 'terminal'; END IF;
 ELSIF TG_OP='UPDATE' THEN RAISE EXCEPTION 'immutable';
 END IF;
 RETURN NEW;
END $$;
DO $$
DECLARE target regclass;
BEGIN
 FOREACH target IN ARRAY ARRAY['decision.decision_run'::regclass,'audit.mcp_call_log'::regclass,
 'decision.decision_evidence'::regclass,'decision.decision_judgment'::regclass,
 'decision.decision_candidate'::regclass,'decision.decision_result'::regclass] LOOP
 EXECUTE format('CREATE TRIGGER guard_archive BEFORE INSERT OR UPDATE OR DELETE ON %s FOR EACH ROW EXECUTE FUNCTION decision.guard_archive()', target);
 END LOOP;
END $$;
