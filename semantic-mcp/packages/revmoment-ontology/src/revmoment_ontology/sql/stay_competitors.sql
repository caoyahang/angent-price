-- Each platform row occurs once, even when day-type relations or ETL rows repeat.
SELECT p.id, p.competitor_hotel_id, h.compet_hotel_name, p.platform, p.room_type,
       p.price, p.capture_date, p.captured_at, p.update_time, rel.relation_ids,
       p.update_time >= :slot_end AS platform_after_slot, e.etl_ids, e.etl_bar, e.etl_updated_at, e.etl_after_slot
FROM public.platform_price p
LEFT JOIN public.compet_hotel_basic h ON h.compet_id = p.competitor_hotel_id
LEFT JOIN LATERAL (
    SELECT array_agg(r.id ORDER BY r.id) AS relation_ids
    FROM public.hotel_compet_relationship r
    WHERE r.hotel_id = p.hotel_id AND r.compet_id = p.competitor_hotel_id AND r.is_effect_relate
) rel ON true
LEFT JOIN LATERAL (
    SELECT array_agg(c.id ORDER BY c.id) AS etl_ids,
           CASE WHEN count(*) = 1 AND p.update_time < :slot_end
                AND max(c.update_time) < CAST(:slot_end AS timestamptz) AT TIME ZONE :source_tz
                THEN min(c."compet_BAR_price") END AS etl_bar,
           max(c.update_time) AS etl_updated_at,
           bool_or(c.update_time >= CAST(:slot_end AS timestamptz) AT TIME ZONE :source_tz) AS etl_after_slot
    FROM etl.compet_hotel_pricing c
    WHERE rel.relation_ids IS NOT NULL AND p.platform = 'ctrip' AND p.room_type = 'all'
      AND c.compet_id = p.competitor_hotel_id AND c.target_date = p.target_date
      AND c.capture_date = p.capture_date AT TIME ZONE :source_tz
) e ON true
WHERE p.hotel_id = :hotel_id AND p.target_date = :stay_date AND p.role = 'competitor'
  AND p.capture_date >= :day_start AND p.capture_date < :slot_end
  AND p.captured_at < :slot_end
ORDER BY p.competitor_hotel_id, p.platform, p.room_type, p.captured_at DESC, p.id
