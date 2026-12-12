SELECT id, segment_code, parent_code, segment_name, market_codes, created_at, updated_at
FROM public.hotel_segment_tree
WHERE hotel_id = :hotel_id AND is_active IS TRUE
ORDER BY segment_code, id
