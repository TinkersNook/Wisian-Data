# Usage: python railnational.py <map file> <output prefix> [jobs] [publish folder]
# Reads a large map (e.g. great-britain.map) and writes <prefix>.rail.ways and <prefix>.rail.st:
# main railway lines (simplified) and passenger stations, in the same format as railexport.py, and <prefix>.rail.tube:
# the Underground and other subway tunnels (railway=subway), used to draw Underground rides in train directions.
import sys, math, re, time, os, json, hashlib, shutil, datetime
from multiprocessing import Pool
from mf import Map, tx, ty

TOL_M = 4.0   # how far the drawn track may be from the mapped track, in metres (was 15: route lines then drifted from the map's railway lines)
def clean(t): return re.sub(r'[\x00-\x1f\t]', ' ', t) if t else ''

def simplify(pts, tol=TOL_M):
    # Douglas-Peucker on a local metric projection
    if len(pts) < 3: return pts
    k = math.cos(math.radians(pts[0][0]))
    xy = [(p[1] * 111320 * k, p[0] * 111320) for p in pts]
    keep = [False] * len(pts); keep[0] = keep[-1] = True
    stack = [(0, len(pts) - 1)]
    while stack:
        a, b = stack.pop()
        ax, ay = xy[a]; bx, by = xy[b]; dx, dy = bx - ax, by - ay; L = dx * dx + dy * dy
        best, bi = -1.0, -1
        for i in range(a + 1, b):
            px, py = xy[i]
            if L == 0: d = math.hypot(px - ax, py - ay)
            else:
                t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / L))
                d = math.hypot(px - ax - t * dx, py - ay - t * dy)
            if d > best: best, bi = d, i
        if best > tol:
            keep[bi] = True; stack += [(a, bi), (bi, b)]
    return [p for p, f in zip(pts, keep) if f]

_m = None; _z = 14
def init(path, z):
    global _m, _z
    _m = Map(path); _z = z

def near_track(ways, st, reach=150.0):
    # Keeps the stations with railway track within [reach] m (drops miniature and other railways whose track is not kept).
    cell = 0.003
    grid = {}
    for l in ways:
        for (a, b), (c, d) in zip(l, l[1:]):
            n = max(1, int(math.hypot((c - a) * 111320, (d - b) * 111320 * math.cos(math.radians(a))) // 60))
            for i in range(n + 1):
                la = a + (c - a) * i / n; lo = b + (d - b) * i / n
                grid.setdefault((int(la / cell), int(lo / cell)), []).append((la, lo))
    keep = {}
    for k, (nm, la, lo) in st.items():
        ci, cj = int(la / cell), int(lo / cell)
        k2 = math.cos(math.radians(la)) * 111320
        ok = any(math.hypot((pa - la) * 111320, (po - lo) * k2) <= reach
                 for di in (-1, 0, 1) for dj in (-1, 0, 1) for pa, po in grid.get((ci + di, cj + dj), ()))
        if ok: keep[k] = (nm, la, lo)
    return keep

def row(args):
    y, x0, x1 = args
    ways = []; sts = []; tube = []
    for x in range(x0, x1 + 1):
        try: pois, ws = _m.tile(x, y, _z)
        except Exception: continue
        if not pois and not ws: continue
        tp = []
        for la, lo, t, nm in pois:
            nm = clean(nm)
            if nm and any(k in ('railway=station', 'railway=halt') for k in t) \
               and not any(k in t for k in ('miniature=yes', 'station=miniature', 'station=subway', 'station=light_rail', 'station=tram')):
                tp.append((nm, la, lo))
        th = []
        for t, nm, l in ws:
            if 'building=train_station' in t and nm and l and l[0]:
                pts = l[0]; th.append((nm, sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts)))
            if 'railway=subway' in t:
                for line in l:
                    if len(line) < 2: continue
                    mid = line[len(line) // 2]
                    tube.append(((len(line), line[0], mid), clean(nm), simplify(line, 8.0)))
            if 'railway=rail' in t and not any(k.startswith('service=') for k in t):
                for line in l:
                    if len(line) < 2: continue
                    mid = line[len(line) // 2]
                    ways.append(((len(line), line[0], mid), clean(nm), simplify(line)))
        for nm, la, lo in tp:
            c = [(math.hypot((h[1] - la) * 111320, (h[2] - lo) * 111320 * math.cos(math.radians(la))), h)
                 for h in th if nm.lower() in h[0].lower()]
            c = [q for q in c if q[0] <= 300]
            if c: _, h = min(c, key=lambda q: q[0]); la, lo = h[1], h[2]
            sts.append((nm, la, lo))
    return y, ways, sts, tube

if __name__ == '__main__':
    mp, outp = sys.argv[1], sys.argv[2]
    jobs = int(sys.argv[3]) if len(sys.argv) > 3 and int(sys.argv[3]) > 0 else max(1, (os.cpu_count() or 2) - 1)
    publish = sys.argv[4] if len(sys.argv) > 4 else None
    m = Map(mp)
    z = max(i[0] for i in m.iv)
    s, w, n, e = m.bb
    x0, x1, y0, y1 = tx(w, z), tx(e, z), ty(n, z), ty(s, z)
    print(f'Map covers lat {s:.2f}..{n:.2f}, lon {w:.2f}..{e:.2f}; reading zoom {z} tiles, {y1 - y0 + 1} rows, {jobs} workers.', flush=True)
    del m
    seen = set(); ways = []; st = {}; tseen = set(); tube = []
    t0 = time.time(); done = 0; total = y1 - y0 + 1
    with Pool(jobs, init, (mp, z)) as pool:
        for y, ws, ss, tb in pool.imap_unordered(row, [(y, x0, x1) for y in range(y0, y1 + 1)], chunksize=1):
            for key, wnm, line in ws:
                if key in seen: continue
                seen.add(key); ways.append((wnm, line))
            for key, wnm, line in tb:
                if key in tseen: continue
                tseen.add(key); tube.append((wnm, line))
            for nm, la, lo in ss: st[(nm.lower(), round(la, 3), round(lo, 3))] = (nm, la, lo)
            done += 1
            if done % 25 == 0 or done == total:
                el = time.time() - t0
                print(f'{done}/{total} rows ({100 * done // total}%), {len(ways)} lines, {len(tube)} Underground lines, {len(st)} stations, {int(el // 60)} min elapsed, about {int(el / done * (total - done) // 60)} min left', flush=True)
    before = len(st)
    st = near_track([l for _, l in ways], st)
    print('Stations with railway track beside them: %d of %d.' % (len(st), before), flush=True)
    with open(outp + '.rail.ways', 'w', encoding='utf-8') as f:
        for wnm, l in ways: f.write('R\t' + wnm + '\t' + ';'.join(f'{a:.5f},{b:.5f}' for a, b in l) + '\n')
    with open(outp + '.rail.tube', 'w', encoding='utf-8') as f:
        for wnm, l in tube: f.write('R\t' + wnm + '\t' + ';'.join(f'{a:.5f},{b:.5f}' for a, b in l) + '\n')
    with open(outp + '.rail.st', 'w', encoding='utf-8') as f:
        for nm, la, lo in st.values(): f.write(f'S\t{nm}\t{la:.5f}\t{lo:.5f}\n')
    print('Done:', len(ways), 'lines,', len(tube), 'Underground lines,', len(st), 'stations.')
    if publish:
        # rail.json lists the files for the app to download (the app fetches it from the same address as manifest.json).
        os.makedirs(publish, exist_ok=True)
        entries = []
        for ext in ('ways', 'st', 'tube'):
            src = outp + '.rail.' + ext
            name = 'national.rail.' + ext
            dest = os.path.join(publish, name)
            shutil.copyfile(src, dest)
            h = hashlib.sha256()
            with open(dest, 'rb') as f:
                for chunk in iter(lambda: f.read(1 << 20), b''): h.update(chunk)
            entries.append({'name': name, 'bytes': os.path.getsize(dest), 'sha256': h.hexdigest()})
            print('%s: %.1f MB' % (name, os.path.getsize(dest) / 1048576))
        with open(os.path.join(publish, 'rail.json'), 'w', encoding='utf-8', newline='\n') as f:
            json.dump({'generated': datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),
                       'source': 'OpenStreetMap contributors (ODbL)', 'files': entries}, f, indent=2)
        print('published rail.json to', publish)
