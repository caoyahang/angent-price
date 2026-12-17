WITH relations AS (
  SELECT hcr.compet_id,
         hcr.threshold_lc_price_ratio_upper AS upper_threshold,
         hcr.threshold_lc_price_ratio_lower AS lower_threshold,
         cb.compet_hotel_name
  FROM public.hotel_compet_relationship hcr
  JOIN public.compet_hotel_basic cb ON cb.compet_id = hcr.compet_id
  WHERE hcr.hotel_id = :hotel_id AND hcr.is_effect_relate = true
),
ranked AS (
  SELECT pp.competitor_hotel_id AS compet_id,
         pp.target_date,
         pp.price,
         pp.capture_date,
         ROW_NUMBER() OVER (
           PARTITION BY pp.target_date, pp.competitor_hotel_id
           ORDER BY pp.capture_date DESC, pp.id DESC
         ) AS rn
  FROM public.platform_price pp
  JOIN relations r ON r.compet_id = pp.competitor_hotel_id
  WHERE pp.hotel_id = :hotel_id
    AND pp.role = 'competitor'
    AND pp.target_date BETWEEN :start_date AND :end_date
    AND pp.price IS NOT NULL AND pp.price >= 0
    AND (CAST(:as_of AS timestamptz) IS NULL OR pp.capture_date <= CAST(:as_of AS timestamptz))
)
SELECT r.compet_id,
       r.compet_hotel_name,
       rk.target_date,
       MAX(rk.price) FILTER (WHERE rk.rn = 1) AS latest_price,
       MAX(rk.price) FILTER (WHERE rk.rn = 2) AS previous_price,
       MAX(rk.capture_date) FILTER (WHERE rk.rn = 1) AS latest_capture,
       MAX(rk.capture_date) FILTER (WHERE rk.rn = 2) AS previous_capture,
       r.upper_threshold,
       r.lower_threshold
FROM ranked rk
JOIN relations r ON r.compet_id = rk.compet_id
WHERE rk.rn <= 2
GROUP BY r.compet_id, r.compet_hotel_name, rk.target_date, r.upper_threshold, r.lower_threshold
HAVING MAX(rk.price) FILTER (WHERE rk.rn = 1) IS NOT NULL
   AND MAX(rk.price) FILTER (WHERE rk.rn = 2) IS NOT NULL
ORDER BY rk.target_date, r.compet_id
