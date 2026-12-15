WITH caps AS (
  SELECT cp.capture_date::date AS cap
  FROM etl.compet_hotel_pricing cp
  JOIN public.hotel_compet_relationship hcr ON hcr.compet_id = cp.compet_id
    AND hcr.hotel_id = :hotel_id AND hcr.is_effect_relate = true
  WHERE cp.target_date = :stay_date
    AND cp."compet_BAR_price" > 0
    AND cp.capture_date::date < CAST(:before_date AS date)
  GROUP BY 1
  ORDER BY 1 DESC
  LIMIT 1
)
SELECT cp.compet_id, cb.compet_hotel_name,
       AVG(cp."compet_BAR_price"::numeric) AS price,
       MIN(cp.capture_date) AS capture_date,
       MAX(cp.capture_date) AS captured_at
FROM etl.compet_hotel_pricing cp
JOIN public.compet_hotel_basic cb ON cb.compet_id = cp.compet_id
JOIN public.hotel_compet_relationship hcr ON hcr.compet_id = cp.compet_id
  AND hcr.hotel_id = :hotel_id AND hcr.is_effect_relate = true
JOIN caps ON caps.cap = cp.capture_date::date
WHERE cp.target_date = :stay_date AND cp."compet_BAR_price" > 0
GROUP BY cp.compet_id, cb.compet_hotel_name
ORDER BY price DESC, cp.compet_id
