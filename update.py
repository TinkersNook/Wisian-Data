"""Daily data job: builds the folder that is published as the data address of the app.

Train times come from the Darwin snapshots of each finished day (RDM_KEY secret). Bus stops, routes, lines and departure times are built about
weekly from the Bus Open Data Service timetables (England, BODS_KEY secret) and the Traveline National Dataset (Scotland and Wales,
TNDS_USER and TNDS_PASSWORD secrets). The track, station and Underground files are rebuilt from the
Mapsforge Great Britain map when that map has changed and the published files are at least four weeks old; static/ holds the first copies.
The site is always completed from what is already published, and new data that is partial or much smaller than the published data is not used.
When a published file cannot be carried over, work/hold is written and nothing is published. Faults are listed in status.json; the job exits
with an error, so that GitHub sends an email, only when a key is missing or rejected.
"""
import os, sys, json, time, glob, shutil, hashlib, datetime, subprocess, urllib.parse, urllib.request, urllib.error, traceback

here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(here, "lib"))
import rdm, trains, tnds
import inspect
if "complete" not in inspect.signature(trains.build).parameters:
    sys.exit("lib/trains.py is older than update.py: upload every file of the job together (update.py and all of lib/)")

SITE = os.path.join(here, "site")
WORK = os.path.join(here, "work")
CACHE = os.path.join(here, "cache")
NAPTAN_URLS = ["https://naptan.api.dft.gov.uk/v1/access-nodes?dataFormat=csv"]
TT = "national.rail.tt"
SNAP_DAYS = int(os.environ.get("SNAP_DAYS", "3"))
MIN_HOURS = int(os.environ.get("SNAP_MIN_HOURS", "20"))
BODS = os.environ.get("BODS_URL", "https://data.bus-data.dft.gov.uk").rstrip("/")
BODS_KEY = os.environ.get("BODS_KEY", "").strip()
TNDS_USER = os.environ.get("TNDS_USER", "").strip()
TNDS_PASSWORD = os.environ.get("TNDS_PASSWORD", "")
TNDS_REGIONS = ["S", "W"]
TNDS_KEEP = datetime.timedelta(days=42)    # how long published data with Scotland and Wales is preferred to a rebuild without them
BUS_FORCE = os.environ.get("BUS_FORCE", "") == "true"
BUS_KEEP = datetime.timedelta(days=6, hours=12)
# The maps the bus files are made for and their areas (south, west, north, east); the app takes a file for each map it has, and the
# country's file stands alone. The bounds are those of the Mapsforge great-britain.map widened by 0.0005 degrees.
BUS_AREAS = {"great-britain.map": (49.4225, -15.0915, 61.2365, 2.6145), "South East.map": (50.708255, -0.157446, 51.474469, 1.46757)}
BUS_MIN_STOPS = {"great-britain.map": 100000, "South East.map": 5000}   # fewer stops than this means the timetables were not read properly
BUS_MIN_SCALE = float(os.environ.get("BUS_MIN_SCALE", "1"))
BUS_SUFFIXES = (".bus", ".bus.lines", ".bus.routes")
BUS_FILES = [n + x for n in BUS_AREAS for x in BUS_SUFFIXES]
TIMES_FILES = [n + ".bus.times" for n in BUS_AREAS]     # carried over when published; older published data has none
# The track, station and Underground files are read from the Mapsforge Great Britain map (the one the app offers). They are rebuilt only when the
# map has changed since the published files were made and those are TRACK_KEEP old, and not in a run that rebuilds the bus data (the next run does it).
TRACK_URLS = [os.environ["TRACK_MAP_URL"]] if os.environ.get("TRACK_MAP_URL") else [
    "https://ftp-stud.hs-esslingen.de/pub/Mirrors/download.mapsforge.org/maps/v5/europe/great-britain.map",
    "https://download.mapsforge.org/maps/v5/europe/great-britain.map"]
TRACK_FORCE = os.environ.get("TRACK_FORCE", "") == "true"
TRACK_KEEP = datetime.timedelta(days=float(os.environ.get("TRACK_KEEP_DAYS", "28")))
TRACK_FILES = ["national.rail.ways", "national.rail.st", "national.rail.tube"]
TRACK_MIN = {"national.rail.ways": 60000, "national.rail.st": 2000, "national.rail.tube": 1000}   # lines per file below which the map was not read properly
TRACK_MIN_SCALE = float(os.environ.get("TRACK_MIN_SCALE", "1"))
KEY = os.environ.get("RDM_KEY", "").strip()
PAGES = os.environ.get("PAGES_URL", "").rstrip("/")
today = datetime.date.fromisoformat(os.environ["WD_TODAY"]) if os.environ.get("WD_TODAY") else datetime.datetime.now(datetime.timezone.utc).date()
status = {"generated": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "errors": [], "notes": []}


def log(*a): print(*a, flush=True)


def sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""): h.update(b)
    return h.hexdigest()


def get(url, path, tries=3):
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "wisian-data-job"})
            with urllib.request.urlopen(req, timeout=600) as r, open(path + ".part", "wb") as f:
                shutil.copyfileobj(r, f, 1 << 20)
            os.replace(path + ".part", path); return True
        except urllib.error.HTTPError as e:
            if e.code == 404: return False
            err = e
        except Exception as e:
            err = e
        if i == tries - 1: raise err
        time.sleep(10 * (i + 1))


def naptan():
    """The NaPTAN stop file, re-downloaded when the cached copy is over a week old; an older copy is used if the download fails."""
    os.makedirs(CACHE, exist_ok=True)
    p = os.path.join(CACHE, "Stops.csv")
    if os.path.exists(p) and time.time() - os.path.getmtime(p) < 7 * 86400: return p
    why = []
    for u in NAPTAN_URLS:
        try:
            get(u, p); log("NaPTAN stop file downloaded"); return p
        except Exception as e:
            why.append(str(e))
    if os.path.exists(p):
        status["notes"].append("NaPTAN download failed (%s); used the older copy" % "; ".join(why)); return p
    raise RuntimeError("no NaPTAN stop file: " + "; ".join(why))


def build_trains():
    prev = os.path.join(WORK, "previous.tt")
    have_prev = False
    if PAGES:
        try: have_prev = get(PAGES + "/" + TT, prev)
        except Exception as e: status["errors"].append("could not read the published timetable: %s" % e)
    nap = naptan()
    with open(nap, encoding="utf-8", errors="replace") as f: status["naptanColumns"] = f.readline().strip().lstrip("\ufeff").split(",")
    st = trains.Stations(nap)
    held = trains.dates_held(prev, st) if have_prev else set()
    status["previousDays"] = sorted(held)
    if not KEY: raise RuntimeError("RDM_KEY is not set")
    os.makedirs(WORK, exist_ok=True)
    complete = set()
    if PAGES:
        try:
            sp = os.path.join(WORK, "previous-status.json")
            if get(PAGES + "/status.json", sp): complete = set(json.load(open(sp, encoding="utf-8")).get("completeDays", [])) & held
        except Exception as e: status["notes"].append("could not read the published status: %s" % e)
    status["completeDays"] = sorted(complete)     # kept in the report even when a later step fails
    # A snapshot holds only part of a day's trains, so a day is built from all 24 hourly snapshots of that day. Only finished days (yesterday
    # and the days before it, as far back as the API keeps) are used; a day counts as complete when at least MIN_HOURS hours were fetched.
    groups, fetched, tried, newly, partial, fatal = [], [], [], set(), set(), None
    for back in range(1, SNAP_DAYS + 1):
        day = (today - datetime.timedelta(days=back)).isoformat()
        if day in complete: continue
        paths, missing = rdm.fetch_day(KEY, day, range(24), WORK)
        tried.append({"date": day, "hours": len(paths), "missing": missing[:6]})
        if any(m["why"].startswith(("HTTP 401", "HTTP 403")) for m in missing): status["actionNeeded"] = "the rail data key was rejected: check the RDM subscription and RDM_KEY"
        log("snapshots of", day, ":", len(paths), "of 24 hours")
        fetched.extend(paths)
        if paths: groups.append(paths)
        if len(paths) >= MIN_HOURS: newly.add(day); continue
        partial.add(day)
        if back == 1: fatal = "only %d of 24 hourly snapshots of %s could be fetched" % (len(paths), day)
    status["snapshots"] = tried
    out = os.path.join(WORK, TT)
    seeds = sorted(glob.glob(os.path.join(here, "seed", "*_v8.xml.gz")))
    rep = trains.build(groups, nap, prev if have_prev else None, out, fill=seeds, complete=complete | newly, partial=partial)
    status["completeDays"] = sorted(((complete - {d for d, _ in rep["added"]}) | newly | {d for d, _ in rep["filled"]}) & set(rep["trainsPerDay"]))
    rep["seedFiles"] = len(seeds)
    if rep["stations"] < 1500 or max(rep["trainsPerDay"].values()) < 8000:
        raise RuntimeError("the new timetable looks incomplete (%d stations, %s trains per day)" % (rep["stations"], rep["trainsPerDay"]))
    status["trains"] = rep
    shutil.copy(out, os.path.join(SITE, TT))
    for f in fetched: os.remove(f)
    if fatal: raise RuntimeError(fatal)


def bus_fetch(prev, any_age):
    """Copies the bus files listed in the previously published manifest [prev] into the site, checked against their checksums, and writes the
    manifest. True when all of them were there (and, unless [any_age], less than a week old)."""
    if not (PAGES and prev):
        return False
    try:
        if not any_age and datetime.datetime.now(datetime.timezone.utc) - datetime.datetime.strptime(
                prev["generated"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=datetime.timezone.utc) >= BUS_KEEP:
            return False
        listed = {e["name"]: e for e in prev["files"]}
        if any(n not in listed for n in (BUS_FILES if any_age else BUS_FILES + TIMES_FILES)):
            return False
        names = BUS_FILES + [n for n in TIMES_FILES if n in listed]
        for n in names:
            dest = os.path.join(SITE, n)
            if not get(PAGES + "/" + urllib.parse.quote(n), dest) or sha(dest) != listed[n].get("sha256"):
                return False
    except Exception as e:
        status["notes"].append("could not keep the published bus files: %s" % e); return False
    json.dump({"generated": prev["generated"], "source": prev.get("source", ""), "files": [listed[n] for n in names]},
              open(os.path.join(SITE, "manifest.json"), "w", encoding="utf-8"), indent=2)
    return True


def tnds_zips(prev):
    """The Scotland and Wales timetable zips. When one cannot be had, the build stops (so the published files stay) while the published data
    holds both and is recent enough; otherwise it goes on without it."""
    got, failed = [], []
    for region in TNDS_REGIONS:
        path = os.path.join(WORK, "tnds-%s.zip" % region)
        for attempt in (1, 2):
            try:
                if not (TNDS_USER and TNDS_PASSWORD): raise RuntimeError("TNDS_USER and TNDS_PASSWORD are not both set")
                tnds.fetch(TNDS_USER, TNDS_PASSWORD, region, path)
                got.append(path); break
            except Exception as e:
                if attempt == 2: failed.append("%s: %s" % (region, str(e).replace(TNDS_USER or "\0", "<user>")[:160]))
                else: time.sleep(float(os.environ.get("TNDS_PAUSE", "30")))
    if failed:
        why = "Traveline timetables not downloaded (%s)" % "; ".join(failed)
        if prev and "Traveline" in prev.get("source", "") and datetime.datetime.now(datetime.timezone.utc) - datetime.datetime.strptime(
                prev["generated"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=datetime.timezone.utc) < TNDS_KEEP:
            raise RuntimeError(why)
        status["notes"].append(why + "; bus data built without them")
    return got


def make_buses(nap, prev):
    """Downloads the timetables and builds the bus files for each area in BUS_AREAS into the site."""
    if not BODS_KEY: raise RuntimeError("BODS_KEY is not set")
    zp = os.path.join(WORK, "buses.zip")
    out = os.path.join(WORK, "bus")
    shutil.rmtree(out, ignore_errors=True); os.makedirs(out)
    t0 = time.time()
    if not get(BODS + "/timetable/download/bulk_archive?" + urllib.parse.urlencode({"api_key": BODS_KEY}), zp):
        raise RuntimeError("the bus timetable download was not found")
    status["buses"] = {"zipBytes": os.path.getsize(zp), "downloadSeconds": int(time.time() - t0)}
    log("bus timetables downloaded:", status["buses"])
    extra = tnds_zips(prev)
    status["buses"]["traveline"] = [os.path.basename(p) for p in extra]
    cmd = [sys.executable, "-I", os.path.join(here, "lib", "busexport.py"), nap, zp] + extra + ["--no-cache", "--publish", SITE]
    for name, box in BUS_AREAS.items(): cmd += ["--area", "%s=%s" % (os.path.join(out, name), ",".join(str(v) for v in box))]
    r = subprocess.run(cmd, timeout=90 * 60, stdout=subprocess.PIPE, text=True)
    print(r.stdout, flush=True)
    status["buses"]["read"] = [l for l in r.stdout.splitlines() if ".zip: " in l]     # what each timetable source gave
    if r.returncode != 0: raise RuntimeError("the bus export failed (exit %d)" % r.returncode)
    j = json.load(open(os.path.join(SITE, "manifest.json"), encoding="utf-8"))
    if len(extra) < len(TNDS_REGIONS):      # the source names Traveline only when both regions are in
        j["source"] = "Bus Open Data Service (Open Government Licence v3.0) and NaPTAN"
        json.dump(j, open(os.path.join(SITE, "manifest.json"), "w", encoding="utf-8"), indent=2)
    counts = {e["map"]: e["stops"] for e in j["files"]}
    status["buses"].update({"seconds": int(time.time() - t0), "stops": counts, "bytes": {e["name"]: e["bytes"] for e in j["files"]}})
    old = {e["map"]: e.get("stops", 0) for e in (prev or {}).get("files", [])}
    low = [n for n, m in BUS_MIN_STOPS.items() if counts.get(n, 0) < max(m * BUS_MIN_SCALE, 0.8 * old.get(n, 0))]
    if low: raise RuntimeError("the bus data looks incomplete (stops: %s, published: %s)" % (counts, old))
    for p in [zp] + extra: os.remove(p)


def build_buses():
    """The bus files and manifest.json of the site: the published ones when under a week old, otherwise rebuilt from the BODS timetables.
    When the build fails the published files stay (or, on a first run, the copies in static/), and the run reports the error."""
    prev = None
    if PAGES:
        try:
            p = os.path.join(WORK, "previous-manifest.json")
            if get(PAGES + "/manifest.json", p): prev = json.load(open(p, encoding="utf-8"))
        except Exception as e: status["notes"].append("could not read the published bus list: %s" % e)
    if not BUS_FORCE and bus_fetch(prev, False):
        status["buses"] = {"kept": prev["generated"]}; return
    try:
        make_buses(naptan(), prev)
    except Exception as e:
        status["errors"].append("bus data: %s" % e); traceback.print_exc()
        for n in BUS_FILES + TIMES_FILES + ["manifest.json"]:
            if os.path.exists(os.path.join(SITE, n)): os.remove(os.path.join(SITE, n))
        if bus_fetch(prev, True):
            status["notes"].append("kept the published bus files from %s" % prev["generated"])
        else:
            for n in os.listdir(os.path.join(here, "static")):
                if n.endswith(BUS_SUFFIXES) or n == "manifest.json": shutil.copy(os.path.join(here, "static", n), SITE)
            status["notes"].append("used the bus files in static/")


def read_published(name):
    """A published JSON file of the data address, or None when there is none yet or it cannot be read."""
    if not PAGES: return None
    try:
        p = os.path.join(WORK, "previous-" + name)
        return json.load(open(p, encoding="utf-8")) if get(PAGES + "/" + name, p) else None
    except Exception as e:
        status["notes"].append("could not read the published %s: %s" % (name, e)); return None


def map_head():
    """What the map server says about the Great Britain map (modified date and size), from the first address that answers."""
    why = []
    for u in TRACK_URLS:
        try:
            req = urllib.request.Request(u, method="HEAD", headers={"User-Agent": "wisian-data-job"})
            with urllib.request.urlopen(req, timeout=60) as r:
                return {"url": u, "lastModified": r.headers.get("Last-Modified", ""), "bytes": int(r.headers.get("Content-Length") or 0)}
        except Exception as e:
            why.append("%s: %s" % (u, e))
    raise RuntimeError("the map server did not answer (%s)" % "; ".join(why))


def track_fetch(prev):
    """Copies the track files listed in the published rail.json [prev] into the site, checked against their checksums. True when all were there."""
    if not (PAGES and prev): return False
    try:
        listed = {e["name"]: e for e in prev.get("files", [])}
        if any(n not in listed for n in TRACK_FILES): return False
        for n in TRACK_FILES:
            dest = os.path.join(SITE, n)
            if not get(PAGES + "/" + n, dest) or sha(dest) != listed[n].get("sha256"): return False
    except Exception as e:
        status["notes"].append("could not keep the published track files: %s" % e); return False
    return True


def lines_in(path):
    with open(path, encoding="utf-8") as f: return sum(1 for _ in f)


def make_track(source):
    """Downloads the Great Britain map and reads its railway lines, stations and Underground tunnels into the site."""
    t0 = time.time()
    mp = os.path.join(WORK, "great-britain.map")
    out = os.path.join(WORK, "track")
    if not get(source["url"], mp): raise RuntimeError("the map was not found at " + source["url"])
    with open(mp, "rb") as f:
        if not f.read(20).startswith(b"mapsforge binary OSM"): raise RuntimeError("the downloaded file is not a Mapsforge map")
    log("map downloaded:", os.path.getsize(mp), "bytes")
    r = subprocess.run([sys.executable, os.path.join(here, "lib", "railnational.py"), mp, out, str(os.cpu_count() or 2)], timeout=150 * 60)
    os.remove(mp)
    if r.returncode != 0: raise RuntimeError("reading the map failed (exit %d)" % r.returncode)
    made = {n: out + n[len("national"):] for n in TRACK_FILES}      # national.rail.ways -> <out>.rail.ways
    counts = {n: lines_in(p) for n, p in made.items()}
    low = [n for n, m in TRACK_MIN.items() if counts[n] < m * TRACK_MIN_SCALE]
    if low: raise RuntimeError("the track files look incomplete (lines: %s)" % counts)
    for n, p in made.items(): shutil.copy(p, os.path.join(SITE, n))
    status["track"] = {"how": "built", "built": status["generated"], "source": {k: source[k] for k in ("url", "lastModified", "bytes")},
                       "counts": counts, "seconds": int(time.time() - t0)}


def build_track(buses_rebuilt):
    """The track, station and Underground files of the site: the published ones, rebuilt from the map when it has changed (see TRACK_KEEP).
    When the rebuild fails the published files stay (or, on a first run, the copies in static/), and the run reports the error."""
    prev = read_published("rail.json")
    made = (prev or {}).get("track") or {}
    kept = track_fetch(prev)
    if not kept: status["notes"].append("using the track files in static/")
    status["track"] = dict(made, how="kept") if made else {"how": "static"}
    try:
        source = map_head()
    except Exception as e:
        status["notes"].append("map not checked: %s" % e); return
    old = made.get("source") or {}
    changed = source["lastModified"] != old.get("lastModified") or source["bytes"] != old.get("bytes")
    age_ok = not made or datetime.datetime.now(datetime.timezone.utc) - datetime.datetime.strptime(
        made["built"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=datetime.timezone.utc) >= TRACK_KEEP
    if not (TRACK_FORCE or (changed and age_ok)): return
    if buses_rebuilt and not TRACK_FORCE:
        status["track"]["waiting"] = "the map changed; it is read in the next run, after the bus data"; return
    try:
        make_track(source)
    except Exception as e:
        status["errors"].append("track data: %s" % e); traceback.print_exc()
        status["track"]["failed"] = str(e)


def hold_reason():
    """Why the site must not replace the published one, or None."""
    if not PAGES: return None
    for name in ("rail.json", "manifest.json"):
        try:
            p = os.path.join(WORK, "published-" + name)
            if not get(PAGES + "/" + name, p): continue
            listed = [e["name"] for e in json.load(open(p, encoding="utf-8")).get("files", [])]
        except Exception as e:
            return "the published %s could not be read (%s)" % (name, e)
        lost = [n for n in listed if not os.path.exists(os.path.join(SITE, n))]
        if lost: return "published files could not be carried over: %s" % ", ".join(lost)
    if "used the bus files in static/" in status["notes"] and os.path.exists(os.path.join(WORK, "published-manifest.json")):
        return "the published bus files could not be carried over"
    return None


def action_needed():
    """What only the owner can put right (a missing or rejected key), or None."""
    if status.get("actionNeeded"): return status["actionNeeded"]
    for e in status["errors"]:
        if "_KEY is not set" in e: return e
        if e.startswith("bus data") and ("HTTP Error 401" in e or "HTTP Error 403" in e): return "the bus data key was rejected: check BODS_KEY"
    return None


def finish():
    """rail.json and manifest.json for the folder as it stands."""
    rj = os.path.join(SITE, "rail.json")
    j = json.load(open(rj, encoding="utf-8")) if os.path.exists(rj) else {"files": []}
    tt = os.path.join(SITE, TT)
    j["files"] = [x for x in j.get("files", []) if x["name"] != TT]
    if os.path.exists(tt):
        j["files"].append({"name": TT, "bytes": os.path.getsize(tt), "sha256": sha(tt)})
        t = status.get("trains") or {}
        old = j.get("timetable", {})
        j["timetable"] = {"generated": t.get("generated", old.get("generated", "")), "firstDay": t.get("firstDay", old.get("firstDay", "")),
                          "days": t.get("days", old.get("days", 0)), "licence": "Contains Rail Delivery Group data, Open Government Licence v3.0"}
    for n in TRACK_FILES:
        p = os.path.join(SITE, n)
        j["files"] = [x for x in j["files"] if x["name"] != n]
        if os.path.exists(p): j["files"].append({"name": n, "bytes": os.path.getsize(p), "sha256": sha(p)})
    t = status.get("track") or {}
    if t.get("built"): j["track"] = {k: t[k] for k in ("built", "source", "counts") if k in t}
    j["generated"] = status["generated"]
    json.dump(j, open(rj, "w", encoding="utf-8"), indent=1)
    json.dump(status, open(os.path.join(SITE, "status.json"), "w", encoding="utf-8"), indent=1)


def main():
    shutil.rmtree(SITE, ignore_errors=True); os.makedirs(SITE); os.makedirs(WORK, exist_ok=True)
    for n in ("hold", "published-rail.json", "published-manifest.json"):
        if os.path.exists(os.path.join(WORK, n)): os.remove(os.path.join(WORK, n))
    for f in os.listdir(os.path.join(here, "static")):
        if not (f.endswith(BUS_SUFFIXES) or f == "manifest.json"): shutil.copy(os.path.join(here, "static", f), SITE)
    try: build_buses()
    except Exception as e:
        status["errors"].append("bus data: %s" % e); traceback.print_exc()
    try: build_track("kept" not in status.get("buses", {"kept": 1}))
    except Exception as e:
        status["errors"].append("track data: %s" % e); traceback.print_exc()
    try: build_trains()
    except Exception as e:
        status["errors"].append(str(e)); traceback.print_exc()
        prev = os.path.join(WORK, "previous.tt")
        if os.path.exists(prev) and not os.path.exists(os.path.join(SITE, TT)):
            shutil.copy(prev, os.path.join(SITE, TT)); status["notes"].append("kept the previously published timetable")
    finish()
    why = hold_reason()
    if why:
        with open(os.path.join(WORK, "hold"), "w") as f: f.write(why + "\n")
        log("NOT PUBLISHING:", why)
    need = action_needed()
    if need: log("ACTION NEEDED:", need)
    log(json.dumps({k: v for k, v in status.items() if k not in ("trains", "naptanColumns")}, indent=1))
    if "trains" in status: log("trains:", json.dumps({k: v for k, v in status["trains"].items() if k != "unmatched"}))
    return 1 if need else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        traceback.print_exc()           # an unfinished site has no status.json, so it is not published
        sys.exit(0)
