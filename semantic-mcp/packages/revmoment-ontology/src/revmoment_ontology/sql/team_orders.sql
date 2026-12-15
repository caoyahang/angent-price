SELECT id, hotel_id, team_type, room_count, people_count, checkin_time, checkout_time,
       venue_revenue, catering_revenue, banquet_revenue, inquiry_time, suggest_group_price,
       inquiry_report, dev, team_name, sales_person, status
FROM public.inquiry
WHERE hotel_id = :hotel_id
  AND (CAST(:start_date AS date) IS NULL OR checkin_time::date >= CAST(:start_date AS date))
  AND (CAST(:end_date AS date) IS NULL OR checkin_time::date <= CAST(:end_date AS date))
  AND (CAST(:status AS text) IS NULL OR status = CAST(:status AS text))
  AND (CAST(:inquiry_id AS bigint) IS NULL OR id = CAST(:inquiry_id AS bigint))
ORDER BY checkin_time DESC NULLS LAST, id DESC
LIMIT :row_limit
