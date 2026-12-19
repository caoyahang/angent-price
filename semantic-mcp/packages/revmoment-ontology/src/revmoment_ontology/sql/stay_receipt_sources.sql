-- Look back across prior days for this arrival, including logs without a matching dispatch.
-- Only expose counts and source IDs. Neither a nonempty payload nor a final BAR is proof.
WITH responses AS (
    SELECT l.id, l.dispatch_id, l.channel_name, l.operation_time,
           l.channel_response IS NOT NULL AND l.channel_response NOT IN
              ('null'::jsonb, '{}'::jsonb, '[]'::jsonb, '""'::jsonb) AS has_response
    FROM public.bar_price_dispatch_log l
    WHERE l.hotel_id = :hotel_id AND l.target_date = :stay_date AND l.operation_time < :slot_end
), dispatches AS (
    SELECT id FROM public.bar_price_dispatch
    WHERE hotel_id = :hotel_id AND target_date = :stay_date
      AND dispatched_at < :slot_end AND updated_at < :slot_end
), commands AS (
    SELECT id, platform, verified_price, executed_at
    FROM public.price_command
    WHERE hotel_id = :hotel_id AND target_date = :stay_date AND executed_at < :slot_end
), final_prices AS (
    SELECT id, dispatch_id FROM public.bar_price_final
    WHERE hotel_id = :hotel_id AND target_date = :stay_date
      AND created_at < :slot_end AND updated_at < :slot_end
)
SELECT (SELECT count(*) FROM dispatches) AS dispatched,
       (SELECT count(*) FROM final_prices) AS final_bar_rows,
       (SELECT count(*) FROM final_prices f JOIN dispatches d ON d.id = f.dispatch_id) AS linked_final_rows,
       (SELECT count(*) FROM responses) AS log_rows,
       (SELECT count(*) FROM responses WHERE has_response) AS nonempty_responses,
       (SELECT count(*) FROM responses r JOIN dispatches d ON d.id = r.dispatch_id
         WHERE r.has_response) AS linked_responses,
       (SELECT count(*) FROM commands) AS executed_commands,
       (SELECT count(verified_price) FROM commands) AS verification_values,
       (SELECT jsonb_agg(to_jsonb(last_response) ORDER BY channel_name) FROM (
           SELECT DISTINCT ON (channel_name) id, dispatch_id, channel_name, operation_time
           FROM responses WHERE has_response ORDER BY channel_name, operation_time DESC, id DESC
       ) last_response) AS latest_response_by_channel,
       (SELECT jsonb_agg(to_jsonb(last_check) ORDER BY platform) FROM (
           SELECT DISTINCT ON (platform) id, platform, executed_at FROM commands
           WHERE verified_price IS NOT NULL ORDER BY platform, executed_at DESC, id DESC
       ) last_check) AS latest_verification_by_platform
