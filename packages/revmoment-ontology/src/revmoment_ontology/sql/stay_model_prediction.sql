SELECT id, sub_market_name, predicted_room_occupied AS rooms, created_at, updated_at
FROM public.prediction_output
WHERE hotel_id = :hotel_id AND target_date = :stay_date
  AND capture_date = :capture_day AND sub_market_name = :total_market
ORDER BY id
