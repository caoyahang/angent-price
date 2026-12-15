SELECT DISTINCT ON (target_date)
  target_date, capture_date, capture_datetime,
  "OTB" AS otb, reserved_room_revenue,
  "reserved_ADR" AS reserved_adr, "reserved_RevPAR" AS reserved_revpar,
  block_room_revenue
FROM public.dynamic_input
WHERE hotel_id = :hotel_id AND sub_market_name = :total_market
  AND target_date >= :month_start AND target_date <= :month_end
  AND (CAST(:cutoff AS date) IS NULL OR capture_date <= CAST(:cutoff AS date))
ORDER BY target_date, capture_date DESC NULLS LAST,
         capture_datetime DESC NULLS LAST, id DESC
