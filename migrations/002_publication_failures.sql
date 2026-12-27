CREATE TABLE IF NOT EXISTS cadence.publication_failures (
    run_id text NOT NULL REFERENCES cadence.execution_runs (id),
    attempt integer NOT NULL CHECK (attempt > 0),
    recorded_at timestamptz NOT NULL DEFAULT now(),
    reason text NOT NULL,
    PRIMARY KEY (run_id, attempt)
);
REVOKE ALL ON cadence.publication_failures FROM PUBLIC;
