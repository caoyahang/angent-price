-- One decision snapshot, including visible products that fail the comparison.
WITH subject AS (
    SELECT * FROM rate_product WHERE product_id = :product_id AND hotel_id = :hotel_id
),
competitors AS (
    SELECT MIN(CASE WHEN hc.tier = :tier THEN hc.id END) AS relationship_id,
           GROUP_CONCAT(hc.id) AS active_relationship_ids, COUNT(DISTINCT hc.tier) AS tier_count,
           hc.competitor_hotel_id, h.name AS competitor_name
    FROM hotel_competitor hc JOIN hotel h ON h.hotel_id = hc.competitor_hotel_id
    WHERE hc.subject_hotel_id = :hotel_id
      AND hc.competitor_hotel_id <> hc.subject_hotel_id
      AND hc.valid_from <= :as_of AND (hc.valid_to IS NULL OR hc.valid_to > :as_of)
      AND hc.recorded_at <= :as_of
    GROUP BY hc.competitor_hotel_id, h.name
    HAVING MAX(CASE WHEN hc.tier = :tier THEN 1 ELSE 0 END) = 1
),
mappings AS (
    SELECT pc.*, ROW_NUMBER() OVER (
        PARTITION BY pc.competitor_product_id ORDER BY pc.recorded_at DESC, pc.id DESC
    ) AS position
    FROM product_comparability pc
    WHERE pc.subject_product_id = :product_id
      AND pc.valid_from <= :as_of AND (pc.valid_to IS NULL OR pc.valid_to > :as_of)
      AND pc.recorded_at <= :as_of
),
visible_quotes AS (
    SELECT q.*, DENSE_RANK() OVER (
        PARTITION BY q.product_id ORDER BY q.observed_at DESC, q.available_at DESC
    ) AS position,
    COUNT(*) OVER (PARTITION BY q.product_id, q.observed_at, q.available_at) AS simultaneous_quotes
    FROM quote_observation q
    JOIN rate_product rp ON rp.product_id = q.product_id
    WHERE rp.hotel_id IN (SELECT competitor_hotel_id FROM competitors)
      AND q.stay_date = :stay_date AND q.observed_at <= :as_of AND q.available_at <= :as_of
),
offers AS (
    SELECT rp.*, m.id AS mapping_id, q.quote_id, q.price, q.currency, q.bookable,
           q.observed_at, q.available_at, q.source, q.simultaneous_quotes
    FROM rate_product rp
    LEFT JOIN mappings m ON m.competitor_product_id = rp.product_id AND m.position = 1
    LEFT JOIN visible_quotes q ON q.product_id = rp.product_id AND q.position = 1
    WHERE m.id IS NOT NULL OR q.quote_id IS NOT NULL
)
SELECT s.room_type AS subject_room_type, s.channel AS subject_channel, s.meal AS subject_meal,
       s.cancel_policy AS subject_cancel_policy, s.tax_included AS subject_tax_included,
       s.occupancy AS subject_occupancy,
       c.relationship_id, c.active_relationship_ids, c.tier_count, c.competitor_hotel_id, c.competitor_name, o.*
FROM subject s
LEFT JOIN competitors c ON 1 = 1
LEFT JOIN offers o ON o.hotel_id = c.competitor_hotel_id AND c.tier_count = 1
ORDER BY c.competitor_hotel_id, o.product_id, o.quote_id
