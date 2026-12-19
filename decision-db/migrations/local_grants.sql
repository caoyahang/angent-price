GRANT UPDATE(status,closed_at,manifest,manifest_hash,close_reason)
 ON decision.decision_run TO revmoment_ai_writer;
GRANT UPDATE(status,ended_at,elapsed_ms,error_code,snapshot,visible,snapshot_hash,visible_hash,fields,finish_hash,versions)
 ON audit.mcp_call_log TO revmoment_ai_writer;
