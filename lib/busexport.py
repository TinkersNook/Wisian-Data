"""Builds Wisian's bus data for a map: the stops with their route numbers, and the routes' lines (current services only).

  python busexport.py Stops.csv "South East.map" [more.map ...] timetables.zip [more.zip or folders ...] [--bbox south,west,north,east] [-j N]
  python busexport.py Stops.csv --area "out/great-britain.map=south,west,north,east" [--area ...] timetables.zip [--no-cache] [-j N]

Stops.csv (or the Stops.zip holding it) is the NaPTAN national stop file. Each timetable source is a BODS TransXChange zip (the national
"download all timetable data" zip works as it is: zips inside zips are read too), a folder (searched, with its sub-folders, for .xml and .zip files), or one .xml.
Only the area of the map is kept: its bounding box is read from the .map file's header (or give --bbox when the map
file is not at hand, or --area for each map, which names the output files and their area, with no map file needed). Several maps can be given: the timetables are read once and each map gets its own files. Writes, next to each map:
  "South East.map.bus"        stops with route numbers
  "South East.map.bus.lines"  the routes' lines
  "South East.map.bus.routes" how each route runs: its stops in order, the minutes between them and the journeys it makes between 07:00 and 19:00 on weekdays, Saturdays and Sundays
With --publish DIR the files are also copied to DIR with a manifest.json (name, size, checksum, counts, date) for hosting.
Each top-level folder or zip among the timetable sources is one operator: its result is kept in a cache folder (buscache,
beside this script) and only re-read when its files change, the maps or the stop file change, or a service in it expires.
--no-cache reads everything again.
Copy both beside the map on the phone (Android/data/app.nav.wisian/files/maps/), or put them in the project's maps
folder for install.ps1. Run it again, with every timetable, to refresh them.
"""
import csv, datetime, hashlib, io, json, math, pickle, multiprocessing, os, re, struct, sys, zipfile, collections
from xml.etree import ElementTree as ET

NS = '{http://www.transxchange.org.uk/}'
KEEP = {}          # stop code -> (lat, lon) of the stops inside the area (filled in each worker)
BOXES = []         # (south, west, north, east) of each map
TODAY = ''
SIMPLIFY_M = 4.0   # route lines are thinned so that no point moves further than this


def natural(route):
    m = re.match(r'(\d+)(.*)', route)
    return (0, int(m.group(1)), m.group(2)) if m else (1, 0, route)


def map_box(path):
    """The bounding box (south, west, north, east) in the header of a Mapsforge map file."""
    with open(path, 'rb') as f:
        head = f.read(64)
    if not head.startswith(b'mapsforge binary OSM'):
        raise ValueError('not a Mapsforge map: ' + path)
    s, w, n, e = struct.unpack('>4i', head[44:60])
    return s / 1e6, w / 1e6, n / 1e6, e / 1e6


def in_box(box, la, lo):
    return box[0] <= la <= box[2] and box[1] <= lo <= box[3]


def inside(la, lo):
    return any(in_box(b, la, lo) for b in BOXES)


def simplify(pts, tol_m):
    """Douglas-Peucker thinning of a list of (lat, lon) points; the end points stay."""
    if len(pts) < 3:
        return pts
    k = math.cos(math.radians(pts[0][0]))
    xy = [(p[1] * 111320.0 * k, p[0] * 111320.0) for p in pts]
    keep = [False] * len(pts)
    keep[0] = keep[-1] = True
    stack = [(0, len(pts) - 1)]
    while stack:
        a, b = stack.pop()
        ax, ay = xy[a]; bx, by = xy[b]
        dx, dy = bx - ax, by - ay
        norm = math.hypot(dx, dy)
        far, at = -1.0, -1
        for i in range(a + 1, b):
            px, py = xy[i]
            d = math.hypot(px - ax, py - ay) if norm == 0 else abs(dy * (px - ax) - dx * (py - ay)) / norm
            if d > far:
                far, at = d, i
        if far > tol_m:
            keep[at] = True
            stack.append((a, at)); stack.append((at, b))
    return [p for p, k2 in zip(pts, keep) if k2]


def minutes(text):
    """An ISO 8601 duration such as PT2M30S, in minutes; 0 when missing."""
    m = re.fullmatch(r'PT(?:(\d+(?:\.\d+)?)H)?(?:(\d+(?:\.\d+)?)M)?(?:(\d+(?:\.\d+)?)S)?', (text or '').strip())
    if not m:
        return 0.0
    h, mi, s = (float(x) if x else 0.0 for x in m.groups())
    return h * 60 + mi + s / 60


WEEKDAY_DAYS = {'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'MondayToFriday', 'MondayToSaturday', 'MondayToSunday'}
SATURDAY_DAYS = {'Saturday', 'MondayToSaturday', 'MondayToSunday', 'Weekend'}
SUNDAY_DAYS = {'Sunday', 'MondayToSunday', 'Weekend'}


def day_classes(profile):
    """(weekdays, Saturday, Sunday) an OperatingProfile runs on; all three when it says nothing about days."""
    if profile is None:
        return True, True, True
    days = profile.find(NS + 'RegularDayType/' + NS + 'DaysOfWeek')
    if days is None or len(days) == 0:
        return True, True, True
    names = {d.tag.replace(NS, '') for d in days}
    return bool(names & WEEKDAY_DAYS), bool(names & SATURDAY_DAYS), bool(names & SUNDAY_DAYS)


def read(f):
    """One timetable file -> (stop codes by route name, route lines by route name, patterns, date it is valid until) for the area.

    Only the journeys a line really runs are used; a service whose operating period ended before today is skipped.
    A line name can list several routes (for example "3 3A"). A pattern is one way a route runs: its number, where
    it is going, the stops in the area with the minutes from the first stop, and how many weekday journeys (07:00 to 19:00) follow it.
    """
    sections, patterns, names, expired = {}, {}, {}, set()
    ends = []                                # end dates of the services still running
    pattern_route = {}                       # journey pattern id -> route id
    pattern_dest = {}                        # journey pattern id -> where it is going
    route_sections = {}                      # route id -> route section ids
    links = {}                               # route section id -> [list of (lat, lon) points]
    timing = {}                              # journey pattern section id -> [(from stop, to stop, minutes)]
    used = collections.defaultdict(set)      # line id -> journey pattern ids its journeys follow
    trips = {}                               # (line id, journey pattern id) -> [weekday, Saturday, Sunday] journeys between 07:00 and 19:00
    service_profile = {}                     # line id -> its service's OperatingProfile
    for _, el in ET.iterparse(f):
        tag = el.tag.replace(NS, '')
        if tag == 'JourneyPatternSection':
            sections[el.get('id')] = {x.text for x in el.iter(NS + 'StopPointRef')}
            seq = []
            for link in el.findall(NS + 'JourneyPatternTimingLink'):
                a = link.findtext(NS + 'From/' + NS + 'StopPointRef')
                b = link.findtext(NS + 'To/' + NS + 'StopPointRef')
                if a and b:
                    seq.append((a, b, minutes(link.findtext(NS + 'RunTime')) + minutes(link.findtext(NS + 'To/' + NS + 'WaitTime'))))
            timing[el.get('id')] = seq
            el.clear()
        elif tag == 'JourneyPattern':
            patterns[el.get('id')] = [x.text for x in el.findall(NS + 'JourneyPatternSectionRefs')]
            pattern_route[el.get('id')] = el.findtext(NS + 'RouteRef')
            pattern_dest[el.get('id')] = (el.findtext(NS + 'DestinationDisplay') or '').strip()
        elif tag == 'RouteSection':
            out = []
            for link in el.iter(NS + 'RouteLink'):
                pts = []
                for loc in link.iter(NS + 'Location'):
                    la, lo = loc.findtext(NS + 'Latitude'), loc.findtext(NS + 'Longitude')
                    if la and lo:
                        pts.append((float(la), float(lo)))
                if len(pts) >= 2 and any(inside(a, b) for a, b in pts):
                    out.append(pts)
            links[el.get('id')] = out
            el.clear()
        elif tag == 'Route':
            route_sections[el.get('id')] = [x.text for x in el.findall(NS + 'RouteSectionRef')]
            el.clear()
        elif tag == 'Service':
            end = el.findtext(NS + 'OperatingPeriod/' + NS + 'EndDate')
            if end and end >= TODAY:
                ends.append(end)
            ids = []
            profile = el.find(NS + 'OperatingProfile')
            for line in el.iter(NS + 'Line'):
                if line.findtext(NS + 'LineName'):
                    names[line.get('id')] = line.findtext(NS + 'LineName').strip()
                    ids.append(line.get('id'))
                    service_profile[line.get('id')] = profile
            if end and end < TODAY:
                expired.update(ids)
            el.clear()
        elif tag == 'VehicleJourney':
            line, pattern = el.findtext(NS + 'LineRef'), el.findtext(NS + 'JourneyPatternRef')
            if line and pattern:
                used[line].add(pattern)
                depart = (el.findtext(NS + 'DepartureTime') or '')[:5]
                own = el.find(NS + 'OperatingProfile')
                if '07:00' <= depart < '19:00':
                    t = trips.setdefault((line, pattern), [0, 0, 0])
                    for k, runs in enumerate(day_classes(own if own is not None else service_profile.get(line))):
                        if runs:
                            t[k] += 1
            el.clear()
    stop_routes = collections.defaultdict(set)
    line_routes = collections.defaultdict(set)     # a route's lines, keyed by the tuple of points
    pats = {}
    for line, jps in used.items():
        if line in expired or line not in names:
            continue
        routes = set(names[line].split())
        if not routes:
            continue
        stops, geo = set(), []
        for jp in jps:
            for ref in patterns.get(jp, []):
                stops |= sections.get(ref, set())
            for rs in route_sections.get(pattern_route.get(jp), []):
                geo.extend(links.get(rs, []))
            # The stops of this pattern in order, with the minutes from the first.
            chain, at = [], 0.0
            for ref in patterns.get(jp, []):
                for a, b, run in timing.get(ref, []):
                    if not chain:
                        chain.append((a, 0))
                    at += run
                    chain.append((b, int(round(at))))
            seq = [(s, t) for s, t in chain if s in KEEP]
            n = trips.get((line, jp), [0, 0, 0])
            if len(seq) >= 2 and sum(n) > 0:
                key = ('/'.join(names[line].split()), pattern_dest.get(jp, ''), tuple(s for s, _ in seq), tuple(t for _, t in seq))
                have = pats.get(key, (0, 0, 0))
                pats[key] = tuple(a + b for a, b in zip(have, n))
        for s in stops:
            if s in KEEP:
                stop_routes[s] |= routes
        for pts in geo:
            line_routes[tuple(pts)] |= routes
    return stop_routes, line_routes, pats, min(ends) if ends else ''


_zips = {}


def opened(source, outer):
    """The zip at [source], or the zip inside it named by [outer] (a list of member names); kept open for the next file in it."""
    key = (source,) + tuple(outer)
    z = _zips.get(key)
    if z is None:
        z = zipfile.ZipFile(io.BytesIO(opened(source, outer[:-1]).read(outer[-1]))) if outer else zipfile.ZipFile(source)
        if len(_zips) > 4:
            _zips.clear()
        _zips[key] = z
    return z


def work(item):
    """Reads one timetable file given as (unit number, path to a zip or file, member names to reach it)."""
    unit, source, members = item
    try:
        if not members:
            with open(source, 'rb') as f:
                return (unit,) + read(f)
        data = opened(source, members[:-1]).read(members[-1])
        return (unit,) + read(io.BytesIO(data))
    except Exception as e:      # one bad file must not stop the run
        sys.stderr.write('skipped %s %s: %s\n' % (source, members, e))
        return unit, {}, {}, {}, ''


def items(source):
    """The timetable files in a zip (zips inside it too), a folder, or a single .xml, as work items."""
    if os.path.isdir(source):
        for folder, _, files in sorted(os.walk(source)):
            for name in sorted(files):
                if name.lower().endswith(('.xml', '.zip')):
                    yield from items(os.path.join(folder, name))
    elif zipfile.is_zipfile(source):
        with zipfile.ZipFile(source) as z:
            for name in z.namelist():
                low = name.lower()
                if low.startswith('__macosx') or os.path.basename(low).startswith('._'):
                    continue    # resource-fork files a Mac adds to a zip
                if low.endswith('.xml'):
                    yield source, [name]
                elif low.endswith('.zip'):
                    with zipfile.ZipFile(io.BytesIO(z.read(name))) as inner:
                        for sub in inner.namelist():
                            if sub.lower().endswith('.xml'):
                                yield source, [name, sub]
    else:
        yield source, []


def start(boxes, keep, today):
    global BOXES, KEEP, TODAY
    BOXES, KEEP, TODAY = boxes, keep, today


def encode(pts):
    """Points as the first (lat, lon) in 1e-5 degrees, then each next point as a step from the one before."""
    q = [(round(a * 1e5), round(b * 1e5)) for a, b in pts]
    out = [str(q[0][0]), str(q[0][1])]
    steps = ['%d,%d' % (q[i][0] - q[i - 1][0], q[i][1] - q[i - 1][1]) for i in range(1, len(q))]
    return '\t'.join(out) + '\t' + ' '.join(steps)


def open_stops(path):
    """The NaPTAN stop file as text lines, from Stops.csv or from the Stops.zip that holds it."""
    if path.lower().endswith('.zip'):
        z = zipfile.ZipFile(path)
        name = next(n for n in z.namelist() if n.lower().endswith('.csv'))
        return io.TextIOWrapper(z.open(name), encoding='utf-8', errors='replace', newline='')
    return open(path, encoding='utf-8', errors='replace', newline='')


def units(sources):
    """The operators: each folder, zip or xml directly inside a source folder, or the source itself when it is a file."""
    for s in sources:
        if os.path.isdir(s):
            for name in sorted(os.listdir(s)):
                path = os.path.join(s, name)
                if name.lower().startswith('stops') or name == 'nap':
                    continue
                if os.path.isdir(path) or name.lower().endswith(('.xml', '.zip')):
                    yield path
        else:
            yield s


def signature(path):
    """Name, size and date of every file under [path]; changes when the operator's timetables are replaced."""
    if os.path.isdir(path):
        out = []
        for folder, _, files in sorted(os.walk(path)):
            for name in sorted(files):
                st = os.stat(os.path.join(folder, name))
                out.append((os.path.relpath(os.path.join(folder, name), path), st.st_size, int(st.st_mtime)))
        return out
    st = os.stat(path)
    return [(os.path.basename(path), st.st_size, int(st.st_mtime))]


def sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for block in iter(lambda: f.read(1 << 20), b''):
            h.update(block)
    return h.hexdigest()


def main():
    args = sys.argv[1:]
    box, jobs, publish, cache, areas = None, max(1, (os.cpu_count() or 2) - 1), None, True, {}
    while '--area' in args:
        i = args.index('--area')
        name, _, coords = args[i + 1].rpartition('=')
        areas[name] = tuple(float(x) for x in coords.split(','))
        del args[i:i + 2]
    for flag in ('--bbox', '-j', '--publish'):
        if flag in args:
            i = args.index(flag)
            if flag == '--bbox':
                box = tuple(float(x) for x in args[i + 1].split(','))
            elif flag == '-j':
                jobs = int(args[i + 1])
            else:
                publish = args[i + 1]
            del args[i:i + 2]
    if '--no-cache' in args:
        args.remove('--no-cache')
        cache = False
    if len(args) < 2 + (0 if areas else 1):
        print(__doc__)
        return 1
    stops_csv, rest = args[0], args[1:]
    maps = [a for a in rest if a.lower().endswith('.map')] + list(areas)
    sources = [a for a in rest if not a.lower().endswith('.map')]
    if not maps or not sources:
        print(__doc__)
        return 1
    boxes = {m: (areas[m] if m in areas else box if box and len(maps) == 1 else map_box(m)) for m in maps}
    for m, b in boxes.items():
        print('%s: south %.3f west %.3f north %.3f east %.3f' % ((os.path.basename(m),) + b))
    keep, meta = {}, {}
    with open_stops(stops_csv) as f:
        for row in csv.DictReader(f):
            if row.get('Status', 'active') != 'active' or not row['Latitude']:
                continue
            la, lo = float(row['Latitude']), float(row['Longitude'])
            if any(in_box(b, la, lo) for b in boxes.values()):
                keep[row['ATCOCode']] = (la, lo)
                name, place = row['CommonName'].strip(), (row.get('LocalityName') or '').strip()
                if place and place.lower() not in name.lower():
                    name += ', ' + place
                if (row.get('Indicator') or '').strip():
                    name += ' (' + row['Indicator'].strip('() ') + ')'
                meta[row['ATCOCode']] = name
    print(len(keep), 'active stops in the area')
    today = datetime.date.today().isoformat()
    st = os.stat(stops_csv)
    context = repr((sorted(boxes.values()), st.st_size, int(st.st_mtime), SIMPLIFY_M, len(keep), 'patterns-2'))
    cache_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'buscache')
    os.makedirs(cache_dir, exist_ok=True)
    unit_paths = list(units(sources))
    stop_routes = collections.defaultdict(set)
    line_routes = collections.defaultdict(set)
    parts = {}            # unit number -> [stop routes, line routes, patterns, valid until]
    cached_files = {}
    work_items, reused = [], 0
    for n, path in enumerate(unit_paths):
        key = hashlib.sha1((context + repr(signature(path)) + path).encode('utf-8', 'replace')).hexdigest()
        cached_files[n] = os.path.join(cache_dir, key + '.pkl')
        if cache and os.path.isfile(cached_files[n]):
            try:
                with open(cached_files[n], 'rb') as f:
                    sr, lr, pt, until = pickle.load(f)
                if not until or until >= today:      # a service that has since ended means reading it again
                    parts[n] = [sr, lr, pt, until]
                    reused += 1
                    continue
            except Exception:
                pass
        parts[n] = [collections.defaultdict(set), collections.defaultdict(set), {}, '']
        work_items += [(n,) + it for it in items(path)]
    print('%d operators (%d unchanged, from the cache), %d timetable files to read' % (len(unit_paths), reused, len(work_items)), flush=True)
    done_units = set(range(len(unit_paths))) - {w[0] for w in work_items}
    with multiprocessing.Pool(jobs, start, (list(boxes.values()), keep, today)) as pool:
        for k, (n, sr, lr, pt, until) in enumerate(pool.imap_unordered(work, work_items, chunksize=4), 1):
            p = parts[n]
            for s, r in sr.items():
                p[0][s] |= r
            for pts, r in lr.items():
                p[1][pts] |= r
            for key, cnt in pt.items():
                have = p[2].get(key, (0, 0, 0))
                p[2][key] = tuple(x + y for x, y in zip(have, cnt))
            if until and (not p[3] or until < p[3]):
                p[3] = until
            if k % 200 == 0:
                print('  %d / %d files' % (k, len(work_items)), flush=True)
    # Each operator is cached as soon as it is read, so a later problem does not cost the reading again.
    for n, (sr, lr, pt, until) in parts.items():
        if cache and n not in done_units:
            with open(cached_files[n], 'wb') as f:
                pickle.dump(({a: set(b) for a, b in sr.items()}, {a: set(b) for a, b in lr.items()}, dict(pt), until), f)
    all_patterns = {}
    for n, (sr, lr, pt, until) in parts.items():
        for s, r in sr.items():
            stop_routes[s] |= r
        for pts, r in lr.items():
            line_routes[pts] |= r
        for key, cnt in pt.items():
            have = all_patterns.get(key, (0, 0, 0))
            all_patterns[key] = tuple(a + b for a, b in zip(have, cnt))
    # Lines: the same stretch of road used by several lines is stored once, with all their route numbers.
    merged = {}
    for pts, r in line_routes.items():
        thin = tuple(simplify(list(pts), SIMPLIFY_M))
        merged.setdefault(thin, set()).update(r)
    manifest = []
    for m, b in boxes.items():
        out = sorted((keep[c][0], keep[c][1], ' '.join(sorted(r, key=natural)), meta[c])
                     for c, r in stop_routes.items() if in_box(b, *keep[c]))
        with open(m + '.bus', 'w', encoding='utf-8', newline='\n') as f:
            f.write('#wisian-bus 1\n')
            for la, lo, rt, nm in out:
                f.write('%.6f\t%.6f\t%s\t%s\n' % (la, lo, rt, nm.replace('\t', ' ')))
        count = 0
        with open(m + '.bus.lines', 'w', encoding='utf-8', newline='\n') as f:
            f.write('#wisian-busline 1\n')
            for pts, r in sorted(merged.items()):
                if any(in_box(b, a, c) for a, c in pts):
                    f.write(' '.join(sorted(r, key=natural)) + '\t' + encode(list(pts)) + '\n')
                    count += 1
        # Routes: one row per way a route runs. The stops are numbered by their row in the stops file (from 0).
        index = {}
        for k, row in enumerate(out):
            index[(row[0], row[1])] = k
        code_index = {c: index[(keep[c][0], keep[c][1])] for c in stop_routes if in_box(b, *keep[c]) and (keep[c][0], keep[c][1]) in index}
        written = 0
        with open(m + '.bus.routes', 'w', encoding='utf-8', newline='\n') as f:
            f.write('#wisian-busroutes 1\n')
            for (route, dest, codes, mins), n in sorted(all_patterns.items(), key=lambda kv: (natural(kv[0][0]), kv[0][1], kv[0][2])):
                pairs = [(code_index[c], t) for c, t in zip(codes, mins) if c in code_index]
                if len(pairs) < 2:
                    continue
                f.write('%s\t%s\t%d,%d,%d\t%s\n' % (route, dest.replace('\t', ' '), n[0], n[1], n[2], ' '.join('%d:%d' % p for p in pairs)))
                written += 1
        print('%s: %d stops, %d line pieces, %d routes' % (os.path.basename(m), len(out), count, written))
        manifest.append((m, len(out), count, b))
    if publish:
        os.makedirs(publish, exist_ok=True)
        entries = []
        for m, stops, pieces, b in manifest:
            for suffix in ('.bus', '.bus.lines', '.bus.routes'):
                name = os.path.basename(m) + suffix
                dest = os.path.join(publish, name)
                with open(m + suffix, 'rb') as src, open(dest, 'wb') as dst:
                    dst.write(src.read())
                entries.append({'name': name, 'map': os.path.basename(m), 'bytes': os.path.getsize(dest), 'sha256': sha256(dest),
                                'stops': stops, 'linePieces': pieces, 'area': {'south': b[0], 'west': b[1], 'north': b[2], 'east': b[3]}})
        with open(os.path.join(publish, 'manifest.json'), 'w', encoding='utf-8', newline='\n') as f:
            json.dump({'generated': datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),
                       'source': 'Bus Open Data Service (Open Government Licence v3.0) and NaPTAN',
                       'files': entries}, f, indent=2)
        print('published %d files to %s' % (len(entries), publish))
    return 0


if __name__ == '__main__':
    sys.exit(main())
