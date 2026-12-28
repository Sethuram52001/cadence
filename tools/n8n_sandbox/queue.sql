-- Scratch PostgreSQL only. Workflow callers can enqueue and read status.
CREATE TABLE steps (
    run_id text NOT NULL,
    step text NOT NULL CHECK (step IN ('ingest','generate','publish')),
    attempt integer NOT NULL CHECK (attempt BETWEEN 1 AND 3),
    scenario text NOT NULL CHECK (scenario IN ('normal','transient','contract','silent')),
    callback text NOT NULL,
    status text NOT NULL DEFAULT 'queued',
    artifact text,
    acknowledged boolean,
    enqueued_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (run_id, step, attempt)
);

CREATE FUNCTION step_result(text, text, integer)
RETURNS TABLE(run_id text, step text, attempt integer, scenario text, status text)
LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, public AS $$
    SELECT s.run_id, s.step, s.attempt, s.scenario, s.status
    FROM public.steps s WHERE (s.run_id,s.step,s.attempt) = ($1,$2,$3);
$$;

CREATE FUNCTION enqueue_step(text, text, integer, text, text)
RETURNS TABLE(run_id text, step text, attempt integer, scenario text, status text)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public AS $$
DECLARE
    prerequisite text := CASE $2 WHEN 'generate' THEN 'ingest' WHEN 'publish' THEN 'generate' END;
BEGIN
    IF NOT EXISTS (SELECT FROM public.step_result($1,$2,$3)) THEN
        IF prerequisite IS NOT NULL AND NOT EXISTS (
            SELECT FROM public.steps s WHERE s.run_id=$1 AND s.step=prerequisite
              AND s.status='succeeded' AND s.scenario=$4
        ) THEN RAISE EXCEPTION 'Prior action has no successful result'; END IF;
        IF $3 > 1 AND NOT EXISTS (
            SELECT FROM public.steps s WHERE (s.run_id,s.step,s.attempt)=($1,$2,$3-1)
              AND s.status='transient' AND s.scenario=$4
        ) THEN RAISE EXCEPTION 'Previous attempt is not retryable'; END IF;
        INSERT INTO public.steps(run_id,step,attempt,scenario,callback)
        VALUES ($1,$2,$3,$4,$5) ON CONFLICT ON CONSTRAINT steps_pkey DO NOTHING;
    END IF;
    RETURN QUERY SELECT * FROM public.step_result($1,$2,$3);
END;
$$;

CREATE FUNCTION claim_step()
RETURNS TABLE(run_id text, step text, attempt integer, scenario text, callback text, artifact text)
LANGUAGE sql AS $$
    WITH candidate AS (
        SELECT s.run_id,s.step,s.attempt FROM public.steps s WHERE s.status='queued'
        ORDER BY s.enqueued_at,s.run_id,s.step,s.attempt
        LIMIT 1 FOR UPDATE SKIP LOCKED
    ), claimed AS (
        UPDATE public.steps s SET status='running' FROM candidate c
        WHERE (s.run_id,s.step,s.attempt)=(c.run_id,c.step,c.attempt)
        RETURNING s.*
    )
    SELECT c.run_id,c.step,c.attempt,c.scenario,c.callback,
           (SELECT s.artifact FROM public.steps s
            WHERE s.run_id=c.run_id AND s.status='succeeded'
              AND s.step=CASE c.step WHEN 'generate' THEN 'ingest' WHEN 'publish' THEN 'generate' END
            ORDER BY s.attempt DESC LIMIT 1)
    FROM claimed c;
$$;

CREATE FUNCTION finish_step(text,text,integer,text,text) RETURNS void LANGUAGE plpgsql AS $$
BEGIN
    IF $4 NOT IN ('succeeded','transient','contract','failed')
        OR (($4 = 'succeeded') <> ($5 IS NOT NULL)) THEN
        RAISE EXCEPTION 'Invalid action result';
    END IF;
    UPDATE public.steps SET status=$4, artifact=$5
    WHERE (run_id,step,attempt)=($1,$2,$3) AND status='running';
    IF NOT FOUND THEN RAISE EXCEPTION 'Attempt is not running'; END IF;
END;
$$;

CREATE FUNCTION notify_step(text,text,integer,boolean) RETURNS void LANGUAGE sql AS $$
    UPDATE public.steps SET acknowledged=coalesce(acknowledged,false) OR $4
    WHERE (run_id,step,attempt)=($1,$2,$3) AND status NOT IN ('queued','running');
$$;

REVOKE ALL ON FUNCTION enqueue_step(text,text,integer,text,text), step_result(text,text,integer),
    claim_step(), finish_step(text,text,integer,text,text), notify_step(text,text,integer,boolean)
    FROM PUBLIC;
GRANT EXECUTE ON FUNCTION enqueue_step(text,text,integer,text,text), step_result(text,text,integer)
    TO cadence_flow;
