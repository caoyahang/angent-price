SELECT DISTINCT ON (sub_market_name)
  sub_market_name, capture_date, capture_datetime, "OTB" AS otb
FROM public.dynamic_input
WHERE hotel_id = :hotel_id AND target_date = :stay_date
  AND (CAST(:anchor_date AS date) IS NULL OR capture_date <= CAST(:anchor_date AS date))
ORDER BY sub_market_name, capture_date DESC NULLS LAST,
         capture_datetime DESC NULLS LAST, id DESC
