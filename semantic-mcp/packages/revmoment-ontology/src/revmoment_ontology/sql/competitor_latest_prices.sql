SELECT c.compet_hotel_name, cp.price
FROM public.hotel_compet_relationship r
JOIN public.compet_hotel_basic c ON c.compet_id = r.compet_id AND c.is_active = true
LEFT JOIN LATERAL (
  SELECT cp2."compet_BAR_price" AS price
  FROM etl.compet_hotel_pricing cp2
  WHERE cp2.compet_id = r.compet_id AND cp2."compet_BAR_price" > 0
  ORDER BY cp2.capture_date DESC
  LIMIT 1
) cp ON true
WHERE r.hotel_id = :hotel_id AND COALESCE(r.is_effect_relate, true)
ORDER BY c.compet_hotel_name
