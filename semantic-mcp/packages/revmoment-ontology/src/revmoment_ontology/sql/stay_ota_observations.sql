-- review_order_id is only a candidate suggestion key. A task or revision
-- mismatch must never attach an unrelated review to the OTA observation.
SELECT o.id, o.platform, o.source, o.captured_at, o.published_price,
       o.actual_price, o.followed, o.review_order_id AS candidate_suggestion_id,
       CASE WHEN s.id IS NULL THEN 'no_suggestion'
            WHEN NULLIF(o.task_id, '') IS NULL OR o.task_id IS DISTINCT FROM s.task_id THEN 'task_mismatch'
            WHEN s.capture_date IS NULL OR s.updated_at IS NULL
              OR s.capture_date > o.captured_at AT TIME ZONE :source_tz
              OR s.updated_at > o.captured_at AT TIME ZONE :source_tz THEN 'revision_unverified'
            ELSE 'matched' END AS suggestion_link,
       s."system_suggested_BAR_price" AS suggested_price,
       s.capture_date AS suggested_at, s.updated_at AS suggestion_updated_at,
       p.id AS prior_listing_id, p.price AS prior_listing_price, p.captured_at AS prior_listed_at,
       r.id AS review_id, r.status AS review_status, r.reviewed_price, r.published_at,
       a.id AS publish_audit_id, a.action AS publish_action, a.created_at AS publish_logged_at
FROM public.ota_execution_log o
LEFT JOIN public.sys_sugg_price s
  ON s.hotel_id = o.hotel_id AND s.target_date = o.target_date AND s.id = o.review_order_id
LEFT JOIN public.pricing_review_order r
  ON r.hotel_id = o.hotel_id AND r.target_date = o.target_date AND r.ota_platform = o.platform
 AND r.source_sugg_price_id = s.id AND r.task_id = s.task_id AND r.task_id = NULLIF(o.task_id, '')
 AND s.capture_date <= o.captured_at AT TIME ZONE :source_tz
 AND s.updated_at <= o.captured_at AT TIME ZONE :source_tz
 AND r.created_at <= o.captured_at AND r.updated_at <= o.captured_at
 AND (r.published_at IS NULL OR r.published_at <= o.captured_at)
LEFT JOIN LATERAL (
    SELECT id, action, created_at FROM public.pricing_review_audit_log
    WHERE review_order_id = r.id AND r.status = 'PUBLISHED' AND r.published_at IS NOT NULL
      AND action IN ('APPROVE_AND_PUBLISH', 'MANUAL_CONFIRM_AND_PUBLISH',
                     'MANUAL_DIRECT_PUBLISH', 'ATTRIBUTION_SUCCEEDED_AND_PUBLISHED')
      AND created_at <= o.captured_at
    ORDER BY created_at DESC, id DESC LIMIT 1
) a ON true
LEFT JOIN LATERAL (
    SELECT id, price, captured_at FROM public.platform_price
    WHERE hotel_id = o.hotel_id AND target_date = o.target_date AND platform = o.platform
      AND role = 'self' AND room_type = 'all'
      AND capture_date <= o.captured_at AND captured_at <= o.captured_at
      AND update_time <= o.captured_at
    ORDER BY capture_date DESC, captured_at DESC, id DESC LIMIT 1
) p ON true
WHERE o.hotel_id = :hotel_id AND o.target_date = :stay_date
  AND o.captured_at >= :day_start AND o.captured_at < :slot_end
ORDER BY o.captured_at DESC, o.id DESC, r.id
