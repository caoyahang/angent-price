WITH RECURSIVE codes(segment_code) AS (
    SELECT segment_code FROM public.hotel_segment_tree
    WHERE hotel_id = :hotel_id AND segment_code = :root_code AND is_active
    UNION
    SELECT c.segment_code FROM public.hotel_segment_tree AS c
    JOIN codes AS s ON c.parent_code = s.segment_code
    WHERE c.hotel_id = :hotel_id AND c.is_active
)
SELECT c.segment_code, c.segment_name, c.parent_code, c.market_codes, c.created_at, c.updated_at
FROM public.hotel_segment_tree AS c
JOIN codes ON codes.segment_code = c.segment_code
WHERE c.hotel_id = :hotel_id AND c.is_active
ORDER BY c.segment_code
