"""PostgreSQL occurrence claims and run state for the Temporal worker."""

from contextlib import contextmanager

import psycopg

from .execution import DeliveryOrigin, HistoryUnavailable, PublicationInProgress, Run


class PostgresHistory:
    def __init__(self, dsn: str):
        self.dsn = dsn

    @contextmanager
    def _connect(self):
        try:
            with psycopg.connect(self.dsn, connect_timeout=5, prepare_threshold=None) as connection:
                yield connection
        except psycopg.Error:
            raise HistoryUnavailable("Cadence history is unavailable") from None

    def claim(self, run: Run) -> bool:
        with self._connect() as connection:
            result = connection.execute(
                """INSERT INTO cadence.execution_runs
                   (id, scheduled_at, started_at, artifact, status, delivery_attempts)
                   VALUES (%s, %s, %s, %s, %s, %s)
                   ON CONFLICT (id) DO NOTHING""",
                (run.id, run.scheduled_at, run.started_at, run.artifact,
                 run.status, run.delivery_attempts),
            )
            return result.rowcount == 1

    @contextmanager
    def publication_lock(self, run_id: str, *, wait: bool = False):
        """Serialize publication with recovery across worker processes."""
        key = "cadence:publication:" + run_id
        with self._connect() as connection:
            if wait:
                # One recovery can make four bounded Storage requests.
                connection.execute("SET LOCAL lock_timeout = '95s'")
                try:
                    connection.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (key,))
                except psycopg.errors.LockNotAvailable:
                    raise PublicationInProgress("Publication is already in progress") from None
            else:
                locked, = connection.execute(
                    "SELECT pg_try_advisory_xact_lock(hashtextextended(%s, 0))", (key,)
                ).fetchone()
                if not locked:
                    raise PublicationInProgress("Publication is already in progress")
            yield

    def read(self, run_id: str) -> Run:
        with self._connect() as connection:
            row = connection.execute(
                """SELECT id, scheduled_at, started_at, artifact, status, delivery_attempts
                   FROM cadence.execution_runs WHERE id = %s""", (run_id,),
            ).fetchone()
        if row is None:
            raise KeyError("Unknown Cadence run")
        return Run(*row)

    @staticmethod
    def _update(connection, previous: Run, run: Run) -> None:
        if (run.id, run.scheduled_at, run.started_at) != (previous.id, previous.scheduled_at,
                                                         previous.started_at):
            raise ValueError("Run identity and times cannot change")
        result = connection.execute(
            """UPDATE cadence.execution_runs
               SET artifact = %s, status = %s, delivery_attempts = %s
               WHERE id = %s AND artifact IS NOT DISTINCT FROM %s
                 AND status = %s AND delivery_attempts = %s""",
            (run.artifact, run.status, run.delivery_attempts, run.id, previous.artifact,
             previous.status, previous.delivery_attempts),
        )
        if result.rowcount != 1:
            raise RuntimeError("Run changed before the update")

    def update(self, previous: Run, run: Run) -> None:
        with self._connect() as connection:
            self._update(connection, previous, run)

    def begin_delivery(self, previous: Run, pending: Run, origin: DeliveryOrigin) -> None:
        if (origin not in {"initial", "automatic", "manual"} or pending.status != "publishing"
                or pending.delivery_attempts != previous.delivery_attempts + 1):
            raise ValueError("Invalid publication attempt")
        with self._connect() as connection:
            self._update(connection, previous, pending)
            connection.execute(
                """INSERT INTO cadence.publication_attempts (run_id, attempt, origin)
                   VALUES (%s, %s, %s)""",
                (pending.id, pending.delivery_attempts, origin),
            )

    def record_partial_success(self, previous: Run, partial: Run) -> None:
        with self._connect() as connection:
            self._update(connection, previous, partial)
            connection.execute(
                """INSERT INTO cadence.publication_partial_successes (run_id, delivery_attempts)
                   VALUES (%s, %s)""",
                (partial.id, partial.delivery_attempts),
            )

    def record_publication_failure(self, run_id: str, attempt: int, reason: str) -> None:
        with self._connect() as connection:
            connection.execute(
                """INSERT INTO cadence.publication_failures (run_id, attempt, reason)
                   VALUES (%s, %s, %s)""",
                (run_id, attempt, reason),
            )
