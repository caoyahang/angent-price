SELECT capture_date, capture_hour, id, sub_market, otb_rooms, created_at, updated_at
FROM etl.otb_hourly_snapshots
WHERE hotel_id = :hotel_id AND target_date = :stay_date
  AND capture_date = :capture_day AND capture_hour = :capture_hour
ORDER BY sub_market, id
