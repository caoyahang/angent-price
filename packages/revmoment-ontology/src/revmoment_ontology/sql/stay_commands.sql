SELECT id, platform, room_type, breakfast, status, price, verified_price, executed_at
FROM public.price_command WHERE hotel_id = :hotel_id AND target_date = :stay_date
  AND executed_at >= :day_start AND executed_at < :slot_end
ORDER BY executed_at DESC, id
