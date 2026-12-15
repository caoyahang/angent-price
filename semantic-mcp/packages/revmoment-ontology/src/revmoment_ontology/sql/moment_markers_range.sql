SELECT id, arrival_date, marker_type, status, ota_platform, anchor_ota_price,
       ota_source_table, ota_source_id, ota_captured_at, marker_snapshot,
       calc_version, marked_by, marked_at, cancelled_by, cancelled_at,
       cancel_reason, created_at, updated_at
FROM public.revenue_moment_marker
WHERE hotel_id = :hotel_id
  AND arrival_date >= :start_date AND arrival_date <= :end_date
ORDER BY arrival_date, marked_at DESC NULLS LAST, id DESC
LIMIT :row_limit
