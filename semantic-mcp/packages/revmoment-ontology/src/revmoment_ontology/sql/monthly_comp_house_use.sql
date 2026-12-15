SELECT d::date AS day, COALESCE(SUM(r."numberOfRoom"), 0) AS comp_rooms
FROM etl.reservations r,
     LATERAL generate_series(
       r."arrivalDate",
       r."departureDate" - INTERVAL '1 day',
       INTERVAL '1 day'
     ) AS d
WHERE r.hotel_id = :hotel_id
  AND r."roomTypeCode" NOT LIKE 'P%'
  AND r.status NOT IN ('CANCEL', 'CANCELLED', 'NOSHOW')
  AND (r.complimentary IN ('HOUSE_USE', 'HOUSE')
       OR r."rateCode" IN ('HOUSE', 'COMP', 'COMPLIMENTARY'))
  AND d >= :month_start AND d < :month_end_exclusive
GROUP BY d
ORDER BY d
