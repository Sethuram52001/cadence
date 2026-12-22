CREATE SCHEMA IF NOT EXISTS cadence;

CREATE TABLE IF NOT EXISTS cadence.execution_runs (
    id text PRIMARY KEY,
    scheduled_at timestamptz NOT NULL,
    started_at timestamptz NOT NULL,
    artifact text,
    status text NOT NULL CHECK (status IN (
        'generating', 'generation_failed', 'ready', 'publishing', 'published'
    )),
    delivery_attempts integer NOT NULL CHECK (delivery_attempts >= 0)
);
