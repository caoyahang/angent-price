SELECT id, date, predict_budget_revenue, predict_budget_occ,
       predict_budget_adr, predict_budget_revpar
FROM public.predict_budget_data
WHERE hotel_id = :hotel_id AND date >= :month_start AND date <= :month_end
ORDER BY date, id
