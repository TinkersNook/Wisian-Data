"""Client for the RDM Darwin snapshots API: one gzip XML snapshot per UTC date and hour.

The API allows a few requests a second with no bursts (HTTP 429 "Spike arrest violation" otherwise), so every request
is spaced out and a 429 is retried after a pause. A snapshot is not available for a few minutes after its hour.
"""
import os, json, time, urllib.request, urllib.error

API = os.environ.get("SNAP_API", "https://api1.raildata.org.uk/1010-darwin-real-time-train-information-snapshots1_0/download/snapshot")
UA = "RDG"
GAP = float(os.environ.get("SNAP_GAP", "1.5"))
PAUSE = float(os.environ.get("SNAP_PAUSE", "5"))
POLL = float(os.environ.get("SNAP_POLL", "60"))
_last = [0.0]


class NotAvailable(Exception):
    """The snapshot for that date and hour cannot be fetched (not published yet, or older than the API keeps)."""


def _pace():
    wait = _last[0] + GAP - time.time()
    if wait > 0: time.sleep(wait)
    _last[0] = time.time()


def _find_url(obj):
    if isinstance(obj, str) and obj.startswith("http"): return obj
    for v in (obj.values() if isinstance(obj, dict) else obj if isinstance(obj, list) else ()):
        u = _find_url(v)
        if u: return u
    return None


def request_link(key, date, hour, tries=6):
    """The temporary download link for the snapshot of [date] (YYYY-MM-DD, UTC) and [hour]; raises NotAvailable."""
    body = json.dumps({"date": date, "hour": "%02d" % hour}).encode()
    last = ""
    for attempt in range(tries):
        _pace()
        req = urllib.request.Request(API, data=body, method="POST", headers={"x-apikey": key, "Content-Type": "application/json", "User-Agent": UA})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                raw = r.read()
        except urllib.error.HTTPError as e:
            text = ""
            try: text = e.read().decode("utf-8", "replace")[:200].replace("\n", " ")
            except Exception: pass
            last = "HTTP %d %s" % (e.code, text)
            if e.code == 429 or e.code >= 500:
                time.sleep(PAUSE * (attempt + 1)); continue
            raise NotAvailable(last)
        except Exception as e:
            last = str(e); time.sleep(PAUSE * (attempt + 1)); continue
        try: u = _find_url(json.loads(raw))
        except Exception: u = None
        if u: return u
        last = "no download link in the reply"
        raise NotAvailable(last)
    raise NotAvailable("gave up after %d tries: %s" % (tries, last))


def download(link, path, tries=3):
    for attempt in range(tries):
        try:
            req = urllib.request.Request(link, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=300) as r, open(path + ".part", "wb") as f:
                while True:
                    b = r.read(1 << 20)
                    if not b: break
                    f.write(b)
            os.replace(path + ".part", path)
            return
        except urllib.error.HTTPError as e:
            if e.code in (403, 404): raise NotAvailable("the download link was refused (HTTP %d)" % e.code)
            if attempt == tries - 1: raise
        except Exception:
            if attempt == tries - 1: raise
        time.sleep(2 * PAUSE * (attempt + 1))


def fetch(key, date, hours, path, wait_minutes=0):
    """Downloads the snapshot of [date] at the first of [hours] that is available into [path]; returns the hour used.
    With [wait_minutes] it keeps retrying the first hour for that long, because a new snapshot takes a few minutes to appear."""
    deadline = time.time() + wait_minutes * 60
    reasons = []
    for h in hours:
        while True:
            try:
                link = request_link(key, date, h)
                download(link, path)
                return h
            except NotAvailable as e:
                if time.time() < deadline and h == hours[0]:
                    time.sleep(POLL); continue
                reasons.append("%s %02d:00: %s" % (date, h, e)); break
    raise NotAvailable("; ".join(reasons))
