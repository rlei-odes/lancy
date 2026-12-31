#!/bin/sh
# The demo instance the screenshots are taken from: an API (port 8091), an
# ingest worker and a production build of the frontend (port 3001), with an
# app database, intake folder and parse cache of their own in out/demo/ and
# an OpenSearch index of their own (lancy-demo). The development instance
# (8090, 3000, lancy-chunks-v2) is not touched. The models and OpenSearch
# are the GPU machine's; users log in through the LDAP test directory
# (deploy/dev/ldap-test), as in backend/data/start-dev.sh.
#
#   ./demo.sh start     # builds the frontend, starts all three
#   ./demo.sh stop
#   ./demo.sh reset     # stops, deletes the index and out/demo/
#
# demo.env (optional, next to this script, not tracked) overrides the
# addresses of the GPU machine: OPENSEARCH_URL, EMBED_BASE_URL, RERANK_URL,
# TABLE_VLM_BASE_URL, LLM_BASE_URL, LDAP_URL; and PARSE_CACHE_DIR, to share
# the development instance's parse cache (backend/data/parsed): its entries
# are keyed by file content and parser versions, so a shared cache only
# saves the parsing.
set -eu
here=$(cd "$(dirname "$0")" && pwd)
repo=$(cd "$here/../.." && pwd)
demo="$here/out/demo"
API_PORT=8091
WEB_PORT=3001
INDEX=lancy-demo

[ -f "$here/demo.env" ] && . "$here/demo.env"
OPENSEARCH_URL=${OPENSEARCH_URL:-http://spark:9200}
PARSE_CACHE_DIR=${PARSE_CACHE_DIR:-$demo/parsed}

stop() {
    [ -f "$demo/pids" ] || return 0
    for pid in $(cat "$demo/pids"); do kill "$pid" 2>/dev/null || true; done
    rm -f "$demo/pids"
    echo "stopped"
}

case "${1:-}" in
start)
    [ -f "$demo/pids" ] && { echo "already running (./demo.sh stop first)"; exit 1; }
    mkdir -p "$demo"
    [ -f "$demo/worker-token" ] || openssl rand -hex 32 > "$demo/worker-token"

    # The frontend: a production build from a copy of the source, so the
    # development server's .next stays as it is. The rewrite to the API is
    # fixed at build time.
    rm -rf "$demo/frontend"
    mkdir -p "$demo/frontend"
    (cd "$repo/frontend" && tar -cf - --exclude=./node_modules --exclude=./.next .) | tar -xf - -C "$demo/frontend"
    # Hard links, not a symlink: the standalone build traces its files
    # relative to node_modules' real place.
    cp -al "$repo/frontend/node_modules" "$demo/frontend/node_modules"
    (cd "$demo/frontend" && BACKEND_URL="http://localhost:$API_PORT" npm run build > "$demo/frontend-build.log" 2>&1) \
        || { echo "frontend build failed: $demo/frontend-build.log"; exit 1; }
    # Next places server.js below the workspace root it infers (a lockfile
    # above the copy moves it), so it is looked up.
    server=$(find "$demo/frontend/.next/standalone" -name server.js -not -path '*/node_modules/*' | head -n 1)
    cp -r "$demo/frontend/.next/static" "$(dirname "$server")/.next/static"
    cp -r "$demo/frontend/public" "$(dirname "$server")/public"

    export OPENSEARCH_URL INDEX \
        APP_DB_PATH="$demo/lancy.db" INTAKE_DIR="$demo/intake" PARSE_CACHE_DIR \
        CORPUS_ROOT="$repo/eval/corpus" API_URL="http://localhost:$API_PORT" \
        WORKER_TOKEN="$(cat "$demo/worker-token")" COOKIE_SECURE=false LOGIN_METHOD=ldap \
        LDAP_URL="${LDAP_URL:-ldaps://spark:6360}" LDAP_CA_FILE="$repo/backend/data/ldap-test-ca.pem" \
        LDAP_BIND_TEMPLATE='uid={username},ou=people,dc=lancy,dc=test' LDAP_BASE_DN=dc=lancy,dc=test \
        LDAP_USER_ATTRIBUTE=uid LDAP_DISPLAY_NAME_ATTRIBUTE=cn \
        ADMIN_GROUP='cn=lancy-admins,ou=groups,dc=lancy,dc=test' \
        DO_NOT_TRACK=1 HF_HUB_DISABLE_TELEMETRY=1 HAYSTACK_TELEMETRY_ENABLED=False
    for v in EMBED_BASE_URL RERANK_URL TABLE_VLM_BASE_URL LLM_BASE_URL LLM_API_KEY; do
        eval "[ -n \"\${$v:-}\" ] && export $v" || true
    done
    # Each started directly (no subshell around it), so that its own PID is
    # recorded and nothing keeps this script's output open.
    cd "$repo/backend"
    nohup .venv/bin/uvicorn lancy.api:app --port "$API_PORT" < /dev/null > "$demo/api.log" 2>&1 &
    echo $! > "$demo/pids"
    nohup .venv/bin/python -m lancy.worker < /dev/null > "$demo/worker.log" 2>&1 &
    echo $! >> "$demo/pids"
    cd "$(dirname "$server")"
    PORT=$WEB_PORT HOSTNAME=127.0.0.1 NEXT_TELEMETRY_DISABLED=1 nohup node server.js < /dev/null > "$demo/frontend.log" 2>&1 &
    echo $! >> "$demo/pids"
    for _ in $(seq 60); do
        curl -fs "http://localhost:$API_PORT/healthz" > /dev/null && curl -fs "http://localhost:$WEB_PORT/login" > /dev/null && break
        sleep 1
    done
    curl -fs "http://localhost:$API_PORT/healthz" > /dev/null || { echo "the API did not start: $demo/api.log"; exit 1; }
    echo "demo at http://localhost:$WEB_PORT (API $API_PORT, index $INDEX)"
    ;;
stop)
    stop
    ;;
reset)
    stop
    curl -fs -X DELETE "$OPENSEARCH_URL/$INDEX,$INDEX-entities?ignore_unavailable=true" > /dev/null && echo "index $INDEX deleted" || echo "no index $INDEX"
    rm -rf "$demo"
    echo "out/demo removed"
    ;;
*)
    echo "usage: $0 start|stop|reset"
    exit 1
    ;;
esac
