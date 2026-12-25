"""The days a TransXChange journey runs, as a bit mask over a span of dates (bit 0 is the first day)."""
import datetime

NS = '{http://www.transxchange.org.uk/}'
DAY = datetime.timedelta(days=1)
NAMES = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday']
GROUPS = {'MondayToFriday': range(0, 5), 'MondayToSaturday': range(0, 6), 'MondayToSunday': range(0, 7), 'Weekend': range(5, 7)}


def easter(year):
    a, b, c = year % 19, year // 100, year % 100
    d, e = b // 4, b % 4
    g = (8 * b + 13) // 25
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 19 * l) // 433
    n = (h + l - 7 * m + 90) // 25
    p = (h + l - 7 * m + 33 * n + 19) % 32
    return datetime.date(year, n, p)


def _monday(year, month, last=False):
    d = datetime.date(year, month, 1)
    if last:
        d = datetime.date(year, month + 1, 1) - DAY
        return d - DAY * d.weekday()
    return d + DAY * ((7 - d.weekday()) % 7)


def _substitutes(days):
    """The weekday given in lieu of each holiday that falls on a weekend."""
    taken, out = set(days), {}
    for name, d in days.items():
        if d.weekday() >= 5:
            s = d + DAY
            while s.weekday() >= 5 or s in taken:
                s += DAY
            taken.add(s)
            out[name] = s
    return out


def holidays(year, scotland):
    """TransXChange holiday names -> the dates of that year, and the set of names that are bank holidays."""
    e = easter(year)
    fixed = {'NewYearsDay': datetime.date(year, 1, 1), 'Jan2ndScotland': datetime.date(year, 1, 2),
             'StAndrewsDay': datetime.date(year, 11, 30), 'ChristmasDay': datetime.date(year, 12, 25),
             'BoxingDay': datetime.date(year, 12, 26)}
    out = dict(fixed)
    out.update({'GoodFriday': e - 2 * DAY, 'EasterMonday': e + DAY, 'MayDay': _monday(year, 5), 'SpringBank': _monday(year, 5, True),
                'LateSummerBankHolidayNotScotland': _monday(year, 8, True), 'AugustBankHolidayScotland': _monday(year, 8),
                'ChristmasEve': datetime.date(year, 12, 24), 'NewYearsEve': datetime.date(year, 12, 31)})
    here = ['NewYearsDay', 'ChristmasDay', 'BoxingDay'] + (['Jan2ndScotland', 'StAndrewsDay'] if scotland else [])
    for name, d in _substitutes({n: fixed[n] for n in here}).items():
        out[name + 'Holiday'] = d
    bank = {'NewYearsDay', 'GoodFriday', 'MayDay', 'SpringBank', 'ChristmasDay', 'BoxingDay'}
    bank |= {'Jan2ndScotland', 'AugustBankHolidayScotland', 'StAndrewsDay'} if scotland else {'EasterMonday', 'LateSummerBankHolidayNotScotland'}
    bank |= {n for n in out if n.endswith('Holiday') and n[:-7] in bank}
    return out, bank


class Span:
    """A run of [days] dates from [first]."""

    def __init__(self, first, days):
        self.first, self.days = first, days
        self.dates = [first + DAY * i for i in range(days)]
        self.all = (1 << days) - 1
        self.weekday = [sum(1 << i for i, d in enumerate(self.dates) if d.weekday() == w) for w in range(7)]
        self._named = {}

    def range(self, start, end):
        a = max(0, (start - self.first).days)
        b = min(self.days - 1, (end - self.first).days)
        return 0 if b < a else ((1 << (b - a + 1)) - 1) << a

    def ranges(self, element):
        """The mask of the DateRange elements inside [element]."""
        mask = 0
        for r in element.iter(NS + 'DateRange'):
            a, b = r.findtext(NS + 'StartDate'), r.findtext(NS + 'EndDate')
            if a:
                mask |= self.range(datetime.date.fromisoformat(a.strip()), datetime.date.fromisoformat((b or a).strip()))
        return mask

    def named(self, scotland):
        """Holiday name -> mask, including the group names."""
        if scotland not in self._named:
            out, bank = {}, set()
            for year in range(self.first.year - 1, self.dates[-1].year + 1):
                days, names = holidays(year, scotland)
                bank |= names
                for n, d in days.items():
                    out[n] = out.get(n, 0) | self.range(d, d)

            def union(names):
                mask = 0
                for n in names:
                    mask |= out.get(n, 0)
                return mask
            substitutes = [n for n in out if n.endswith('Holiday')]
            out['AllBankHolidays'] = union(bank)
            out['AllHolidaysExceptChristmas'] = union(n for n in bank if not n.startswith(('Christmas', 'BoxingDay')))
            out['HolidayMondays'] = union(bank) & self.weekday[0]
            out['DisplacementHolidays'] = union(substitutes)
            out['EarlyRunOffDays'] = union(['ChristmasEve', 'NewYearsEve'])
            out['Christmas'] = union(['ChristmasDay', 'BoxingDay'])
            self._named[scotland] = out
        return self._named[scotland]


def _holiday_mask(element, span, scotland):
    mask, named = 0, span.named(scotland)
    for child in element:
        tag = child.tag.replace(NS, '')
        if tag == 'OtherPublicHoliday':
            d = child.findtext(NS + 'Date')
            if d:
                day = datetime.date.fromisoformat(d.strip())
                mask |= span.range(day, day)
        else:
            mask |= named.get(tag, 0)
    return mask


def organisation(element, span):
    """A ServicedOrganisation (a school, usually) as (code, working days mask, holidays mask); None when it gives no dates."""
    code = element.findtext(NS + 'OrganisationCode')
    work, off = element.find(NS + 'WorkingDays'), element.find(NS + 'Holidays')
    w = span.ranges(work) if work is not None else None
    h = span.ranges(off) if off is not None else None
    if code is None or (w is None and h is None):
        return None
    if w is None:
        w = span.all & ~h
    if h is None:
        h = span.all & ~w
    return code.strip(), w, h


def runs(profile, span, organisations, scotland=False):
    """The mask of the days an OperatingProfile element runs on; every day when it is None."""
    if profile is None:
        return span.all
    mask = span.all
    regular = profile.find(NS + 'RegularDayType')
    if regular is not None:
        if regular.find(NS + 'HolidaysOnly') is not None:
            mask = 0
        else:
            days = regular.find(NS + 'DaysOfWeek')
            if days is not None and len(days):
                chosen = set()
                for d in days:
                    tag = d.tag.replace(NS, '')
                    if tag in NAMES:
                        chosen.add(NAMES.index(tag))
                    elif tag in GROUPS:
                        chosen.update(GROUPS[tag])
                    elif tag.startswith('Not') and tag[3:] in NAMES:
                        chosen.update(i for i in range(7) if i != NAMES.index(tag[3:]))
                mask = 0
                for i in chosen:
                    mask |= span.weekday[i]
    weeks = [w.text.strip() for w in profile.iter(NS + 'WeekNumber') if w.text]
    if weeks:
        order = {'first': 0, 'second': 1, 'third': 2, 'fourth': 3, 'fifth': 4}
        keep = 0
        for i, d in enumerate(span.dates):
            n = (d.day - 1) // 7
            last = (d + 7 * DAY).month != d.month
            if any(order.get(w.lower()) == n or (w.lower() == 'last' and last) for w in weeks):
                keep |= 1 << i
        mask &= keep
    school = profile.find(NS + 'ServicedOrganisationDayType')
    if school is not None:
        for wanted, group in ((True, school.find(NS + 'DaysOfOperation')), (False, school.find(NS + 'DaysOfNonOperation'))):
            if group is None:
                continue
            for part, column in (('WorkingDays', 1), ('Holidays', 2)):
                found = 0
                known = False
                for block in group.findall(NS + part):
                    for ref in block.iter(NS + 'ServicedOrganisationRef'):
                        org = organisations.get((ref.text or '').strip())
                        if org:
                            known = True
                            found |= org[column - 1]
                if known:
                    mask &= found if wanted else span.all & ~found
    bank = profile.find(NS + 'BankHolidayOperation')
    if bank is not None:
        off, on = bank.find(NS + 'DaysOfNonOperation'), bank.find(NS + 'DaysOfOperation')
        if off is not None:
            mask &= ~_holiday_mask(off, span, scotland)
        if on is not None:
            mask |= _holiday_mask(on, span, scotland)
    special = profile.find(NS + 'SpecialDaysOperation')
    if special is not None:
        off, on = special.find(NS + 'DaysOfNonOperation'), special.find(NS + 'DaysOfOperation')
        if off is not None:
            mask &= ~span.ranges(off)
        if on is not None:
            mask |= span.ranges(on)
    return mask & span.all
