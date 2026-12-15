SELECT id, capture_date, sub_market_name, predicted_room_occupied AS rooms
FROM public.prediction_output
WHERE hotel_id = :hotel_id AND target_date = :stay_date
  AND capture_date <= :anchor_date
  AND sub_market_name IN ('_HOTEL_TOTAL_', '线上散客', '线下散客', '团队')
ORDER BY capture_date DESC, id DESC
LIMIT 200
