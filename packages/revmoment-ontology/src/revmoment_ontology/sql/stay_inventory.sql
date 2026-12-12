SELECT id, 'room_type' AS scope, room_type_code, available_rooms, physical_rooms, updated_at
FROM public.room_type_inventory WHERE hotel_id = :hotel_id AND date = :stay_date
UNION ALL
SELECT id, 'hotel', NULL, available_rooms, physical_rooms, NULL
FROM etl.room_inventory WHERE hotel_id = :hotel_id AND date = :stay_date
ORDER BY scope, id
