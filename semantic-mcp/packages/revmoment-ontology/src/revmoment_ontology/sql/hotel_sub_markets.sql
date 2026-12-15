SELECT DISTINCT sub_market_name
FROM public.dynamic_input
WHERE hotel_id = :hotel_id
ORDER BY sub_market_name
