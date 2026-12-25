"""Builds national.rail.tt, the compact train timetable the app reads, from Darwin snapshots.

A snapshot holds every schedule of its day with its calling points (TIPLOC codes). Stations are identified by TIPLOC and given a
name and position from the NaPTAN rail stops (ATCO code 9100 + TIPLOC), so no other station list is needed.
Each run adds the newest day(s) to the days already in the previous timetable and keeps the last [KEEP_DAYS] days, so the file holds
every weekday and the app can use the same weekday of the past week for days it has no real times for.

File format (UTF-8 text, tab separated):
  H  <generated>  <first service date>  <days>
  S  <station key>  <name>  <lat>  <lon>        station; its position in the file is its index
  T  <day offsets, comma separated>  <toc>  <idx,arr,dep;idx,arr,dep;...>   one train; times are minutes after midnight of the service day
  L  <idxA>  <idxB>  <minutes>  <W walk | U Underground>   interchange between two stations
"""
import os, re, gzip, csv, math, datetime, collections

KEEP_DAYS = 7
NOT_TRAIN = {"BR", "BS", "SS"}
LONDON = ["London Victoria", "London Euston", "London Kings Cross", "London St Pancras International", "London Liverpool Street",
          "City Thameslink", "London Charing Cross", "London Cannon Street", "London Waterloo", "London Bridge", "London Paddington",
          "London Marylebone", "London Blackfriars", "London Waterloo East", "Moorgate", "London Fenchurch Street", "Farringdon"]
SCHEDULE = re.compile(r'<schedule ([^>]*)>(.*?)</schedule>', re.S)
JOURNEY = re.compile(r'<Journey ([^>]*)>(.*?)</Journey>', re.S)
CALL = re.compile(r'<(?:\w+:)?(OR|IP|DT) tpl="(\w+)"([^>]*)/>')


def read_text(path):
    with (gzip.open if open(path, "rb").read(2) == b"\x1f\x8b" else open)(path, "rt", encoding="utf-8", errors="replace") as f:
        return f.read()


def mins(s):
    p = s.split(":")
    return int(p[0]) * 60 + int(p[1]) + (1 if len(p) > 2 and int(p[2]) > 0 else 0)


def _parse(path):
    """The passenger trains of one snapshot (or of a Darwin timetable file, whose trains are Journey elements) as (run id, service date,
    operator, ((tiploc, arrive, depart), ...)). Times are minutes after midnight of the service date; only stops with a public time and
    not cancelled. The stops are None for a train left with fewer than two."""
    text = read_text(path)
    n = 0
    for sm in (JOURNEY if "<Journey " in text[:200000] else SCHEDULE).finditer(text):
        attrs, body = sm.groups()
        if 'isPassengerSvc="false"' in attrs: continue
        cat = re.search(r'trainCat="(\w+)"', attrs)
        if cat and cat.group(1) in NOT_TRAIN: continue
        ssd = re.search(r'ssd="([\d-]+)"', attrs)
        if not ssd: continue
        rid = re.search(r'\brid="(\w+)"', attrs)
        n += 1
        rid = rid.group(1) if rid else "n%d" % n
        toc = (re.search(r'\btoc="(\w+)"', attrs) or [0, "??"])[1]
        stops, last, off = [], -1, 0
        for m in CALL.finditer(body):
            a = m.group(3)
            if ' can="true"' in a: continue
            pa = re.search(r' pta="([\d:]+)"', a); pd = re.search(r' ptd="([\d:]+)"', a)
            if not pa and not pd: continue
            t = []
            for g in (pa, pd):
                if g is None: t.append(None); continue
                v = mins(g.group(1)) + off
                if v < last - 1: off += 1440; v += 1440
                last = v; t.append(v)
            stops.append((m.group(2), t[0], t[1]))
        yield rid, ssd.group(1), toc, (tuple(stops) if len(stops) >= 2 else None)


def read_snapshots(paths):
    """The passenger trains of several snapshots, oldest first, as [(service date, operator, stops)]. A snapshot holds only some of a day's
    trains (those Darwin has loaded and not yet dropped), so the snapshots of one day are combined; a train in several is taken from the newest."""
    trains = {}
    for path in paths:
        for rid, ssd, toc, stops in _parse(path): trains[rid] = (ssd, toc, stops)
    return [(d, toc, stops) for d, toc, stops in trains.values() if stops]


def full_dates(trains):
    """The service dates a file really covers: those with at least half as many trains as its busiest date (a snapshot has one;
    a timetable file has two; the rest are trains spilling over from a neighbouring day)."""
    c = collections.Counter(d for d, _, _ in trains)
    return {d for d, n in c.items() if c and n * 2 >= max(c.values())}


def osgb_to_wgs84(e, n):
    """Latitude and longitude (WGS84, within a few metres) of an Ordnance Survey National Grid easting and northing."""
    a, b, f0, n0, e0, phi0, lam0 = 6377563.396, 6356256.909, 0.9996012717, -100000.0, 400000.0, math.radians(49), math.radians(-2)
    e2 = 1 - b * b / (a * a); nn = (a - b) / (a + b)
    phi, m = phi0, 0.0
    while n - n0 - m >= 0.00001:
        phi += (n - n0 - m) / (a * f0)
        d, s = phi - phi0, phi + phi0
        m = b * f0 * ((1 + nn + 1.25 * nn ** 2 + 1.25 * nn ** 3) * d - (3 * nn + 3 * nn ** 2 + 2.625 * nn ** 3) * math.sin(d) * math.cos(s)
                      + (1.875 * nn ** 2 + 1.875 * nn ** 3) * math.sin(2 * d) * math.cos(2 * s) - 35 / 24 * nn ** 3 * math.sin(3 * d) * math.cos(3 * s))
    sp, cp, tp = math.sin(phi), math.cos(phi), math.tan(phi)
    nu = a * f0 / math.sqrt(1 - e2 * sp * sp)
    rho = a * f0 * (1 - e2) / (1 - e2 * sp * sp) ** 1.5
    eta2 = nu / rho - 1
    de = e - e0
    vii = tp / (2 * rho * nu)
    viii = tp / (24 * rho * nu ** 3) * (5 + 3 * tp ** 2 + eta2 - 9 * tp ** 2 * eta2)
    ix = tp / (720 * rho * nu ** 5) * (61 + 90 * tp ** 2 + 45 * tp ** 4)
    x = 1 / (cp * nu); xi = 1 / (6 * cp * nu ** 3) * (nu / rho + 2 * tp ** 2)
    xii = 1 / (120 * cp * nu ** 5) * (5 + 28 * tp ** 2 + 24 * tp ** 4)
    xiia = 1 / (5040 * cp * nu ** 7) * (61 + 662 * tp ** 2 + 1320 * tp ** 4 + 720 * tp ** 6)
    lat = phi - vii * de ** 2 + viii * de ** 4 - ix * de ** 6
    lon = lam0 + x * de - xi * de ** 3 + xii * de ** 5 - xiia * de ** 7
    # OSGB36 to WGS84 (Helmert)
    sa, sb = math.sin(lat), math.cos(lat)
    nu2 = a / math.sqrt(1 - e2 * sa * sa)
    x1, y1, z1 = nu2 * sb * math.cos(lon), nu2 * sb * math.sin(lon), nu2 * (1 - e2) * sa
    tx, ty, tz, sc = 446.448, -125.157, 542.060, 20.4894e-6
    rx, ry, rz = (math.radians(v / 3600) for v in (0.1502, 0.2470, 0.8421))
    x2 = tx + (1 + sc) * x1 - rz * y1 + ry * z1
    y2 = ty + rz * x1 + (1 + sc) * y1 - rx * z1
    z2 = tz - ry * x1 + rx * y1 + (1 + sc) * z1
    a2, b2 = 6378137.0, 6356752.3141
    e22 = 1 - b2 * b2 / (a2 * a2)
    p = math.hypot(x2, y2)
    phi2 = math.atan2(z2, p * (1 - e22))
    for _ in range(10):
        nu3 = a2 / math.sqrt(1 - e22 * math.sin(phi2) ** 2)
        phi2 = math.atan2(z2 + e22 * nu3 * math.sin(phi2), p)
    return math.degrees(phi2), math.degrees(math.atan2(y2, x2))


def clean(name):
    return re.sub(r" (Rail Station|Railway Station)$", "", name)


class Stations:
    """NaPTAN rail stations by TIPLOC, with stops of one station that have several TIPLOCs (name and place equal) sharing one key."""

    def __init__(self, naptan_path):
        info = {}
        with open(naptan_path, encoding="utf-8", errors="replace", newline="") as f:
            for r in csv.DictReader(f):
                a = r.get("ATCOCode", "")
                if not a.startswith("9100"): continue
                try:
                    if r.get("Latitude"): la, lo = float(r["Latitude"]), float(r["Longitude"])
                    else: la, lo = osgb_to_wgs84(float(r["Easting"]), float(r["Northing"]))
                    info[a[4:]] = (clean(r["CommonName"]), la, lo)
                except ValueError: pass
        self.info = info
        byname = collections.defaultdict(list)
        for t, (n, la, lo) in info.items(): byname[re.sub(r"^London ", "", n)].append(t)
        self.key = {}
        for n, ts in byname.items():
            done = []
            for t in sorted(ts):
                near = next((k for k in done if self.key[k] == k and dist(info[k][1:], info[t][1:]) <= 500), None)
                self.key[t] = near or t
                done.append(t)
        self.name = {}
        for t, k in self.key.items():
            if len(info[t][0]) > len(self.name.get(k, "")): self.name[k] = info[t][0]
        self.london = [self.key[t] for n in LONDON for t in sorted(byname.get(re.sub(r"^London ", "", n), ()))[:1]]

    def of(self, tiploc):
        return self.key.get(tiploc)


def dist(a, b):
    return math.hypot((b[0] - a[0]) * 111320, (b[1] - a[1]) * 111320 * math.cos(math.radians(a[0])))


def read_timetable(path, stations):
    """A timetable file as {(operator, stops): set of dates}, stops using station keys; stations no longer known are dropped."""
    first, keys, groups = None, [], {}
    with open(path, encoding="utf-8") as f:
        for line in f:
            p = line.rstrip("\n").split("\t")
            if p[0] == "H": first = datetime.date.fromisoformat(p[2])
            elif p[0] == "S": keys.append(stations.of(p[1].split("+")[0]))
            elif p[0] == "T" and first:
                stops = []
                for s in p[3].split(";"):
                    i, a, d = s.split(",")
                    if keys[int(i)]: stops.append((keys[int(i)], int(a) if a else None, int(d) if d else None))
                if len(stops) < 2: continue
                dates = {(first + datetime.timedelta(days=int(x))).isoformat() for x in p[1].split(",")}
                groups.setdefault((p[2], tuple(stops)), set()).update(dates)
    return groups


def _same_weekday(held, new):
    """Whether the ISO date [held] is on the weekday of [new] and no more than three weeks from it."""
    gap = (datetime.date.fromisoformat(new) - datetime.date.fromisoformat(held)).days
    return gap % 7 == 0 and abs(gap) <= 21


def build(snapshots, naptan_path, previous, out_path, keep_days=KEEP_DAYS, fill=(), complete=(), partial=()):
    """Writes [out_path] from [snapshots] (one list of snapshot files per set of snapshots that together make up a day) and the [previous]
    timetable file (or None); returns a report dict. A set of snapshots replaces the previous trains of its own date only. Files in [fill] (Darwin timetable files, which hold whole days)
    supply every date they cover except those in [complete].

    A new day is held back, and the file keeps what it has, when a day of the same weekday is held from the last three weeks and the new
    one is listed in [partial] or has fewer than 90% of its trains. The file holds the newest full day of each weekday."""
    st = Stations(naptan_path)
    groups = read_timetable(previous, st) if previous and os.path.exists(previous) else {}
    unmatched = collections.Counter(); unmatched_toc = collections.defaultdict(collections.Counter)
    replaced, filled, held_back = [], [], []
    before = collections.Counter(d for v in groups.values() for d in v)
    def falls_short(d, n):
        ref = max((c for x, c in before.items() if _same_weekday(x, d)), default=0)
        return ref and (d in partial or n < 0.9 * ref)
    def add(paths, only_new):
        trains = read_snapshots(paths if isinstance(paths, (list, tuple)) else [paths])
        days = full_dates(trains)
        if only_new: days -= set(complete)
        if not days: return
        new = collections.defaultdict(set)
        for d, toc, stops in trains:
            if d not in days: continue
            mapped = []
            for tpl, a, dep in stops:
                k = st.of(tpl)
                if k is None: unmatched[tpl] += 1; unmatched_toc[tpl][toc] += 1; continue
                mapped.append((k, a, dep))
            if len(mapped) >= 2: new[d].add((toc, tuple(mapped)))
        for d in sorted(new):
            if falls_short(d, len(new[d])):
                held_back.append((d, len(new[d]))); continue
            for g in groups.values(): g.difference_update({d})
            for key in new[d]: groups.setdefault(key, set()).add(d)
            (filled if only_new else replaced).append((d, len(new[d])))
    for paths in snapshots: add(paths, False)
    for path in fill: add(path, True)
    groups = {k: v for k, v in groups.items() if v}
    per = collections.Counter(d for v in groups.values() for d in v)
    if not per: raise RuntimeError("no trains were found")
    top = max(per.values())
    full = sorted(d for d, n in per.items() if n * 4 >= top)
    newest = datetime.date.fromisoformat(full[-1])
    latest = {datetime.date.fromisoformat(d).weekday(): d for d in full}      # [full] is in date order
    keep = {d for d in latest.values() if (newest - datetime.date.fromisoformat(d)).days < 3 * keep_days}
    groups = {k: v & keep for k, v in groups.items() if v & keep}
    d0 = datetime.date.fromisoformat(min(keep))
    days = (newest - d0).days + 1

    order, idx = [], {}
    def sid(k):
        if k not in idx: idx[k] = len(order); order.append(k)
        return idx[k]
    lines = []
    for (toc, stops), ds in sorted(groups.items(), key=lambda kv: (kv[0][0], str(kv[0][1]))):
        enc = ";".join("%d,%s,%s" % (sid(k), "" if a is None else a, "" if d is None or d == a else d) for k, a, d in stops)
        lines.append("T\t%s\t%s\t%s\n" % (",".join(str((datetime.date.fromisoformat(x) - d0).days) for x in sorted(ds)), toc, enc))
    pos = {k: st.info[k][1:] for k in order}
    links, seen = [], set()
    def add(a, b, m, kind):
        if a != b and (a, b) not in seen:
            seen.add((a, b)); seen.add((b, a)); links.append((a, b, m, kind))
    lon = [k for k in dict.fromkeys(st.london) if k in idx]
    for i, a in enumerate(lon):
        for b in lon[i + 1:]: add(idx[a], idx[b], 40, "U")
    cell = collections.defaultdict(list)
    for k in order: cell[(int(pos[k][0] / 0.01), int(pos[k][1] / 0.015))].append(k)
    for k in order:
        kx, ky = int(pos[k][0] / 0.01), int(pos[k][1] / 0.015)
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for o in cell.get((kx + dx, ky + dy), ()):
                    if o > k:
                        d = dist(pos[k], pos[o])
                        if d <= 600: add(idx[k], idx[o], int(d / 70) + 3, "W")
    links.sort()
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    gen = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d%H%M%S")
    with open(out_path, "w", encoding="utf-8", newline="\n") as f:
        f.write("H\t%s\t%s\t%d\n" % (gen, d0.isoformat(), days))
        for k in order: f.write("S\t%s\t%s\t%.5f\t%.5f\n" % (k, st.name[k], pos[k][0], pos[k][1]))
        f.writelines(lines)
        for a, b, m, kind in links: f.write("L\t%d\t%d\t%d\t%s\n" % (a, b, m, kind))
    return {"generated": gen, "firstDay": d0.isoformat(), "days": days, "newest": newest.isoformat(), "stations": len(order), "trains": len(groups),
            "trainsPerDay": {d: per[d] for d in sorted(keep)}, "added": replaced, "filled": filled, "heldBack": held_back,
            "unmatched": [{"tiploc": t, "stops": n, "operators": dict(unmatched_toc[t])} for t, n in unmatched.most_common(40)],
            "unmatchedTotal": sum(unmatched.values())}


def dates_held(path, stations):
    """The service dates a timetable file holds trains for."""
    first, dates = None, set()
    with open(path, encoding="utf-8") as f:
        for line in f:
            if line.startswith("H\t"): first = datetime.date.fromisoformat(line.split("\t")[2])
            elif line.startswith("T\t") and first:
                dates.update((first + datetime.timedelta(days=int(x))).isoformat() for x in line.split("\t")[1].split(","))
    return dates
