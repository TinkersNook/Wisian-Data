"""A partial or much reduced day never replaces a full day of the same weekday. usage: python3 tests/holdback.py"""
import datetime, os, sys, tempfile
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "lib"))
import trains


class Stations:
    london, name = [], {"A": "A", "B": "B"}
    info = {"A": ("A", 51.0, 0.0), "B": ("B", 52.0, 0.0)}
    def __init__(self, path): pass
    def of(self, k): return k


def day(n): return (datetime.date(2026, 12, 16) + datetime.timedelta(days=n)).isoformat()


trains.Stations = Stations
trains.read_snapshots = lambda p: [(p[0][0], "XX", [("A", None, m), ("B", m + 30, None)]) for m in range(p[0][1])]
trains.full_dates = lambda t: {d for d, _, _ in t}
trains.read_timetable = lambda path, st: saved
saved = {}
out = os.path.join(tempfile.mkdtemp(), "t.tt")


def run(new, partial=()):
    global saved
    rep = trains.build([[x] for x in new], None, out if saved else None, out, partial=partial)
    saved = {}
    first = datetime.date.fromisoformat(rep["firstDay"])
    for line in open(out):
        if line.startswith("T\t"):
            _, days, toc, enc = line.rstrip("\n").split("\t")
            stops = tuple((k, int(a) if a else None, int(d) if d else None) for k, a, d in
                          (("AB"[int(p.split(",")[0])], p.split(",")[1], p.split(",")[2]) for p in enc.split(";")))
            saved.setdefault((toc, stops), set()).update((first + datetime.timedelta(days=int(x))).isoformat() for x in days.split(","))
    return rep


run([(day(n), 100) for n in range(7)])                       # Wed 16 to Tue 22
r = run([(day(7), 95)], partial={day(7)})                    # Wed 23, partial but over 90%
assert r["heldBack"] == [(day(7), 95)] and day(0) in r["trainsPerDay"], r
r = run([(day(9), 3), (day(10), 7)])                         # Christmas Day and Boxing Day
assert [d for d, _ in r["heldBack"]] == [day(9), day(10)] and r["trainsPerDay"][day(2)] == 100, r
r = run([(day(15), 82)])                                     # Christmas Eve, 82% of a Thursday
assert [d for d, _ in r["heldBack"]] == [day(15)] and r["trainsPerDay"][day(1)] == 100, r
r = run([(day(14), 98)])                                     # Wed 30, a whole day
assert not r["heldBack"] and r["trainsPerDay"][day(14)] == 98 and day(0) not in r["trainsPerDay"], r
assert len(r["trainsPerDay"]) == 7, r
r = run([(day(9 + 28), 40)])                                 # a month on, the old Friday no longer counts
assert not r["heldBack"], r
print("ok: partial and reduced days held back; whole days accepted")
