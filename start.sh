#!/usr/bin/env bash
# One-click launcher: build data if needed, start the server, open the map.
#   ./start.sh            start
#   ./start.sh --rebuild  re-run cleaning and precomputation first
set -euo pipefail

cd "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

HOST=127.0.0.1
PORT="${PORT:-8000}"
URL="http://$HOST:$PORT"

REBUILD=0
for arg in "$@"; do
  case "$arg" in
    --rebuild) REBUILD=1 ;;
    *) echo "Unknown option: $arg (only --rebuild is supported)"; exit 2 ;;
  esac
done

# Keep Anaconda (or any other Python) out of the import path.
unset PYTHONPATH PYTHONHOME CONDA_PREFIX CONDA_DEFAULT_ENV
export PYTHONNOUSERSITE=1

if [ ! -x .venv/bin/python ]; then
  echo "--> Creating .venv"
  python3 -m venv .venv
fi
# shellcheck disable=SC1091
source .venv/bin/activate
PY="$PWD/.venv/bin/python"

# import name : pip name
MISSING=()
for pair in fastapi:fastapi uvicorn:uvicorn scipy:scipy pyarrow:pyarrow geopandas:geopandas \
            shapely:shapely h3:h3 sklearn:scikit-learn pandas:pandas dotenv:python-dotenv; do
  "$PY" -c "import ${pair%%:*}" >/dev/null 2>&1 || MISSING+=("${pair##*:}")
done
if [ ${#MISSING[@]} -gt 0 ]; then
  echo "--> Installing: ${MISSING[*]}"
  "$PY" -m pip install --quiet "${MISSING[@]}"
fi

# Fail before the slow work if something else already holds the port.
if curl -s -o /dev/null --max-time 2 "$URL/health"; then
  echo "Port $PORT is already in use. Open $URL, or start with PORT=8001 ./start.sh"
  exit 1
fi

if [ "$REBUILD" -eq 1 ] \
   || [ ! -s data/processed/nyc_intersections_features.parquet ] \
   || [ ! -s data/processed/nyc_h3_land_grid.geojson ] \
   || ! grep -q '"share_park"' data/processed/nyc_h3_land_grid.geojson \
   || ! "$PY" -c 'import pyarrow.parquet as p, sys; sys.exit("ferry_t0_m" not in p.read_schema("data/processed/nyc_intersections_features.parquet").names)'; then
  echo "--> Preparing data"
  "$PY" src/pipeline/fetch_raw_data.py   # downloads only the raw files that are missing
  "$PY" src/cleaning/clean_transit.py
  "$PY" src/pipeline/precompute_intersections.py
fi

# Map overlays only, so a failed download never stops the app.
if [ "$REBUILD" -eq 1 ] || [ ! -s data/processed/transit_layers/subway.geojson ] \
   || ! grep -q '"ada"' data/processed/transit_layers/lirr.geojson 2>/dev/null; then
  echo "--> Building transit layers"
  "$PY" src/pipeline/build_transit_layers.py || echo "[Warning] Transit layers unavailable"
fi

"$PY" -m uvicorn src.app.server:app --host "$HOST" --port "$PORT" &
SERVER_PID=$!
trap 'kill "$SERVER_PID" 2>/dev/null || true' EXIT INT TERM HUP

READY=0
for _ in $(seq 1 120); do
  if curl -fs --max-time 2 "$URL/health" >/dev/null 2>&1; then READY=1; break; fi
  kill -0 "$SERVER_PID" 2>/dev/null || break
  sleep 0.25
done
if [ "$READY" -ne 1 ]; then
  echo "Server did not start; see the messages above."
  exit 1
fi

echo "--> Ready at $URL  (Ctrl+C to stop)"
if [ -z "${NO_BROWSER:-}" ]; then
  open -a "Google Chrome" "$URL" 2>/dev/null || open "$URL"
fi
wait "$SERVER_PID"
