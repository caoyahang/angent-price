WITH complete_days AS (
    SELECT target_date,
           SUM("OTB") AS rooms,
           ARRAY_AGG(id ORDER BY sub_market_name, id) AS source_ids,
           MAX(capture_datetime) AS capture_datetime
    FROM public.dynamic_input
    WHERE hotel_id = :hotel_id
      AND target_date >= :earliest_stay_date
      AND target_date < :capture_day
      AND EXTRACT(ISODOW FROM target_date) = :weekday
      AND capture_date = target_date - :lead_days
      AND sub_market_name = ANY(:markets)
    GROUP BY target_date
    HAVING COUNT(*) = :market_count
       AND COUNT(DISTINCT sub_market_name) = :market_count
       AND COUNT("OTB") = :market_count
       AND MIN("OTB") >= 0
    ORDER BY target_date DESC
    LIMIT 16
)
SELECT * FROM complete_days ORDER BY target_date DESC
