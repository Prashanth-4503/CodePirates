-- Store the canonical app origin and PROOFLOOP_CRON_SECRET as Vault secrets
-- named proofloop_app_origin and proofloop_cron_secret before running this SQL.
-- Run after the API has initialized its tables in the proofloop schema.
CREATE EXTENSION IF NOT EXISTS pg_cron;
CREATE EXTENSION IF NOT EXISTS pg_net WITH SCHEMA extensions;

SELECT cron.schedule(
  'proofloop-notifications',
  '* * * * *',
  $job$
  SELECT net.http_post(
    url := origin.decrypted_secret || '/api/v1/internal/notifications',
    headers := jsonb_build_object('Authorization', 'Bearer ' || auth.decrypted_secret),
    timeout_milliseconds := 45000
  )
  FROM vault.decrypted_secrets AS origin
  CROSS JOIN vault.decrypted_secrets AS auth
  WHERE origin.name = 'proofloop_app_origin'
    AND auth.name = 'proofloop_cron_secret'
    AND (EXISTS (
      SELECT 1 FROM proofloop.email_outbox
      WHERE status = 'pending'
        AND available_at <= extract(epoch FROM now())::bigint
        AND claim_until <= extract(epoch FROM now())::bigint
    ) OR EXISTS (
      SELECT 1 FROM proofloop.assessment_jobs
      WHERE available_at <= extract(epoch FROM now())
    ));
  $job$
);

SELECT cron.schedule(
  'proofloop-purge-assessment-images',
  '17 3 * * *',
  $job$
  DELETE FROM proofloop.assessment_incident_images
  WHERE expires_at <= extract(epoch FROM now());
  $job$
);

-- Use an aggregate time predicate only. No IDs, names or invitation codes
-- leave the database. Warm ahead of placement setup and again before entry.
SELECT cron.schedule(
  'proofloop-event-warmup',
  '* * * * *',
  $job$
  SELECT net.http_get(
    url := rtrim(origin.decrypted_secret, '/') || '/api/health',
    timeout_milliseconds := 90000
  )
  FROM vault.decrypted_secrets AS origin
  WHERE origin.name = 'proofloop_app_origin'
    AND EXISTS (
      SELECT 1 FROM proofloop.drives d
      WHERE d.opens >= extract(epoch FROM date_trunc('minute', now()))::bigint + 120
        AND d.opens < extract(epoch FROM date_trunc('minute', now()))::bigint + 1080
        AND (d.opens / 60 - floor(extract(epoch FROM now()) / 60)) IN (2, 17)
    );
  $job$
);
