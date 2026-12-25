"""Signs in to Network Rail's data feeds, downloads the full timetable and summarises it; nothing is published."""
import base64, collections, gzip, os, sys, urllib.error, urllib.request

URL = os.environ.get("NROD_URL", "https://publicdatafeeds.networkrail.co.uk/ntrod/CifFileAuthenticate?type=CIF_ALL_FULL_DAILY&day=toc-full.CIF.gz")


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a):
        return None


def download(user, password, path):
    """The sign-in goes only to Network Rail; the temporary file address it answers with is fetched without it."""
    auth = base64.b64encode(("%s:%s" % (user, password)).encode()).decode()
    req = urllib.request.Request(URL, headers={"Authorization": "Basic " + auth, "User-Agent": "wisian-data-job"})
    try:
        reply = urllib.request.build_opener(NoRedirect).open(req, timeout=120)
    except urllib.error.HTTPError as e:
        if e.code not in (301, 302, 303, 307):
            raise
        reply = urllib.request.urlopen(e.headers["Location"], timeout=600)
    with reply as r, open(path, "wb") as f:
        while True:
            b = r.read(1 << 20)
            if not b:
                break
            f.write(b)


def date(s):
    return "20%s-%s-%s" % (s[0:2], s[2:4], s[4:6])


def summarise(path):
    records, stp, ends, header = collections.Counter(), collections.Counter(), collections.Counter(), ""
    with gzip.open(path, "rt", encoding="latin-1") as f:
        for line in f:
            kind = line[:2]
            records[kind] += 1
            if kind == "HD":
                header = line
            elif kind == "BS":
                stp[line[79:80]] += 1
                ends[date(line[15:21])[:7]] += 1
    if header:
        d = header[22:28]                      # ddmmyy
        print("Extracted 20%s-%s-%s; covers %s to %s" % (d[4:], d[2:4], d[:2], "-".join((header[52:54].join(("20", "")), header[50:52], header[48:50])),
                                                         "-".join((header[58:60].join(("20", "")), header[56:58], header[54:56]))))
    print("Schedules:", records["BS"], "by type", dict(stp))
    print("Schedules ending in each month:", ", ".join("%s: %d" % x for x in sorted(ends.items())[:14]))
    print("Locations listed:", records["TI"])
    return records["BS"]


def main():
    user, password = os.environ.get("NROD_USER", "").strip(), os.environ.get("NROD_PASSWORD", "")
    if not user or not password:
        print("The NROD_USER and NROD_PASSWORD secrets are not both set")
        return 1
    try:
        download(user, password, "full.cif.gz")
        print("Signed in and downloaded", os.path.getsize("full.cif.gz"), "bytes")
        return 0 if summarise("full.cif.gz") else 1
    except urllib.error.HTTPError as e:
        print("Failed: HTTP", e.code, e.reason)
    except Exception as e:
        print("Failed: %s: %s" % (type(e).__name__, str(e).replace(user, "<user>")[:200]))
    return 1


if __name__ == "__main__":
    sys.exit(main())
