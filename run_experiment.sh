#!/usr/bin/env bash
set -euo pipefail

# =============================================================
# PG PK Benchmark — Experiment Runner
#
# Runs ONE complete experiment (one PK strategy) with 3 index
# phases: no_indexes → wrong_indexes → best_indexes
#
# Usage:
#   ./run_experiment.sh <experiment_type>
#
# Where experiment_type is one of:
#   bigserial, uuid_v4, uuid_v7, composite
# =============================================================

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$SCRIPT_DIR"

# ---- Config ----
DB_USER="bench"
DB_PASS="bench_secret_2024"
DB_NAME="pgbench"
DB_HOST="localhost"
DB_PORT_DIRECT=5432
DB_PORT_BOUNCER=6432
DB_URL_DIRECT="postgresql://${DB_USER}:${DB_PASS}@${DB_HOST}:${DB_PORT_DIRECT}/${DB_NAME}"
DB_URL_BOUNCER="postgresql://${DB_USER}:${DB_PASS}@${DB_HOST}:${DB_PORT_BOUNCER}/${DB_NAME}"
SERVER_PORT=8080
SERVER_PID=""
K6_DURATION="5m"
K6_VUS=100

INDEX_STRATEGIES=("no_indexes" "wrong_indexes" "best_indexes")

# ---- Helpers ----

timestamp() { date "+%Y-%m-%d_%H-%M-%S"; }

log() { echo -e "\n\033[1;36m▸ $*\033[0m"; }
warn() { echo -e "\033[1;33m⚠ $*\033[0m"; }
err()  { echo -e "\033[1;31m✖ $*\033[0m" >&2; exit 1; }

wait_for_pg() {
    log "Waiting for PostgreSQL to be ready..."
    for i in $(seq 1 30); do
        if PGPASSWORD="$DB_PASS" psql -h "$DB_HOST" -p "$DB_PORT_DIRECT" -U "$DB_USER" -d "$DB_NAME" -c "SELECT 1" &>/dev/null; then
            echo "  PostgreSQL is ready."
            return
        fi
        sleep 2
    done
    err "PostgreSQL did not become ready in 60 seconds."
}

wait_for_server() {
    log "Waiting for HTTP server on port $SERVER_PORT..."
    for i in $(seq 1 30); do
        if curl -sf "http://localhost:${SERVER_PORT}/health" &>/dev/null; then
            echo "  HTTP server is ready."
            return
        fi
        sleep 1
    done
    err "HTTP server did not become ready in 30 seconds."
}

stop_server() {
    if [ -n "$SERVER_PID" ] && kill -0 "$SERVER_PID" 2>/dev/null; then
        log "Stopping HTTP server (PID $SERVER_PID)..."
        kill "$SERVER_PID" 2>/dev/null || true
        wait "$SERVER_PID" 2>/dev/null || true
        SERVER_PID=""
    fi
}

run_sql() {
    local file="$1"
    log "Running SQL: $file"
    PGPASSWORD="$DB_PASS" psql -h "$DB_HOST" -p "$DB_PORT_DIRECT" -U "$DB_USER" -d "$DB_NAME" -f "$file"
}

# ---- Validate args ----

EXPERIMENT_TYPE="${1:-}"

if [[ -z "$EXPERIMENT_TYPE" ]]; then
    echo "Usage: $0 <experiment_type>"
    echo "  experiment_type: bigserial | uuid_v4 | uuid_v7 | composite"
    exit 1
fi

case "$EXPERIMENT_TYPE" in
    bigserial|uuid_v4|uuid_v7|composite) ;;
    *) err "Unknown experiment type: $EXPERIMENT_TYPE" ;;
esac

RUN_ID="$(timestamp)"
RESULTS_BASE="results/${EXPERIMENT_TYPE}/${RUN_ID}"
mkdir -p "$RESULTS_BASE"

# Trap to clean up server on exit
trap stop_server EXIT

# =============================================================
# STEP 0: Ensure Docker containers are running
# =============================================================
log "Ensuring Docker containers are up..."
docker compose up -d
wait_for_pg

# =============================================================
# STEP 1: Reset database and apply migration
# =============================================================
log "Resetting database schema..."
run_sql "migrations/${EXPERIMENT_TYPE}.sql"

# =============================================================
# STEP 2: Seed data (20M rows)
# =============================================================
log "Seeding data for experiment: $EXPERIMENT_TYPE"
python3 seed/seed.py \
    --experiment-type "$EXPERIMENT_TYPE" \
    --db-url "$DB_URL_DIRECT" \
    2>&1 | tee "$RESULTS_BASE/seed.log"

# =============================================================
# STEP 3: Run 3 index phases
# =============================================================
for STRATEGY in "${INDEX_STRATEGIES[@]}"; do
    PHASE_DIR="${RESULTS_BASE}/${STRATEGY}"
    mkdir -p "$PHASE_DIR"

    echo ""
    echo "============================================================"
    echo "  EXPERIMENT: $EXPERIMENT_TYPE"
    echo "  INDEX STRATEGY: $STRATEGY"
    echo "  RUN ID: $RUN_ID"
    echo "============================================================"

    # ---- 3a: Apply index strategy ----
    run_sql "indexes/${STRATEGY}.sql"

    # ---- 3b: VACUUM ANALYZE ----
    log "Running VACUUM ANALYZE..."
    PGPASSWORD="$DB_PASS" psql -h "$DB_HOST" -p "$DB_PORT_DIRECT" \
        -U "$DB_USER" -d "$DB_NAME" \
        -c "VACUUM ANALYZE chat; VACUUM ANALYZE chat_message; VACUUM ANALYZE chat_message_media;"

    # ---- 3c: Start HTTP server ----
    log "Starting HTTP server (experiment=$EXPERIMENT_TYPE, port=$SERVER_PORT)..."
    stop_server
    EXPERIMENT_TYPE="$EXPERIMENT_TYPE" \
    DATABASE_URL="$DB_URL_BOUNCER" \
    PORT="$SERVER_PORT" \
        python3 server/app.py > "$PHASE_DIR/server.log" 2>&1 &
    SERVER_PID=$!
    wait_for_server

    # ---- 3d: Collect pre-test metrics ----
    log "Collecting BEFORE metrics..."
    python3 metrics/collect.py \
        --phase before \
        --db-url "$DB_URL_DIRECT" \
        --experiment-type "$EXPERIMENT_TYPE" \
        --index-strategy "$STRATEGY" \
        --output-dir "$PHASE_DIR"

    # ---- 3e: Run k6 load test ----
    log "Running k6 benchmark (${K6_VUS} VUs, ${K6_DURATION})..."
    k6 run \
        -e "BASE_URL=http://localhost:${SERVER_PORT}" \
        --summary-export "$PHASE_DIR/k6_summary.json" \
        k6/benchmark.js \
        2>&1 | tee "$PHASE_DIR/k6_output.log"

    # ---- 3f: Collect post-test metrics ----
    log "Collecting AFTER metrics..."
    python3 metrics/collect.py \
        --phase after \
        --db-url "$DB_URL_DIRECT" \
        --experiment-type "$EXPERIMENT_TYPE" \
        --index-strategy "$STRATEGY" \
        --output-dir "$PHASE_DIR"

    # ---- 3g: Stop HTTP server ----
    stop_server

    echo ""
    log "Phase '$STRATEGY' complete. Results in: $PHASE_DIR/"
done

# =============================================================
# SUMMARY
# =============================================================
echo ""
echo "============================================================"
echo "  EXPERIMENT COMPLETE: $EXPERIMENT_TYPE"
echo "  RUN ID: $RUN_ID"
echo "  Results directory: $RESULTS_BASE/"
echo ""
echo "  Phase results:"
for STRATEGY in "${INDEX_STRATEGIES[@]}"; do
    echo "    - $RESULTS_BASE/$STRATEGY/"
    echo "        report.txt, k6_summary.json, deltas.json"
done
echo "============================================================"
