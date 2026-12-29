BEGIN;

ALTER TABLE cadence.execution_runs DROP CONSTRAINT execution_runs_status_check;
ALTER TABLE cadence.execution_runs ADD CONSTRAINT execution_runs_status_check CHECK (status IN (
    'generating', 'generation_failed', 'ready', 'publishing',
    'retryable_publication', 'partial_success', 'published'
));

CREATE TABLE cadence.publication_attempts (
    run_id text NOT NULL REFERENCES cadence.execution_runs (id),
    attempt integer NOT NULL CHECK (attempt > 0),
    origin text NOT NULL CHECK (origin IN ('initial', 'automatic', 'manual', 'unknown')),
    recorded_at timestamptz DEFAULT now(),
    PRIMARY KEY (run_id, attempt),
    CHECK ((origin = 'unknown') = (recorded_at IS NULL))
);

CREATE TABLE cadence.publication_partial_successes (
    run_id text NOT NULL REFERENCES cadence.execution_runs (id),
    delivery_attempts integer NOT NULL CHECK (delivery_attempts >= 0),
    recorded_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (run_id, delivery_attempts)
);

INSERT INTO cadence.publication_attempts (run_id, attempt, origin, recorded_at)
SELECT runs.id, previous.attempt, 'unknown', NULL
FROM cadence.execution_runs AS runs
CROSS JOIN LATERAL generate_series(1, runs.delivery_attempts) AS previous(attempt);

REVOKE ALL ON cadence.publication_attempts FROM PUBLIC, anon, authenticated, service_role;
REVOKE ALL ON cadence.publication_partial_successes FROM PUBLIC, anon, authenticated, service_role;
GRANT SELECT, INSERT ON cadence.publication_attempts TO cadence_worker;
GRANT SELECT, INSERT ON cadence.publication_partial_successes TO cadence_worker;
GRANT SELECT ON cadence.publication_failures TO cadence_worker;

COMMIT;
