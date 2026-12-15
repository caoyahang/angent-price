SELECT id, platform, metric, scope, period, value, captured_at, target_date
FROM public.platform_traffic
WHERE hotel_id = :hotel_id AND target_date = :target_date
  AND (CAST(:platform AS text) IS NULL OR platform = :platform)
  AND (CAST(:scope AS text) IS NULL OR scope = :scope)
  AND (CAST(:period AS text) IS NULL OR period = :period)
  AND (CAST(:metric AS text) IS NULL OR metric = :metric)
ORDER BY platform, metric, scope, period, captured_at DESC NULLS LAST, id DESC
LIMIT :row_limit
