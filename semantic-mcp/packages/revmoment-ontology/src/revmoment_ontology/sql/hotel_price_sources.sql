SELECT hotel_id, hotel_name, total_rooms, execution_price_source,
       competitor_price_source, primary_compet_id, pricing_execution_mode
FROM public.hotel_basic_config
WHERE hotel_id = :hotel_id
