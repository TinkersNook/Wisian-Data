"""Makes a small national-style bus archive (a flat zip with xml files and one nested zip, one of its services already ended) from a few real
NaPTAN stops, for the job's tests. usage: mkbus.py <out.zip>"""
import zipfile, io, sys
NS = 'xmlns="http://www.transxchange.org.uk/"'
def txc(tag, line, stops, pts, end="2099-12-31"):
    links = "".join('<JourneyPatternTimingLink id="tl%d"><From><StopPointRef>%s</StopPointRef></From><To><StopPointRef>%s</StopPointRef></To><RunTime>PT4M</RunTime></JourneyPatternTimingLink>' % (i, a, b) for i, (a, b) in enumerate(zip(stops, stops[1:])))
    loc = "".join('<Location><Latitude>%f</Latitude><Longitude>%f</Longitude></Location>' % p for p in pts)
    trips = "".join('<VehicleJourney><LineRef>L%s</LineRef><JourneyPatternRef>JP%s</JourneyPatternRef><DepartureTime>%02d:15:00</DepartureTime></VehicleJourney>' % (tag, tag, h) for h in range(8, 18))
    return ('<?xml version="1.0" encoding="UTF-8"?><TransXChange %s><Services><Service><OperatingPeriod><StartDate>2026-01-01</StartDate><EndDate>%s</EndDate></OperatingPeriod>'
            '<Lines><Line id="L%s"><LineName>%s</LineName></Line></Lines><OperatingProfile><RegularDayType><DaysOfWeek><MondayToFriday/></DaysOfWeek></RegularDayType></OperatingProfile></Service></Services>'
            '<RouteSections><RouteSection id="RS%s"><RouteLink><Track><Mapping>%s</Mapping></Track></RouteLink></RouteSection></RouteSections>'
            '<Routes><Route id="R%s"><RouteSectionRef>RS%s</RouteSectionRef></Route></Routes>'
            '<JourneyPatternSections><JourneyPatternSection id="S%s">%s</JourneyPatternSection></JourneyPatternSections>'
            '<Services/>'
            '<JourneyPatterns/></TransXChange>') % (NS, end, tag, line, tag, loc, tag, tag, tag, links)
def doc(tag, line, stops, pts, end="2099-12-31"):
    # JourneyPattern sits inside the service in real files; the exporter looks at tags anywhere, so put it after the sections
    x = txc(tag, line, stops, pts, end).replace('<JourneyPatterns/>', '<StandardService><JourneyPattern id="JP%s"><DestinationDisplay>Town %s</DestinationDisplay><RouteRef>R%s</RouteRef><JourneyPatternSectionRefs>S%s</JourneyPatternSectionRefs></JourneyPattern></StandardService>' % (tag, tag, tag, tag))
    x = x.replace('<Services/>', '')
    return x.replace('</TransXChange>', '<VehicleJourneys>%s</VehicleJourneys></TransXChange>' % "".join(
        '<VehicleJourney><LineRef>L%s</LineRef><JourneyPatternRef>JP%s</JourneyPatternRef><DepartureTime>%02d:15:00</DepartureTime></VehicleJourney>' % (tag, tag, h) for h in range(8, 18)))
se = [('1400HA80592', 50.9806556, 0.2875568), ('1400HA80600', 50.966541, 0.2771496), ('1400LE10030', 50.958656, 0.106256)]
sc = [('630040692', 57.110786, -2.16936), ('630061091', 57.101922, -2.192741), ('630061092', 57.101832, -2.192675)]
out = zipfile.ZipFile(sys.argv[1], "w", zipfile.ZIP_DEFLATED)
out.writestr("southeast_a.xml", doc("1", "28 28A", [s[0] for s in se], [(s[1], s[2]) for s in se]))
out.writestr("scotland_b.xml", doc("2", "X7", [s[0] for s in sc], [(s[1], s[2]) for s in sc]))
inner = io.BytesIO()
with zipfile.ZipFile(inner, "w") as z:
    z.writestr("old.xml", doc("3", "99", [s[0] for s in se[:2]], [(s[1], s[2]) for s in se[:2]], end="2020-01-01"))
    z.writestr("south_c.xml", doc("4", "77", [s[0] for s in se[1:]], [(s[1], s[2]) for s in se[1:]]))
out.writestr("operator.zip", inner.getvalue())
out.close()
