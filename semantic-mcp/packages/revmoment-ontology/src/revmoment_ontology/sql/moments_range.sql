SELECT id, arrival_date, moment_time, moment_type, role, ai_price, pre_price,
       final_price, exec_status, reaffirm_count, window_end, context, result,
       value_pool, confidence, calc_method, value_amount, ai_correct, assumptions,
       source_table, source_id, settled_at, created_at
FROM public.rev_moment
WHERE hotel_id = :hotel_id
  AND arrival_date >= :start_date AND arrival_date <= :end_date
ORDER BY arrival_date, moment_time NULLS LAST, id
LIMIT :row_limit
