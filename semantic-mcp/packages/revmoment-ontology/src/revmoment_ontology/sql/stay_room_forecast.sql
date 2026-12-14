SELECT f.id, f.room_type, f.otb_rooms, f.sellable_rooms, f.captured_at, f.update_time,
       t.id AS config_id, t.room_type_name, t.room_count
FROM public.room_type_forecast f
LEFT JOIN public.hotel_room_type t
    ON t.hotel_id = f.hotel_id AND t.room_type_code = f.room_type AND t.is_active IS TRUE
WHERE f.hotel_id = :hotel_id AND f.target_date = :stay_date AND f.capture_date = :capture_day
ORDER BY f.room_type, f.id, t.id
