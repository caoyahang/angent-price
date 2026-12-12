SELECT id, updated_at, full_house_rooms, calendar_occ_busy_lower,
       bar_lower_threshold, bar_upper_threshold, walkin_otb_tier
FROM public.threshold_table
WHERE hotel_id = :hotel_id
ORDER BY id
