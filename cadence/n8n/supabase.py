"""Install a dedicated n8n schema and run one private, local Technology Brief."""
from contextlib import contextmanager
from getpass import getpass
import http.client
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
import tempfile
import time

import psycopg
from psycopg import sql

from cadence.editions import DAILY, WEEKLY, edition_for
from cadence.notes import SupabaseStorage
from .notifications import local_reporter
from .worker import run

ROOT = Path(__file__).resolve().parents[2]
STACK = ROOT / 'n8n'
HOME = ROOT / '.cadence/n8n-supabase'
MIGRATION = ROOT / 'migrations/003_n8n_queue.sql'
EXTENDED_GENERATION_MARKER = 'generation-wait-1800'


def private_value(name):
    path = HOME / name
    if not path.exists():
        with path.open('x') as stream:
            stream.write(secrets.token_hex(32))
    if path.stat().st_mode & 0o077 or not path.is_file() or path.is_symlink():
        raise SystemExit(f"Check permissions for {name} in the private directory.")
    value = path.read_text()
    if len(value) != 64:
        raise SystemExit(f"Check saved {name} before proceeding.")
    return value


def install(admin, project, settings):
    with psycopg.connect(**settings, user='postgres.' + project, password=admin) as db:
        db.execute("SELECT pg_advisory_xact_lock(hashtext('cadence-n8n-install'))")
        db.execute("SELECT id FROM cadence.execution_runs LIMIT 0")
        existing = db.execute("""
            SELECT to_regnamespace('n8n') IS NOT NULL, to_regclass('cadence.steps') IS NOT NULL,
                   EXISTS (SELECT FROM pg_roles WHERE rolname='n8n_app'),
                   EXISTS (SELECT FROM pg_roles WHERE rolname='cadence_flow')
        """).fetchone()
        marker = HOME / 'installed'
        if any(existing):
            if not all(existing) or not marker.exists() or marker.read_text() != project:
                raise SystemExit("Existing objects found outside this installation. Stopped before changes.")
            for name in ('editor_key', 'n8n_app', 'cadence_flow'):
                if not (HOME / name).is_file():
                    raise SystemExit("Missing local n8n keys. Restore them before continuing.")
            return
        if marker.exists():
            raise SystemExit("The existing installation marker disagrees with the database.")
        private_value('editor_key')
        for role in ('n8n_app', 'cadence_flow'):
            verifier = db.pgconn.encrypt_password(private_value(role).encode(),
                                                  role.encode(), b'scram-sha-256')
            db.execute(sql.SQL('CREATE ROLE {} LOGIN PASSWORD {}').format(
                sql.Identifier(role), sql.Literal(verifier.decode())))
        db.execute(MIGRATION.read_text())
        db.execute("ALTER ROLE n8n_app SET search_path = n8n, pg_catalog")
    marker.write_text(project)
    print("Supabase migration committed.", flush=True)


def deploy(project, settings, *, update_schedule=False, include_weekly=False):
    env = dict(os.environ, CADENCE_PROJECT=project, CADENCE_POOLER=settings['host'],
               CADENCE_N8N_HOME=str(HOME), CADENCE_CA=settings['sslrootcert'])
    def compose(*args):
        subprocess.run(['docker','compose','-p','cadence-supabase','-f',
                        str(STACK / 'deploy/supabase.yaml'), *args], check=True, env=env)

    def cli(*args, mounts=()):
        compose('run','--rm','-T','--no-deps',*mounts,'n8n',*args)

    if update_schedule:
        compose('stop','n8n')
        try:
            workflows = [('scheduled/step.json', 'cadenceLiveStep'),
                         ('scheduled/main.json', 'cadenceLiveMain')]
            if include_weekly:
                workflows.append(('weekly/main.json', 'cadenceWeeklyMain'))
            for filename, workflow_id in workflows:
                cli('import:workflow', '--input=/tmp/workflow.json',
                    mounts=('-v', f'{HOME}/{filename}:/tmp/workflow.json:ro'))
                cli('publish:workflow', f'--id={workflow_id}')
        finally:
            compose('up','-d','--wait')
        (HOME / EXTENDED_GENERATION_MARKER).touch()
        return
    if (HOME / 'deployed').exists():
        compose('up','-d','--wait')
        return
    print("Starting n8n schema migrations. The first startup may take several minutes.", flush=True)
    compose('up','-d','--wait')
    compose('stop','n8n')
    credential = dict(id='cadenceLivePg', name='Cadence Supabase Queue', type='postgres',
                      data=dict(host=settings['host'],database='postgres',port=5432,
                                user='cadence_flow.' + project, password=private_value('cadence_flow'),
                                ssl='require', allowUnauthorizedCerts=False))
    with tempfile.TemporaryDirectory(dir=HOME) as folder:
        path = Path(folder) / 'credential.json'
        path.write_text(json.dumps([credential]))
        cli('import:credentials','--input=/tmp/queue.json',mounts=('-v',f'{path}:/tmp/queue.json:ro'))
    cli('import:workflow','--separate','--input=/tmp/workflows',
        mounts=('-v',f'{HOME}/workflows:/tmp/workflows:ro'))
    for name in ('cadenceLiveStep','cadenceLiveMain'):
        cli('publish:workflow','--id='+name)
    compose('up','-d','--wait')
    (HOME / 'deployed').touch()
    (HOME / EXTENDED_GENERATION_MARKER).touch()



def _database_settings(params):
    return dict(host=params['host'], port=5432, dbname='postgres', sslmode='verify-full',
                sslrootcert=params['ca'], connect_timeout=20)


def worker_dsn(params, password):
    return psycopg.conninfo.make_conninfo(
        **_database_settings(params), user='cadence_worker.' + params['project'], password=password,
    )


@contextmanager
def open_worker_db(params, password, **options):
    with psycopg.connect(worker_dsn(params, password), **options) as db:
        if db.execute("SELECT current_user").fetchone() != ('cadence_worker',):
            raise RuntimeError("Unexpected worker role.")
        db.execute("SELECT id FROM cadence.execution_runs LIMIT 0")
        yield db


def publication_history_available(db):
    return db.execute(
        "SELECT to_regclass('cadence.publication_attempts') IS NOT NULL"
    ).fetchone() == (True,)


@contextmanager
def publisher_storage(params, key, publisher):
    project = params['project']

    def auth(path, token=None):
        connection = http.client.HTTPSConnection(project + '.supabase.co', timeout=20)
        headers = {'apikey': key, 'Content-Type': 'application/json'}
        if token:
            headers['Authorization'] = 'Bearer ' + token
        body = {} if token else {'email': params['publisher'], 'password': publisher}
        try:
            connection.request('POST', '/auth/v1/' + path, json.dumps(body), headers)
            response = connection.getresponse()
            if response.status not in (200, 204):
                raise RuntimeError('Publisher authentication failed')
            return json.loads(response.read() or b'{}')
        finally:
            connection.close()

    token = auth('token?grant_type=password')['access_token']
    try:
        yield SupabaseStorage(project, key, token)
    finally:
        try:
            auth('logout?scope=local', token)
        except Exception:
            print('Publisher logout unconfirmed.')


def main(admin, worker, key, publisher, *, resume_id=None, scheduled=None, catch_up=False,
         check_only=False, retry_unclaimed=False):
    os.umask(0o077)
    HOME.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.environ.setdefault('CADENCE_CODEX_HOME', str(Path.home()/'.codex'))
    # The worker checks the selected provider for each scheduled run.
    if not scheduled:
        if not shutil.which('codex') or not (Path(os.environ['CADENCE_CODEX_HOME'])/'auth.json').is_file():
            raise SystemExit("Codex CLI login required.")
    params = json.loads((HOME / 'connection.json').read_text())
    project = params['project']
    settings = _database_settings(params)
    edition = edition_for(scheduled.workflow) if scheduled else DAILY
    if edition == WEEKLY:
        config = HOME / 'weekly-feeds.json'
        if not config.exists():
            config = ROOT / 'examples/weekly-feeds.json'
    else:
        config = ROOT / '.cadence/autonomous-trial/feeds.json'
    parent_id = 'cadenceWeeklyMain' if edition == WEEKLY else 'cadenceLiveMain'
    if not config.is_file() or not Path(settings['sslrootcert']).is_file():
        raise SystemExit("Missing feed configuration or Supabase CA.")
    try:
        if not scheduled and not check_only:
            subprocess.run(['npm','--prefix',str(STACK),'run','build','--',str(HOME/'workflows'),
                            '--live'], check=True)
        if admin is None:
            if (HOME / 'installed').read_text() != project:
                raise SystemExit("Project mismatch. Check the installation marker.")
        else:
            install(admin, project, settings)
        if not scheduled and not check_only:
            deploy(project, settings)
        with open_worker_db(params, worker) as database:
            publication_history_enabled = publication_history_available(database)

        def editor_db():
            return psycopg.connect(**settings, user='n8n_app.' + project,
                                   password=private_value('n8n_app'))

        def latest():
            with editor_db() as editor:
                return editor.execute(
                    'SELECT id, status FROM n8n.execution_entity WHERE "workflowId" = %s '
                    'ORDER BY id DESC LIMIT 1', (parent_id,)
                ).fetchone()

        def child_terminated(execution_id):
            with editor_db() as editor:
                row = editor.execute(
                    'SELECT status FROM n8n.execution_entity WHERE id = %s AND "workflowId" = %s',
                    (int(execution_id), 'cadenceLiveStep'),
                ).fetchone()
            return row is not None and row[0] in ('error', 'crashed', 'canceled')

        before = None if check_only or retry_unclaimed else latest()
        with publisher_storage(params, key, publisher) as storage:
            if check_only:
                print("Worker access and publisher sign-in PASS")
                return
            result = run(config, HOME / 'results', worker_dsn(params, worker), storage,
                         resume_id=resume_id, scheduled=scheduled, catch_up=catch_up,
                         child_terminated=child_terminated if retry_unclaimed else None,
                         report_alert=local_reporter(HOME),
                         extended_generation=(HOME / EXTENDED_GENERATION_MARKER).is_file(),
                         publication_history_enabled=publication_history_enabled)
            print('Local brief:',result)
            if retry_unclaimed:
                print('Storage verified. Use the n8n request ID above to inspect the replacement execution.')
                return
            for _ in range(15):
                completed = latest()
                if completed and (not before or completed[0] > before[0] or
                                  ((resume_id or scheduled) and completed[0] == before[0])):
                    if completed[1] == 'success':
                        print('n8n execution', completed[0], 'PASS | http://127.0.0.1:15680')
                        return
                    if completed[1] in ('error', 'crashed', 'canceled'):
                        break
                time.sleep(2)
            raise SystemExit('Storage verified. Check the n8n parent execution before any further action.')
    except Exception as error:
        print('Stopped:',type(error).__name__,getattr(error,'sqlstate',None) or '')
        if isinstance(error, ImportError):
            print('Check that the checkout and virtual environment match, then run daemon health.')
        if type(error) is RuntimeError:
            print(str(error)[:180])
        if isinstance(error, psycopg.Error) and error.sqlstate:
            message = error.diag.message_primary or ''
            if 'password' not in message.lower():
                print(message[:160])
        raise SystemExit(1) from None


def cli():
    if not sys.stdin.isatty():
        raise SystemExit('Use an interactive terminal.')
    admin = None if (HOME / 'installed').is_file() else getpass('Project database password: ')
    main(admin, getpass('cadence_worker password: '), getpass('Publishable key: ').strip(),
         getpass('Publisher password: '))


if __name__ == "__main__":
    cli()
