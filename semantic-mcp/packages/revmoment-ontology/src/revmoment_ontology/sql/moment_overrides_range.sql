SELECT id, target_date, signal_type, status, reason, operator, created_at, updated_at
FROM public.revenue_moment_signal_override
WHERE hotel_id = :hotel_id
  AND target_date >= :start_date AND target_date <= :end_date
ORDER BY target_date, id
LIMIT :row_limit
