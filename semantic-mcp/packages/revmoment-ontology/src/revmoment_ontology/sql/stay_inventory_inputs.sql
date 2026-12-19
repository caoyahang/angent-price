SELECT id, "OTB" AS hotel_otb, remaining_rooms, block_available_rooms, house_use_rooms,
       capture_datetime, data_quality_flag
FROM public.dynamic_input
WHERE hotel_id = :hotel_id AND target_date = :stay_date AND capture_date = :capture_day
  AND sub_market_name = :total_market
  AND capture_datetime >= CAST(:day_start AS timestamptz) AT TIME ZONE :source_tz
  AND capture_datetime < CAST(:slot_end AS timestamptz) AT TIME ZONE :source_tz
ORDER BY capture_datetime DESC, id DESC
