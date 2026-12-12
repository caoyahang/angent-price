WITH selected_slot AS (
    SELECT capture_date, capture_hour
    FROM etl.otb_hourly_snapshots
    WHERE hotel_id = :hotel_id AND target_date = :stay_date
      AND (CAST(:capture_date AS DATE) IS NULL OR capture_date = :capture_date)
      AND (CAST(:capture_hour AS INTEGER) IS NULL OR capture_hour = :capture_hour)
    ORDER BY capture_date DESC, capture_hour DESC
    LIMIT 1
)
SELECT slot.capture_date, slot.capture_hour,
       snapshot.id, snapshot.sub_market, snapshot.otb_rooms,
       snapshot.created_at, snapshot.updated_at
FROM selected_slot AS slot
JOIN etl.otb_hourly_snapshots AS snapshot
  ON snapshot.hotel_id = :hotel_id AND snapshot.target_date = :stay_date
 AND snapshot.capture_date = slot.capture_date AND snapshot.capture_hour = slot.capture_hour
ORDER BY snapshot.sub_market, snapshot.id
