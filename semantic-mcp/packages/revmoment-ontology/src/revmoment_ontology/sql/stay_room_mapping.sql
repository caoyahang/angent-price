SELECT id, hrms_room_type, platform, platform_room_type_id, breakfast, update_time
FROM public.room_type_mapping
WHERE hotel_id = :hotel_id
ORDER BY hrms_room_type, platform, breakfast, id
