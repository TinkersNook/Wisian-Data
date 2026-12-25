#!/bin/sh
# Runs the job against stand-ins for the snapshots API and the bus timetable download. usage: tests/run-tests.sh <snapshot.xml.gz> <Stops.csv>
# Needs a Darwin snapshot (any day) and the NaPTAN Stops.csv. Checks a first run (three finished days, 24 hourly snapshots each, and the bus
# files built), a next-day run that fetches only the new day and keeps the bus files, a run where no snapshots can be fetched (the published
# timetable must be kept and the run must fail), and a forced bus rebuild that fails (the published bus files must be kept). Also the track files:
# deferred while the bus data is rebuilt, built from a small map in the next run, kept while the map is unchanged or the files are young,
# rebuilt when the map changes and they are old, and a build that finds too little is rejected. usage: tests/run-tests.sh <snapshot.xml.gz> <Stops.csv> <small.map>
set -e
cd "$(dirname "$0")/.."
SNAP="$1"; STOPS="$2"; MAP="$3"
rm -rf site work pub-test map-test; mkdir -p cache pub-test map-test; cp "$STOPS" cache/Stops.csv; cp "$MAP" map-test/great-britain.map
python3 tests/mkbus.py cache/bus-test.zip
python3 tests/mockapi.py 8765 "$SNAP" 2026-12-10 cache/bus-test.zip & MOCK=$!
(cd map-test && python3 -m http.server 8767 >/dev/null 2>&1) & MAPS=$!
trap 'kill $MOCK $WEB $MAPS 2>/dev/null' EXIT
sleep 1
export TRACK_MAP_URL=http://127.0.0.1:8767/great-britain.map TRACK_MIN_SCALE=0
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
t = st["track"]
assert t["how"] == "static" and "waiting" in t, t
print("ok: track files waited for the bus rebuild")
P
cp site/national.rail.tt site/status.json site/manifest.json site/rail.json site/national.rail.ways site/national.rail.st site/national.rail.tube site/*.bus* pub-test/; (cd pub-test && python3 -m http.server 8766 >/dev/null 2>&1) & WEB=$!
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
k = st["track"]
assert k["how"] == "built" and k["counts"]["national.rail.ways"] > 0 and k["counts"]["national.rail.st"] > 0, k
rj = json.load(open("site/rail.json"))
import hashlib
for e in rj["files"]:
    if e["name"].startswith("national.rail.") and e["name"] != "national.rail.tt":
        assert hashlib.sha256(open("site/" + e["name"], "rb").read()).hexdigest() == e["sha256"], e["name"]
assert rj["track"]["counts"] == k["counts"] and rj["track"]["built"] == k["built"], rj.get("track")
print("ok: track files built from the map", k["counts"])
P
cp site/national.rail.tt site/status.json site/rail.json site/national.rail.ways site/national.rail.st site/national.rail.tube pub-test/
# unchanged map: kept
PAGES_URL=http://127.0.0.1:8766 WD_TODAY=2026-12-15 python3 update.py > /dev/null
python3 - <<'P'
import json
st = json.load(open("site/status.json")); k = st["track"]
assert k["how"] == "kept" and "failed" not in k and "waiting" not in k, k
assert json.load(open("site/rail.json"))["track"]["built"] == k["built"]
print("ok: track files kept while the map is unchanged")
P
# changed map but files young: kept
sleep 1; cp "$MAP" map-test/great-britain.map; touch map-test/great-britain.map; echo >> map-test/great-britain.map
PAGES_URL=http://127.0.0.1:8766 WD_TODAY=2026-12-15 python3 update.py > /dev/null
python3 - <<'P'
import json
k = json.load(open("site/status.json"))["track"]
assert k["how"] == "kept", k
print("ok: track files kept when the map changed but they are young")
P
# changed map and old files: rebuilt
PAGES_URL=http://127.0.0.1:8766 TRACK_KEEP_DAYS=0 WD_TODAY=2026-12-15 python3 update.py > /dev/null
python3 - <<'P'
import json
k = json.load(open("site/status.json"))["track"]
assert k["how"] == "built" and k["source"]["bytes"] > 0, k
print("ok: track files rebuilt when the map changed and they are old")
P
cp site/status.json site/rail.json site/national.rail.ways site/national.rail.st site/national.rail.tube pub-test/
# a read that finds too little is rejected and the published files stay
TRACK_FORCE=true TRACK_MIN_SCALE=1 PAGES_URL=http://127.0.0.1:8766 WD_TODAY=2026-12-15 python3 update.py > /dev/null 2>&1
python3 - <<'P'
import json, hashlib
st = json.load(open("site/status.json")); rj = json.load(open("site/rail.json"))
assert any(e.startswith("track data") for e in st["errors"]), st["errors"]
assert "failed" in st["track"] and st["track"]["how"] == "kept", st["track"]
for e in rj["files"]:
    if e["name"].startswith("national.rail.") and e["name"] != "national.rail.tt":
        assert hashlib.sha256(open("site/" + e["name"], "rb").read()).hexdigest() == e["sha256"], e["name"]
print("ok: a track read that found too little was rejected and the published files kept")
P
cp site/national.rail.tt site/status.json pub-test/
PAGES_URL=http://127.0.0.1:8766 WD_TODAY=2026-12-22 python3 update.py > /dev/null 2>&1
python3 - <<'P'
import json
st = json.load(open("site/status.json"))
assert st["errors"], "no error reported"
assert open("site/national.rail.tt").readline().split("\t")[3].strip() == "4", "published timetable not kept"
import os; assert not os.path.exists("work/hold"), open("work/hold").read()
print("ok: a run with no snapshots passed quietly, kept the timetable and reported:", st["errors"][0][:80])
P
if BUS_FORCE=true BODS_KEY=wrong PAGES_URL=http://127.0.0.1:8766 WD_TODAY=2026-12-15 python3 update.py > /dev/null 2>&1; then echo "a rejected key did not fail the run"; exit 1; fi
python3 - <<'P'
import json, os
st = json.load(open("site/status.json"))
assert any(e.startswith("bus data") for e in st["errors"]), st["errors"]
assert os.path.exists("site/great-britain.map.bus.routes") and os.path.exists("site/manifest.json"), "published bus files not kept"
assert any("kept the published bus files" in n for n in st["notes"]), st["notes"]
print("ok: failed bus rebuild kept the published bus files")
P
# published data unreachable: nothing is published
PAGES_URL=http://127.0.0.1:9 WD_TODAY=2026-12-15 python3 update.py > /dev/null 2>&1
test -s work/hold && echo "ok: published data unreachable, nothing published"
rm -rf pub-test
