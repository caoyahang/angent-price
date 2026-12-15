SELECT matched_date, match_method, match_type
FROM public.historical_date_matching
WHERE target_date = :target_date
  AND years_back = 1
  AND matched_date IS NOT NULL
LIMIT 1
