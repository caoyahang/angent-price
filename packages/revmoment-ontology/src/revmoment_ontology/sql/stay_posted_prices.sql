SELECT id, platform, room_type, price, capture_date, captured_at, update_time
FROM public.platform_price
WHERE hotel_id = :hotel_id AND target_date = :stay_date AND role = 'self'
  AND capture_date >= :day_start AND capture_date < :slot_end
  AND captured_at IS NOT NULL AND captured_at < :slot_end
ORDER BY platform, room_type, capture_date DESC, captured_at DESC, id DESC
