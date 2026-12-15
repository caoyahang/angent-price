WITH latest AS (
  SELECT MAX(capture_date) AS capture_date
  FROM public.platform_price
  WHERE hotel_id = :hotel_id AND target_date = :stay_date
    AND role = 'self' AND platform = :platform
    AND list_price > 0
    AND (CAST(:as_of AS timestamptz) IS NULL OR captured_at <= CAST(:as_of AS timestamptz))
)
SELECT AVG(p.list_price) AS list_price
FROM public.platform_price p
JOIN latest l ON p.capture_date = l.capture_date
WHERE p.hotel_id = :hotel_id AND p.target_date = :stay_date
  AND p.role = 'self' AND p.platform = :platform
  AND p.list_price > 0
  AND (CAST(:as_of AS timestamptz) IS NULL OR p.captured_at <= CAST(:as_of AS timestamptz))
