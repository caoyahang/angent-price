SELECT MAX(target_date) AS target_date
FROM public.platform_traffic
WHERE hotel_id = :hotel_id
