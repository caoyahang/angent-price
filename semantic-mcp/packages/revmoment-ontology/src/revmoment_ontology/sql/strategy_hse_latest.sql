SELECT "OTB" AS otb, capture_date, capture_datetime
FROM public.dynamic_input
WHERE hotel_id = :hotel_id AND target_date = :stay_date
  AND sub_market_name = 'HSE'
  AND (CAST(:anchor_date AS date) IS NULL OR capture_date::date <= CAST(:anchor_date AS date))
ORDER BY capture_date DESC NULLS LAST, capture_datetime DESC NULLS LAST, id DESC
LIMIT 1
