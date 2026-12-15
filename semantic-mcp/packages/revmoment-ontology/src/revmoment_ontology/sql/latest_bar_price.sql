SELECT "BAR_price" AS bar_price, created_at
FROM public.sys_sugg_price
WHERE hotel_id = :hotel_id AND "BAR_price" > 0
ORDER BY created_at DESC NULLS LAST, id DESC
LIMIT 1
