SELECT id, sub_market, otb_rooms, capture_date, capture_hour, created_at, updated_at
FROM etl.otb_hourly_snapshots
WHERE hotel_id = :hotel_id AND target_date = :stay_date AND sub_market = :market
  AND ((capture_date = :start_date AND capture_hour = :start_hour)
    OR (capture_date = :end_date AND capture_hour = :end_hour))
ORDER BY capture_date, capture_hour, id
