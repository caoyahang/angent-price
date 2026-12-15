SELECT id, tier1_competitors::text AS tier1_competitors,
       tier2_competitors::text AS tier2_competitors, updated_at
FROM public.tiered_anchor_config
WHERE hotel_id = :hotel_id AND is_active IS TRUE
ORDER BY updated_at DESC NULLS LAST, id DESC
LIMIT 1
