WITH hist AS (
  SELECT target_date,
         MAX(CASE WHEN (target_date - capture_date::date) = :dba THEN "OTB" END) AS otb_d,
         MAX("OTB") AS otb_final
  FROM public.dynamic_input
  WHERE hotel_id = :hotel_id AND sub_market_name = :total_market
    AND target_date < :stay_date AND target_date < CURRENT_DATE
    AND (CAST(:anchor_date AS date) IS NULL OR target_date < CAST(:anchor_date AS date))
  GROUP BY target_date
), online_snap AS (
  SELECT target_date, capture_date::date AS cap, SUM("OTB") AS online_otb
  FROM public.dynamic_input
  WHERE hotel_id = :hotel_id AND sub_market_name = ANY(:online_segs)
    AND target_date < :stay_date AND target_date < CURRENT_DATE
    AND (CAST(:anchor_date AS date) IS NULL OR target_date < CAST(:anchor_date AS date))
  GROUP BY target_date, capture_date::date
), online AS (
  SELECT target_date,
         MAX(online_otb) FILTER (WHERE target_date - cap = :dba) AS ota_d,
         (ARRAY_AGG(online_otb ORDER BY cap DESC))[1] AS ota_final
  FROM online_snap GROUP BY target_date
), team_snap AS (
  SELECT target_date, capture_date::date AS cap, SUM("OTB") AS team_otb
  FROM public.dynamic_input
  WHERE hotel_id = :hotel_id AND sub_market_name = ANY(:team_segs)
    AND target_date < :stay_date AND target_date < CURRENT_DATE
    AND (CAST(:anchor_date AS date) IS NULL OR target_date < CAST(:anchor_date AS date))
  GROUP BY target_date, capture_date::date
), team AS (
  SELECT target_date,
         MAX(team_otb) FILTER (WHERE target_date - cap = :dba) AS team_d,
         (ARRAY_AGG(team_otb ORDER BY cap DESC))[1] AS team_final
  FROM team_snap GROUP BY target_date
)
SELECT h.target_date::text AS target_date, h.otb_d, h.otb_final,
       h.otb_final - h.otb_d AS pickup,
       EXTRACT(ISODOW FROM h.target_date) AS dow,
       o.ota_d, o.ota_final,
       COALESCE(o.ota_final, 0) - COALESCE(o.ota_d, 0) AS ota_pickup,
       t.team_d, t.team_final,
       COALESCE(t.team_final, 0) - COALESCE(t.team_d, 0) AS team_pickup
FROM hist h
LEFT JOIN online o ON o.target_date = h.target_date
LEFT JOIN team t ON t.target_date = h.target_date
WHERE h.otb_d IS NOT NULL AND h.otb_final IS NOT NULL
  AND h.otb_d BETWEEN :lo AND :hi
ORDER BY h.otb_d
