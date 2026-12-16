#!/bin/sh
# Runs the job against a stand-in for the snapshots API. usage: tests/run-tests.sh <snapshot.xml.gz> <Stops.csv>
# Needs a Darwin snapshot (any day) and the NaPTAN Stops.csv. Checks a first run (three finished days, 24 hourly snapshots each), a next-day run
# that fetches only the new day, and a run where no snapshots can be fetched (the published timetable must be kept and the run must fail).
set -e
cd "$(dirname "$0")/.."
SNAP="$1"; STOPS="$2"
rm -rf site work pub-test; mkdir -p cache pub-test; cp "$STOPS" cache/Stops.csv
python3 tests/mockapi.py 8765 "$SNAP" 2026-12-10 & MOCK=$!
trap 'kill $MOCK $WEB 2>/dev/null' EXIT
sleep 1
export RDM_KEY=testkey SNAP_API=http://127.0.0.1:8765/ SNAP_GAP=0.02 SNAP_PAUSE=0.1
WD_TODAY=2026-12-14 python3 update.py > /dev/null
cp site/national.rail.tt site/status.json pub-test/; (cd pub-test && python3 -m http.server 8766 >/dev/null 2>&1) & WEB=$!
sleep 1
PAGES_URL=http://127.0.0.1:8766 WD_TODAY=2026-12-15 python3 update.py > /dev/null
python3 - <<'P'
import json
st = json.load(open("site/status.json")); t = st["trains"]
assert t["newest"] == "2026-12-14" and t["days"] == 4, (t["newest"], t["days"])
assert [x["date"] for x in st["snapshots"]] == ["2026-12-14"], st["snapshots"]
assert st["completeDays"] == ["2026-12-11", "2026-12-12", "2026-12-13", "2026-12-14"], st["completeDays"]
assert t["trainsPerDay"]["2026-12-13"] == t["trainsPerDay"]["2026-12-14"]
print("ok: days held", sorted(t["trainsPerDay"]))
P
cp site/national.rail.tt site/status.json pub-test/
if PAGES_URL=http://127.0.0.1:8766 WD_TODAY=2026-12-22 python3 update.py > /dev/null 2>&1; then echo "failed run did not fail"; exit 1; fi
python3 - <<'P'
import json
st = json.load(open("site/status.json"))
assert st["errors"], "no error reported"
assert open("site/national.rail.tt").readline().split("\t")[3].strip() == "4", "published timetable not kept"
print("ok: failed run kept the timetable and reported:", st["errors"][0][:80])
P
rm -rf pub-test
