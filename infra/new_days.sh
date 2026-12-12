#!/usr/bin/env bash
# The daily load of NOAA's new days for Indian stations (pipeline/load_new_days.py). For cron, in Linux or WSL:
#
#   30 2 * * * /path/to/india-heat-record/infra/new_days.sh >> "$HOME/heat/log/new_days.log" 2>&1
#
# NCEI posted the night's station files at about 01:00 UTC when this was written, so 02:30 UTC leaves a margin.
# On Windows, infra/schedule_new_days.ps1 runs this from Task Scheduler instead, because WSL does not run cron by itself.
#
# If ClickHouse is not running, this starts it for the run and stops it afterwards. flock skips a run while the
# previous one is still going; the loader also refuses to start a second copy.
# Python: $HEAT_PYTHON if set, else the repository's .venv: a Linux one, or from WSL the Windows one.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(dirname "$HERE")"
HEAT_HOME="${HEAT_HOME:-$HOME/heat}"
mkdir -p "$HEAT_HOME/log"

exec 9>"$HEAT_HOME/new_days.lock"
if ! flock -n 9; then
    echo "$(date -u +%FT%TZ) the previous run is still going; skipped"
    exit 0
fi

ping_clickhouse() { curl -sf --max-time 2 http://127.0.0.1:8123/ping >/dev/null; }
server_pid=""
stop_clickhouse() {
    if [ -n "$server_pid" ]; then
        kill "$server_pid" 2>/dev/null || true
        for _ in $(seq 60); do kill -0 "$server_pid" 2>/dev/null || break; sleep 1; done
    fi
}
trap stop_clickhouse EXIT

if ! ping_clickhouse; then
    mkdir -p "$HEAT_HOME/ch/log"
    cp "$HERE/clickhouse_config.xml" "$HEAT_HOME/ch/config.xml"
    cp "$HERE/users.xml" "$HEAT_HOME/ch/users.xml"
    # Not --daemon: a daemon changes directory, and the config's data path is relative to ~/heat/ch.
    cd "$HEAT_HOME/ch"
    nohup "$HEAT_HOME/bin/clickhouse" server --config-file=config.xml >/dev/null 2>&1 &
    server_pid=$!
    cd "$REPO"
    for _ in $(seq 60); do ping_clickhouse && break; sleep 1; done
    ping_clickhouse || { echo "$(date -u +%FT%TZ) ClickHouse did not start"; exit 1; }
fi

SCRIPT="$REPO/pipeline/load_new_days.py"
PYTHON="${HEAT_PYTHON:-}"
if [ -z "$PYTHON" ]; then
    if [ -x "$REPO/.venv/bin/python" ]; then
        PYTHON="$REPO/.venv/bin/python"
    elif [ -f "$REPO/.venv/Scripts/python.exe" ] && command -v wslpath >/dev/null; then
        PYTHON="$REPO/.venv/Scripts/python.exe"
        SCRIPT="$(wslpath -w "$SCRIPT")"
    else
        PYTHON=python3
    fi
fi
echo "$(date -u +%FT%TZ) loading new days"
"$PYTHON" "$SCRIPT"
