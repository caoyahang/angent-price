SELECT DISTINCT ON (date)
  id, date, sub_market_name, room_occupied,
  "OCC" AS occ, bad_rooms, room_revenue,
  "ADR" AS adr, "RevPAR" AS revpar,
  meal_revenue, total_revenue, available_rooms,
  budget_revenue, budget_adr, budget_revpar, budget_occ, budget_room_occupied
FROM public.static_data
WHERE hotel_id = :hotel_id AND sub_market_name = :total_market
  AND date >= :start_date AND date <= :end_date
ORDER BY date, id DESC
