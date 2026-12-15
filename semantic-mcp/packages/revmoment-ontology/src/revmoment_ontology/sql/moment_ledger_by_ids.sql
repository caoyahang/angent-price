SELECT id, marker_id, observation_date, public_pickup_rooms, observed_ota_price,
       anchor_ota_price, price_delta, daily_value, data_quality,
       calculation_detail, calculated_at
FROM public.revenue_moment_daily_ledger
WHERE marker_id = ANY(:marker_ids)
ORDER BY marker_id, observation_date, id
LIMIT :row_limit
