SELECT ac.adapter_type
FROM etl.hotel_adapter_config hac
JOIN etl.adapter_config ac ON ac.adapter_id = hac.adapter_id
WHERE hac.hotel_id = :hotel_id AND hac.is_enabled = true
LIMIT 1
