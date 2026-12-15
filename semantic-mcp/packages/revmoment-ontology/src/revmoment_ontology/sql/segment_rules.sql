SELECT display_category, segment_codes
FROM public.market_segment_rule
WHERE adapter_type = :adapter_type AND is_active = true
ORDER BY id
