SELECT id
FROM public.dynamic_input
WHERE hotel_id = :hotel_id
  AND target_date >= :month_start AND target_date <= :month_end
  AND capture_date <= target_date
LIMIT 1
