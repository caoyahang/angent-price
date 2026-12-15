SELECT id, date, room_occupied, "OCC" AS occ, room_revenue,
       "ADR" AS adr, "RevPAR" AS revpar
FROM public.static_data
WHERE hotel_id = :hotel_id AND sub_market_name = :total_market
  AND date >= :month_start AND date <= :month_end
ORDER BY date, id
