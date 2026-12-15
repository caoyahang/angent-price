WITH online_snap AS (
  SELECT capture_date::date AS cap,
         COUNT(DISTINCT sub_market_name) AS market_count,
         SUM("OTB")::numeric AS online_otb
  FROM public.dynamic_input
  WHERE hotel_id = :hotel_id AND target_date = :stay_date
    AND sub_market_name = ANY(:online_segs)
    AND "OTB" IS NOT NULL
    AND (CAST(:anchor_date AS date) IS NULL OR capture_date::date <= CAST(:anchor_date AS date))
  GROUP BY capture_date::date
)
SELECT cap AS capture_date, market_count, online_otb
FROM online_snap
ORDER BY cap DESC
LIMIT 2
