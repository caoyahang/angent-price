-- Hotel-wide receipts only. The source has neither stay_date nor a row-level join key.
SELECT endpoint, count(*) AS batches, sum(rows_ok) AS rows_ok, sum(rows_fail) AS rows_fail,
       (array_agg(id ORDER BY ts DESC, id DESC))[1] AS last_batch_id,
       max(ts) AT TIME ZONE :source_tz AS last_ingested_at
FROM public.rpa_ingest_log
WHERE hotel_id = :hotel_id
  AND endpoint IN ('room-type-forecast', 'dynamic-input', 'static-data', 'platform-prices')
  AND ts >= CAST(:day_start AS timestamptz) AT TIME ZONE :source_tz
  AND ts < CAST(:slot_end AS timestamptz) AT TIME ZONE :source_tz
GROUP BY endpoint ORDER BY endpoint
