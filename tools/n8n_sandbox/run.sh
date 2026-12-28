#!/bin/sh
# Disposable prototype. Ports and credentials belong to the local stack.
set -eu
cd "$(dirname "$0")/../.."
sandbox=tools/n8n_sandbox
project=${CADENCE_TRIAL_PROJECT:-cadence-n8n-prototype}
runtime=.cadence/$project
pg_port=${CADENCE_TRIAL_PG_PORT:-15432}
n8n_port=${CADENCE_TRIAL_N8N_PORT:-15678}
compose() {
    docker compose --project-name "$project" --file "$sandbox/compose.yaml" "$@"
}

case "${1:-}" in
    stop) compose stop; exit ;;
    start|prepare) ;;
    *) printf 'Usage: sh %s start|prepare|stop\n' "$0" >&2; exit 2 ;;
esac

mkdir -p "$runtime"
npm --prefix n8n ci --no-audit --no-fund
npm --prefix n8n run build -- "$PWD/$runtime" --sandbox
compose up -d --wait postgres
if [ "$(compose exec -T postgres psql -U postgres -Atc "SELECT to_regprocedure('claim_step()') IS NOT NULL")" = f ]; then
    compose exec -T postgres psql -U postgres -v ON_ERROR_STOP=1 -c "
        DO \$\$
        BEGIN
          IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'cadence_flow') THEN
            CREATE ROLE cadence_flow LOGIN PASSWORD 'cadence-flow-disposable-local';
          END IF;
        END
        \$\$;"
    compose exec -T postgres psql -U postgres -v ON_ERROR_STOP=1 --single-transaction < "$sandbox/queue.sql"
    compose exec -T postgres psql -U postgres -v ON_ERROR_STOP=1 < "$sandbox/test.sql"
fi

# Import while the editor is stopped so the running graph and database agree.
# A first startup initializes the encryption key used by credential import.
compose up -d --wait n8n
compose stop n8n
mkdir -p "$runtime/import"
cat > "$runtime/import/credential.json" <<'JSON'
[{"id":"cadenceProtoPg","name":"Cadence Prototype Postgres","type":"postgres",
  "data":{"host":"postgres","port":5432,"database":"postgres",
          "user":"cadence_flow","password":"cadence-flow-disposable-local","ssl":"disable"}}]
JSON
compose run --rm --no-deps -T \
    -v "$PWD/$runtime/import/credential.json:/tmp/prototype-credential.json:ro" \
    n8n import:credentials --input=/tmp/prototype-credential.json
compose run --rm --no-deps -T -v "$PWD/$runtime:/tmp/prototype:ro" \
    n8n import:workflow --separate --input=/tmp/prototype
compose run --rm --no-deps -T n8n publish:workflow --id=cadenceProtoStep
compose run --rm --no-deps -T n8n publish:workflow --id=cadenceProtoMain
compose up -d --wait n8n
printf 'Editor available at http://127.0.0.1:%s when n8n finishes starting\n' "$n8n_port"
[ "$1" != prepare ] || exit 0
export PROTOTYPE_DSN="host=127.0.0.1 port=$pg_port dbname=postgres user=postgres password=cadence-disposable-local"
export N8N_URL=http://127.0.0.1:$n8n_port
exec "${PYTHON:-.venv/bin/python}" -m tools.n8n_sandbox.worker
