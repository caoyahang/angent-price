SELECT DISTINCT ON (target_date)
  target_date, capture_date, predicted_room_occupied,
  "predicted_OCC" AS "predicted_OCC", predicted_room_revenue,
  "predicted_ADR" AS "predicted_ADR", "predicted_RevPAR" AS "predicted_RevPAR"
FROM public.prediction_output
WHERE hotel_id = :hotel_id AND sub_market_name = :total_market
  AND capture_date <= :today
  AND target_date >= :month_start AND target_date <= :month_end
ORDER BY target_date, capture_date DESC, id DESC
