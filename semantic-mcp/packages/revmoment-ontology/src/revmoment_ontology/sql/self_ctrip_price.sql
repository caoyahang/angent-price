SELECT id, ctrip_price, ctrip_list_price, capture_date, update_time
FROM etl.pricing
WHERE hotel_id = :hotel_id AND target_date = :stay_date
  AND capture_date <= :cutoff_local
  AND ctrip_price IS NOT NULL
ORDER BY capture_date DESC NULLS LAST, id DESC
LIMIT 1
