SELECT hotel_id, hotel_name, total_rooms, execution_price_source,
       competitor_price_source, primary_compet_id, pricing_execution_mode, price_dispatch_enabled,
       platform_dispatch_enabled -> execution_price_source AS execution_platform_enabled
FROM public.hotel_basic_config
WHERE hotel_id = :hotel_id
