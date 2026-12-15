SELECT MIN(arrival_date) AS min_date, MAX(arrival_date) AS max_date
FROM public.rev_moment
WHERE hotel_id = :hotel_id
