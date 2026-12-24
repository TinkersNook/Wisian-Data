"""Reads some Traveline timetable regions with the bus reader and reports what it understood; nothing is published."""
import csv, datetime, multiprocessing, os, sys, urllib.request, collections

import busexport, tndscheck

REGIONS = ["W", "S", "SE"]
NAPTAN = "https://naptan.api.dft.gov.uk/v1/access-nodes?dataFormat=csv"


def stops(path):
    with busexport.open_stops(path) as f:
        rows = csv.DictReader(f)
        out = {}
        for r in rows:
            try:
                out[r["ATCOCode"]] = (float(r["Latitude"]), float(r["Longitude"]))
            except (KeyError, ValueError):
                pass
    return out


def one(item):
    """(error or "", stops served, patterns, weekday journeys 07-19) of one timetable file."""
    _, source, members = item
    try:
        import io
        data = busexport.opened(source, members[:-1]).read(members[-1])
        served, _, pats, _ = busexport.read(io.BytesIO(data))
        return "", set(served), len(pats), sum(v[0] for v in pats.values())
    except Exception as e:
        return "%s: %s" % (type(e).__name__, str(e)[:100]), set(), 0, 0


def main():
    local = sys.argv[1:]                       # zips on disk, for testing
    if not os.path.isfile("Stops.csv"):
        urllib.request.urlretrieve(NAPTAN, "Stops.csv")
    keep = stops("Stops.csv")
    print(len(keep), "stops in NaPTAN")
    today = datetime.date.today().isoformat()
    failed = False
    for region in (local or REGIONS):
        path = region
        if not local:
            path = region + ".zip"
            ftp = tndscheck.connect(os.environ["TNDS_USER"].strip(), os.environ["TNDS_PASSWORD"], True)
            with open(path, "wb") as f:
                ftp.retrbinary("RETR TNDSV2.5/" + path, f.write)
                ftp.voidcmd("NOOP")
            size = ftp.size("TNDSV2.5/" + path)
            if size is not None and size != os.path.getsize(path):
                print(path, "download incomplete:", os.path.getsize(path), "of", size)
                failed = True
                continue
        work = [(0, path, m) for _, m in busexport.items(path)]
        errors, served, patterns, journeys, empty = collections.Counter(), set(), 0, 0, 0
        with multiprocessing.Pool(os.cpu_count() or 2, initializer=busexport.start, initargs=([], keep, today)) as pool:
            for err, s, p, j in pool.imap_unordered(one, work, 4):
                if err:
                    errors[err] += 1
                elif not p:
                    empty += 1
                served |= s
                patterns += p
                journeys += j
        print("%s: %d files, %d unreadable, %d with no current journeys, %d stops served, %d patterns, %d weekday journeys (07-19)"
              % (region, len(work), sum(errors.values()), empty, len(served), patterns, journeys))
        for err, n in errors.most_common(3):
            print("    %d x %s" % (n, err))
        if not patterns:
            failed = True
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
