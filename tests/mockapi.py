"""A stand-in for the Darwin snapshots API and its download links, for testing the job without the real service.
usage: mockapi.py <port> <snapshot.xml.gz> <oldest available date>   (serves that snapshot, for any hour, with its dates moved to the requested day;
every 4th request is answered 429; days before the oldest, or not yet reached, are answered 404).
With a fourth argument (a zip) it also serves that as the bus timetables archive: /timetable/download/bulk_archive?api_key=testkey redirects to it."""
import sys, json, gzip, datetime, http.server
port, src, oldest = int(sys.argv[1]), sys.argv[2], sys.argv[3]
bus = sys.argv[4] if len(sys.argv) > 4 else None
text = gzip.open(src, "rt", encoding="utf-8").read()
n = [0]; cache = {}
def shifted(day):
    if day not in cache: cache[day] = gzip.compress(shifted_text(day).encode(), 1)
    return cache[day]
def shifted_text(day):
    d = datetime.date.fromisoformat(day); one = datetime.timedelta(days=1)
    return (text.replace("2026-12-14", "@@0").replace("2026-12-13", "@@-").replace("2026-12-15", "@@+")
            .replace("@@0", day).replace("@@-", (d - one).isoformat()).replace("@@+", (d + one).isoformat()))
class H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_POST(self):
        n[0] += 1
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        assert self.headers["x-apikey"] == "testkey"
        if n[0] % 4 == 0: return self.out(429, {"fault": {"faultstring": "Spike arrest violation"}})
        if body["date"] < oldest or body["date"] > "2026-12-16": return self.out(404, {"error": "NoSuchKey"})
        self.out(200, {"url": "http://127.0.0.1:%d/f/%s" % (port, body["date"])})
    def do_GET(self):
        if self.path.startswith("/timetable/download/bulk_archive"):
            if "api_key=testkey" not in self.path: return self.out(403, {"detail": "bad key"})
            self.send_response(302); self.send_header("Location", "http://127.0.0.1:%d/archive.zip" % port); self.send_header("Content-Length", "0"); self.end_headers(); return
        if self.path == "/archive.zip":
            data = open(bus, "rb").read()
            self.send_response(200); self.send_header("Content-Type", "application/zip"); self.send_header("Content-Length", str(len(data))); self.end_headers(); self.wfile.write(data); return
        data = shifted(self.path.rsplit("/", 1)[1])
        self.send_response(200); self.send_header("Content-Length", str(len(data))); self.end_headers(); self.wfile.write(data)
    def out(self, code, js):
        b = json.dumps(js).encode(); self.send_response(code); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
http.server.ThreadingHTTPServer(("127.0.0.1", port), H).serve_forever()
