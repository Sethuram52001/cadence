"""Continue a scheduled handoff only while its first publication is unclaimed."""

from .power import keep_awake
from .worker import finish_action, worker_lock, ZONE


class InvalidHandoff(ValueError):
    pass


@keep_awake()
def _check(home, params, slot, pending):
    from cadence.postgres_history import PostgresHistory
    from .keychain import credentials
    from .recovery import resume_first_publication
    from .supabase import open_worker_db, publication_history_available, publisher_storage, worker_dsn

    day = slot.scheduled_at.astimezone(ZONE).date()
    request = f"daily-{day}"
    work = home / "results"
    with worker_lock(work):
        if ((home / f"{day}.started").read_text() != slot.id or pending.read_text() != slot.id
                or (work / f".retry-{day}").exists()):
            raise InvalidHandoff
        worker, key, publisher = credentials(params["project"])
        history = PostgresHistory(worker_dsn(params, worker))
        with open_worker_db(params, worker, autocommit=True) as queue:
            if not publication_history_available(queue):
                raise InvalidHandoff
            run = history.read(slot.id)
            if run.status == "published":
                pending.unlink()
                return
            if run.status not in {"ready", "partial_success"} or run.delivery_attempts or not run.artifact:
                raise InvalidHandoff
            rows = queue.execute(
                "SELECT step, attempt, scenario, status, artifact FROM cadence.steps "
                "WHERE run_id=%s AND step IN ('generate','publish') ORDER BY step, attempt",
                (request,),
            ).fetchall()
            generated = ("generate", 1, "live", "succeeded", run.artifact)
            if rows == [generated]:
                # A lost callback can delay n8n's successor until the generate Wait expires.
                return
            if rows != [generated, ("publish", 1, "live", "queued", None)]:
                raise InvalidHandoff

            def generated_artifacts(path):
                return [row[0] for row in queue.execute(
                    "SELECT DISTINCT run_id FROM cadence.steps "
                    "WHERE step='generate' AND status='succeeded' AND artifact=%s", (path,)
                ).fetchall()]

            with publisher_storage(params, key, publisher) as storage:
                # Roll back a mismatched claim without consuming another action.
                with queue.transaction():
                    row = queue.execute("SELECT * FROM cadence.claim_step(%s)", (request,)).fetchone()
                    if not row or row[:4] != (request, "publish", 1, "live") or row[5] != run.artifact:
                        raise InvalidHandoff
                pending.unlink()
                try:
                    published = resume_first_publication(history, generated_artifacts, storage, work, slot)
                except Exception:
                    finish_action(queue, row[:3], row[4], "failed", None)
                    raise
                print("Resumed publication verified", slot.id, flush=True)
                finish_action(queue, row[:3], row[4], "succeeded", published.artifact)


def check_pending(home, params, slot, *, final):
    """Return whether the same pending handoff needs another bounded check."""
    from .notifications import FailureEvent, Outcome, local_reporter

    day = slot.scheduled_at.astimezone(ZONE).date()
    request = f"daily-{day}"
    pending = home / "results" / request / ".publish-pending"
    if not pending.is_file():
        return False
    try:
        _check(home, params, slot, pending)
        if not pending.exists():
            return False
    except (Exception, SystemExit) as error:
        print("Publication resume check stopped", slot.id, type(error).__name__, flush=True)
        if isinstance(error, InvalidHandoff) or not pending.exists():
            final = True
    if not final:
        return True
    pending.unlink(missing_ok=True)
    print("Inspect publication in n8n and Storage before manual recovery", slot.id, flush=True)
    report = local_reporter(home)
    if report:
        report(FailureEvent(slot.workflow, slot.id, "publish", Outcome.INTERVENTION_REQUIRED))
    return False
