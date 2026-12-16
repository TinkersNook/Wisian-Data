"""One-off check of what the Bus Open Data Service lets a program fetch with an API key. Prints only status codes and headers, never the key."""
import os, sys, json, urllib.request, urllib.error, urllib.parse

KEY = os.environ.get("BODS_KEY", "").strip()
BASE = "https://data.bus-data.dft.gov.uk"
if not KEY:
    print("BODS_KEY is not set"); sys.exit(1)


def look(label, path, query=None, body=1024):
    q = dict(query or {}); q["api_key"] = KEY
    url = BASE + path + "?" + urllib.parse.urlencode(q)
    req = urllib.request.Request(url, headers={"User-Agent": "wisian-data-job"})
    print("---", label, path)
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            head = r.read(body)
            print("status", r.status, "| type", r.headers.get("Content-Type"), "| length", r.headers.get("Content-Length"),
                  "| ends at", urllib.parse.urlsplit(r.geturl()).netloc + urllib.parse.urlsplit(r.geturl()).path)
            return r.status, head
    except urllib.error.HTTPError as e:
        print("status", e.code, e.reason, "| body:", e.read(200).decode("utf-8", "replace").replace("\n", " "))
    except Exception as e:
        print("failed:", e)
    return None, b""


st, head = look("dataset list", "/api/v1/dataset/", {"limit": 1})
if st == 200:
    try:
        j = json.loads(head.decode("utf-8", "replace") if head.endswith(b"}") else "{}")
        print("fields:", sorted(j.keys()))
    except Exception:
        print("first bytes:", head[:200])
for label, path in (("all timetables (TransXChange)", "/timetable/download/bulk_archive"),
                    ("all timetables (GTFS)", "/timetable/download/gtfs-file/all/")):
    st, head = look(label, path)
    if st == 200: print("is a ZIP file:", head[:2] == b"PK")
