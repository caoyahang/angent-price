SELECT id, full_house_rooms, updated_at, walkin_otb_tier, offline_suppress_params,
       bar_lower_threshold, bar_upper_threshold, calendar_occ_busy_lower
FROM public.threshold_table
WHERE hotel_id = :hotel_id
ORDER BY id DESC
LIMIT 1
