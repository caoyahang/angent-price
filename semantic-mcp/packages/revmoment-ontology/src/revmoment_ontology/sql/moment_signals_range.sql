SELECT id, target_date, capture_date, dba, signal_type, direction,
       suggested_action, projection, evidence, confidence, reasoning, model,
       supersedes_id, review_status, rule_verdict, rule_version, created_at
FROM public.rev_signal
WHERE hotel_id = :hotel_id
  AND target_date >= :start_date AND target_date <= :end_date
ORDER BY target_date, capture_date DESC NULLS LAST, id DESC
LIMIT :row_limit
