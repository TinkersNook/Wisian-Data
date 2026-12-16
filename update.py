"""Daily data job: builds the folder that is published as the data address of the app.

Train times come from the Darwin snapshot of each day (RDM_KEY secret); the bus and track files are copied from static/.
The site is always completed from what is already published, so a failed step never removes data from the address;
the job then exits with an error so that GitHub sends a failure email.
"""
import os, sys, json, time, glob, shutil, hashlib, datetime, urllib.request, urllib.error, traceback

here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(here, "lib"))
import rdm, trains

SITE = os.path.join(here, "site")
WORK = os.path.join(here, "work")
CACHE = os.path.join(here, "cache")
NAPTAN_URLS = ["https://naptan.api.dft.gov.uk/v1/access-nodes?dataFormat=csv"]
TT = "national.rail.tt"
SNAP_DAYS = int(os.environ.get("SNAP_DAYS", "3"))
MIN_HOURS = int(os.environ.get("SNAP_MIN_HOURS", "20"))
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
    # A snapshot holds only part of a day's trains, so a day is built from all 24 hourly snapshots of that day. Only finished days (yesterday
    # and the days before it, as far back as the API keeps) are used; a day counts as complete when at least MIN_HOURS hours were fetched.
    groups, fetched, tried, newly, fatal = [], [], [], set(), None
    for back in range(1, SNAP_DAYS + 1):
        day = (today - datetime.timedelta(days=back)).isoformat()
        if day in complete: continue
        paths, missing = rdm.fetch_day(KEY, day, range(24), WORK)
        tried.append({"date": day, "hours": len(paths), "missing": missing[:6]})
        log("snapshots of", day, ":", len(paths), "of 24 hours")
        fetched.extend(paths)
        if paths and (len(paths) >= MIN_HOURS or day not in held): groups.append(paths)
        if len(paths) >= MIN_HOURS: newly.add(day)
        elif back == 1: fatal = "only %d of 24 hourly snapshots of %s could be fetched" % (len(paths), day)
    status["snapshots"] = tried
    out = os.path.join(WORK, TT)
    seeds = sorted(glob.glob(os.path.join(here, "seed", "*_v8.xml.gz")))
    rep = trains.build(groups, nap, prev if have_prev else None, out, fill=seeds, complete=complete | newly)
    status["completeDays"] = sorted(((complete - {d for d, _ in rep["added"]}) | newly | {d for d, _ in rep["filled"]}) & set(rep["trainsPerDay"]))
    rep["seedFiles"] = len(seeds)
    if rep["stations"] < 1500 or max(rep["trainsPerDay"].values()) < 8000:
        raise RuntimeError("the new timetable looks incomplete (%d stations, %s trains per day)" % (rep["stations"], rep["trainsPerDay"]))
    status["trains"] = rep
    shutil.copy(out, os.path.join(SITE, TT))
    for f in fetched: os.remove(f)
    if fatal: raise RuntimeError(fatal)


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
    j["generated"] = status["generated"]
    json.dump(j, open(rj, "w", encoding="utf-8"), indent=1)
    json.dump(status, open(os.path.join(SITE, "status.json"), "w", encoding="utf-8"), indent=1)


def main():
    shutil.rmtree(SITE, ignore_errors=True); os.makedirs(SITE); os.makedirs(WORK, exist_ok=True)
    for f in os.listdir(os.path.join(here, "static")):
        shutil.copy(os.path.join(here, "static", f), SITE)
    failed = False
    try: build_trains()
    except Exception as e:
        failed = True
        status["errors"].append(str(e)); traceback.print_exc()
        prev = os.path.join(WORK, "previous.tt")
        if os.path.exists(prev) and not os.path.exists(os.path.join(SITE, TT)):
            shutil.copy(prev, os.path.join(SITE, TT)); status["notes"].append("kept the previously published timetable")
    finish()
    log(json.dumps({k: v for k, v in status.items() if k != "trains"}, indent=1))
    if "trains" in status: log("trains:", json.dumps({k: v for k, v in status["trains"].items() if k != "unmatched"}))
    return 1 if failed or status["errors"] else 0


if __name__ == "__main__":
    sys.exit(main())
