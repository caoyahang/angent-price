SELECT id, capture_date, sub_market_name, empirical_rooms AS rooms, empirical_pickup AS pickup_rooms, created_at, updated_at
FROM public.prediction_empirical_output
WHERE hotel_id = :hotel_id AND target_date = :stay_date AND capture_date = :capture_day
  AND sub_market_name IN (:total_market, '线上散客', '线下散客', '团队')
ORDER BY CASE WHEN sub_market_name = :total_market THEN 0 ELSE 1 END, id
