SELECT p.id, p.competitor_hotel_id, h.compet_hotel_name, p.platform, p.room_type,
       p.price, p.capture_date, p.captured_at, p.update_time
FROM public.platform_price p
LEFT JOIN public.compet_hotel_basic h ON h.compet_id = p.competitor_hotel_id
WHERE p.hotel_id = :hotel_id AND p.target_date = :stay_date AND p.role = 'competitor'
  AND p.capture_date >= :day_start AND p.capture_date < :slot_end
  AND p.captured_at < :slot_end
ORDER BY p.competitor_hotel_id, p.platform, p.room_type, p.captured_at DESC, p.id
