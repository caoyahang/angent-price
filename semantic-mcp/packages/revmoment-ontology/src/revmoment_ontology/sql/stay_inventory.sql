SELECT id, 'room_type' AS scope, room_type_code, available_rooms, physical_rooms, updated_at,
       include_tentatives_rooms, over_booking_rooms, number_of_block_sales_allowance,
       out_of_order_rooms, out_of_service_rooms
FROM public.room_type_inventory WHERE hotel_id = :hotel_id AND date = :stay_date
UNION ALL
SELECT id, 'hotel', NULL, available_rooms, physical_rooms, NULL,
       include_tentatives_rooms, over_booking_rooms, number_of_block_sales_allowance,
       out_of_order_rooms, out_of_service_rooms
FROM etl.room_inventory WHERE hotel_id = :hotel_id AND date = :stay_date
ORDER BY scope, id
