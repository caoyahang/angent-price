SELECT d.id, d.dispatch_status, d.confirm_status, d.confirmed_at, d.dispatched_at,
       d.final_dispatch_price, l.id AS log_id, l.channel_name, l.channel_status,
       l.operation_type, l.operation_status, l.operation_time,
       l.channel_response IS NOT NULL AND l.channel_response NOT IN ('null'::jsonb, '{}'::jsonb, '[]'::jsonb, '""'::jsonb) AS has_response
FROM public.bar_price_dispatch d
LEFT JOIN public.bar_price_dispatch_log l ON l.dispatch_id = d.id
 AND l.hotel_id = d.hotel_id AND l.target_date = d.target_date AND l.operation_time < :slot_end
WHERE d.hotel_id = :hotel_id AND d.target_date = :stay_date AND d.updated_at < :slot_end
  AND d.dispatched_at >= :day_start AND d.dispatched_at < :slot_end
ORDER BY d.dispatched_at DESC, d.id, l.operation_time, l.id
