WITH candidates AS (
    SELECT hotel_id, TRIM(hotel_name) AS name, city_name AS city, is_active,
           CASE
               WHEN hotel_id = :lookup_id THEN 1
               WHEN CAST(:lookup_id AS INTEGER) IS NOT NULL THEN NULL
               WHEN TRIM(hotel_name) = :query THEN 2
               WHEN TRIM(hotel_name) = :short_name OR TRIM(hotel_name) = :full_name THEN 3
               WHEN TRIM(hotel_name) LIKE :pattern ESCAPE '!' THEN 4
           END AS rank
    FROM public.hotel_basic_config
)
SELECT *, SUM(CASE WHEN is_active THEN 1 ELSE 0 END) OVER () AS active_matches
FROM candidates
WHERE rank IS NOT NULL
ORDER BY rank, CASE WHEN is_active THEN 0 ELSE 1 END, hotel_id
LIMIT 21
