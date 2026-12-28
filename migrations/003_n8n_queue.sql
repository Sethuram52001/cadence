-- Apply once as the migration owner in a single transaction after creating
-- the n8n_app and cadence_flow logins. Keep both schemas private in Supabase.
CREATE SCHEMA n8n;
REVOKE ALL ON SCHEMA n8n FROM PUBLIC, anon, authenticated, service_role;
GRANT USAGE, CREATE ON SCHEMA n8n TO n8n_app;
GRANT USAGE ON SCHEMA cadence TO cadence_flow, cadence_worker;

CREATE TABLE cadence.steps (
    run_id text NOT NULL CHECK (length(run_id) BETWEEN 1 AND 256),
    step text NOT NULL CHECK (step IN ('ingest', 'generate', 'publish')),
    attempt integer NOT NULL CHECK (attempt BETWEEN 1 AND 3),
    scenario text NOT NULL CHECK (scenario = 'live'),
    callback text NOT NULL CHECK (length(callback) BETWEEN 1 AND 2048),
    status text NOT NULL DEFAULT 'queued' CHECK (
        status IN ('queued', 'running', 'succeeded', 'transient', 'contract', 'failed')
    ),
    artifact text,
    acknowledged boolean,
    enqueued_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (run_id, step, attempt),
    CHECK ((status = 'succeeded') = (artifact IS NOT NULL))
);

ALTER TABLE cadence.steps ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON cadence.steps FROM PUBLIC, anon, authenticated, service_role,
    cadence_flow, cadence_worker, n8n_app;
GRANT SELECT ON cadence.steps TO cadence_worker;
CREATE POLICY worker_queue_read ON cadence.steps FOR SELECT TO cadence_worker USING (true);

-- Signed callback URLs and artifact references stay out of workflow result rows.
CREATE FUNCTION cadence.step_result(text, text, integer)
RETURNS TABLE(run_id text, step text, attempt integer, scenario text, status text)
LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT s.run_id, s.step, s.attempt, s.scenario, s.status
    FROM cadence.steps s WHERE (s.run_id, s.step, s.attempt) = ($1, $2, $3);
$$;

CREATE FUNCTION cadence.enqueue_step(text, text, integer, text, text)
RETURNS TABLE(run_id text, step text, attempt integer, scenario text, status text)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    prerequisite text := CASE $2 WHEN 'generate' THEN 'ingest' WHEN 'publish' THEN 'generate' END;
BEGIN
    IF prerequisite IS NOT NULL AND NOT EXISTS (
        SELECT FROM cadence.steps s WHERE s.run_id = $1 AND s.step = prerequisite
          AND s.status = 'succeeded'
    ) THEN
        RAISE EXCEPTION 'Prior action has no successful result';
    END IF;
    IF $3 > 1 AND NOT EXISTS (
        SELECT FROM cadence.steps s WHERE (s.run_id, s.step, s.attempt) = ($1, $2, $3 - 1)
          AND s.status = 'transient'
    ) THEN
        RAISE EXCEPTION 'Previous attempt is not retryable';
    END IF;

    INSERT INTO cadence.steps(run_id, step, attempt, scenario, callback)
    VALUES ($1, $2, $3, $4, $5) ON CONFLICT ON CONSTRAINT steps_pkey DO NOTHING;
    RETURN QUERY SELECT * FROM cadence.step_result($1, $2, $3);
END;
$$;

CREATE FUNCTION cadence.claim_step(text)
RETURNS TABLE(run_id text, step text, attempt integer, scenario text, callback text, artifact text)
LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    WITH candidate AS (
        SELECT s.run_id, s.step, s.attempt FROM cadence.steps s
        WHERE s.run_id = $1 AND s.status = 'queued'
        ORDER BY s.enqueued_at, s.step, s.attempt
        LIMIT 1 FOR UPDATE SKIP LOCKED
    ), claimed AS (
        UPDATE cadence.steps s SET status = 'running' FROM candidate c
        WHERE (s.run_id, s.step, s.attempt) = (c.run_id, c.step, c.attempt)
        RETURNING s.*
    )
    SELECT c.run_id, c.step, c.attempt, c.scenario, c.callback,
           (SELECT s.artifact FROM cadence.steps s
            WHERE s.run_id = c.run_id AND s.status = 'succeeded'
              AND s.step = CASE c.step WHEN 'generate' THEN 'ingest' WHEN 'publish' THEN 'generate' END
            ORDER BY s.attempt DESC LIMIT 1)
    FROM claimed c;
$$;

CREATE FUNCTION cadence.finish_step(text, text, integer, text, text) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    IF $4 IS NULL OR $4 NOT IN ('succeeded', 'transient', 'contract', 'failed') THEN
        RAISE EXCEPTION 'Invalid action result';
    END IF;
    UPDATE cadence.steps SET status = $4, artifact = $5
    WHERE (run_id, step, attempt) = ($1, $2, $3) AND status = 'running';
    IF NOT FOUND THEN RAISE EXCEPTION 'Attempt is not running'; END IF;
END;
$$;

CREATE FUNCTION cadence.notify_step(text, text, integer, boolean) RETURNS void
LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    UPDATE cadence.steps SET acknowledged = coalesce(acknowledged, false) OR $4
    WHERE (run_id, step, attempt) = ($1, $2, $3) AND status NOT IN ('queued', 'running');
$$;

REVOKE ALL ON FUNCTION cadence.enqueue_step(text, text, integer, text, text),
    cadence.step_result(text, text, integer), cadence.claim_step(text),
    cadence.finish_step(text, text, integer, text, text), cadence.notify_step(text, text, integer, boolean)
    FROM PUBLIC, anon, authenticated, service_role, n8n_app, cadence_flow, cadence_worker;
GRANT EXECUTE ON FUNCTION cadence.enqueue_step(text, text, integer, text, text),
    cadence.step_result(text, text, integer) TO cadence_flow;
GRANT EXECUTE ON FUNCTION cadence.claim_step(text), cadence.finish_step(text, text, integer, text, text),
    cadence.notify_step(text, text, integer, boolean) TO cadence_worker;
