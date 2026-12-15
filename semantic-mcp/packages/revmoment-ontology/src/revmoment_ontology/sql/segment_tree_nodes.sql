SELECT segment_code, segment_name, parent_code, market_codes
FROM public.hotel_segment_tree
WHERE hotel_id = :hotel_id AND is_active
ORDER BY segment_code
