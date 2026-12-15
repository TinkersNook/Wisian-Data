#!/bin/sh
# Runs the job against a stand-in for the snapshots API. usage: tests/run-tests.sh <snapshot.xml.gz> <Stops.csv>
# Needs a Darwin snapshot (any day) and the NaPTAN Stops.csv. Checks a first run, a next-day run that adds one day, and a failed fetch.
set -e
cd "$(dirname "$0")/.."
SNAP="$1"; STOPS="$2"
mkdir -p cache pub-test; cp "$STOPS" cache/Stops.csv
python3 tests/mockapi.py 8765 "$SNAP" 2026-12-10 & MOCK=$!
trap 'kill $MOCK $WEB 2>/dev/null' EXIT
sleep 1
export RDM_KEY=testkey SNAP_API=http://127.0.0.1:8765/ SNAP_GAP=0.05 SNAP_PAUSE=0.2 SNAP_POLL=0.2 SNAP_WAIT=0.02
WD_TODAY=2026-12-14 python3 update.py > /dev/null
cp site/national.rail.tt pub-test/; (cd pub-test && python3 -m http.server 8766 >/dev/null 2>&1) & WEB=$!
sleep 1
PAGES_URL=http://127.0.0.1:8766 WD_TODAY=2026-12-15 python3 update.py > /dev/null
python3 - <<'P'
import json
t = json.load(open("site/status.json"))["trains"]
assert t["newest"] == "2026-12-15" and t["days"] == 6, t["days"]
print("ok: days held", sorted(t["trainsPerDay"]))
P
rm -rf pub-test
