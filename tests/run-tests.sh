#!/bin/sh
# Runs the job against stand-ins for the snapshots API and the bus timetable download. usage: tests/run-tests.sh <snapshot.xml.gz> <Stops.csv>
# Needs a Darwin snapshot (any day) and the NaPTAN Stops.csv. Checks a first run (three finished days, 24 hourly snapshots each, and the bus
# files built), a next-day run that fetches only the new day and keeps the bus files, a run where no snapshots can be fetched (the published
# timetable must be kept and the run must fail), and a forced bus rebuild that fails (the published bus files must be kept).
set -e
cd "$(dirname "$0")/.."
SNAP="$1"; STOPS="$2"
rm -rf site work pub-test; mkdir -p cache pub-test; cp "$STOPS" cache/Stops.csv
python3 tests/mkbus.py cache/bus-test.zip
python3 tests/mockapi.py 8765 "$SNAP" 2026-12-10 cache/bus-test.zip & MOCK=$!
trap 'kill $MOCK $WEB 2>/dev/null' EXIT
sleep 1
export RDM_KEY=testkey SNAP_API=http://127.0.0.1:8765/ SNAP_GAP=0.02 SNAP_PAUSE=0.1 BODS_KEY=testkey BODS_URL=http://127.0.0.1:8765 BUS_MIN_SCALE=0
WD_TODAY=2026-12-14 python3 update.py > /dev/null
python3 - <<'P'
import json
st = json.load(open("site/status.json")); b = st["buses"]
assert not st["errors"], st["errors"]
assert b["stops"] == {"great-britain.map": 6, "South East.map": 3}, b
m = json.load(open("site/manifest.json"))
assert [e["name"] for e in m["files"]][:3] == ["great-britain.map.bus", "great-britain.map.bus.lines", "great-britain.map.bus.routes"], m
print("ok: bus files built", b["stops"])
P
cp site/national.rail.tt site/status.json site/manifest.json site/*.bus* pub-test/; (cd pub-test && python3 -m http.server 8766 >/dev/null 2>&1) & WEB=$!
sleep 1
PAGES_URL=http://127.0.0.1:8766 WD_TODAY=2026-12-15 python3 update.py > /dev/null
python3 - <<'P'
import json
st = json.load(open("site/status.json")); t = st["trains"]
assert t["newest"] == "2026-12-14" and t["days"] == 4, (t["newest"], t["days"])
assert [x["date"] for x in st["snapshots"]] == ["2026-12-14"], st["snapshots"]
assert st["completeDays"] == ["2026-12-11", "2026-12-12", "2026-12-13", "2026-12-14"], st["completeDays"]
assert t["trainsPerDay"]["2026-12-13"] == t["trainsPerDay"]["2026-12-14"]
assert "kept" in st["buses"], st["buses"]
print("ok: days held", sorted(t["trainsPerDay"]), "| bus files kept")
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
if BUS_FORCE=true BODS_KEY=wrong PAGES_URL=http://127.0.0.1:8766 WD_TODAY=2026-12-15 python3 update.py > /dev/null 2>&1; then echo "bus failure did not fail the run"; exit 1; fi
python3 - <<'P'
import json, os
st = json.load(open("site/status.json"))
assert any(e.startswith("bus data") for e in st["errors"]), st["errors"]
assert os.path.exists("site/great-britain.map.bus.routes") and os.path.exists("site/manifest.json"), "published bus files not kept"
assert any("kept the published bus files" in n for n in st["notes"]), st["notes"]
print("ok: failed bus rebuild kept the published bus files")
P
rm -rf pub-test
