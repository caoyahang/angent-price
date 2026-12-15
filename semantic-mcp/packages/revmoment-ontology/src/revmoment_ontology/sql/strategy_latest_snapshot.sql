WITH latest AS (
  SELECT MAX(d.capture_date::date) AS cap
  FROM public.dynamic_input d
  WHERE d.hotel_id = :hotel_id AND d.target_date = :stay_date
    AND (CAST(:anchor_date AS date) IS NULL OR d.capture_date::date <= CAST(:anchor_date AS date))
)
SELECT d.id, d.capture_date, d.capture_datetime, d.sub_market_name, d."OTB" AS otb
FROM public.dynamic_input d
JOIN latest l ON d.capture_date::date = l.cap
WHERE d.hotel_id = :hotel_id AND d.target_date = :stay_date
ORDER BY d.sub_market_name, d.id DESC
