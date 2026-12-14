SELECT id, segment_code, room_nights, updated_at FROM public.market_segment_budget
WHERE hotel_id = :hotel_id AND budget_date = :stay_date ORDER BY id
