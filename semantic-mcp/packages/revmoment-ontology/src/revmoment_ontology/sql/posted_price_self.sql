WITH latest AS (
  SELECT MAX(capture_date) AS capture_date
  FROM public.platform_price
  WHERE hotel_id = :hotel_id AND target_date = :stay_date
    AND role = 'self' AND platform = :platform
    AND price IS NOT NULL
    AND (CAST(:as_of AS timestamptz) IS NULL OR captured_at <= CAST(:as_of AS timestamptz))
)
SELECT p.id, p.room_type, p.price, p.list_price, p.capture_date, p.captured_at, p.update_time
FROM public.platform_price p
JOIN latest l ON p.capture_date = l.capture_date
WHERE p.hotel_id = :hotel_id AND p.target_date = :stay_date
  AND p.role = 'self' AND p.platform = :platform
  AND p.price IS NOT NULL
  AND (CAST(:as_of AS timestamptz) IS NULL OR p.captured_at <= CAST(:as_of AS timestamptz))
ORDER BY (p.room_type = 'all') DESC, p.price DESC NULLS LAST, p.id DESC
