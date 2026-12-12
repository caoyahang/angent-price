SELECT id, tier1_competitors, tier2_competitors, updated_at
FROM public.tiered_anchor_config WHERE hotel_id = :hotel_id AND is_active
ORDER BY id
