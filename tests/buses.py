"""Checks the departure times calendar and the Scotland and Wales download against a stand-in FTP server. usage: python3 tests/buses.py (needs pyftpdlib and openssl)"""
import datetime, os, shutil, subprocess, sys, tempfile, time, zipfile
from xml.etree import ElementTree as ET

here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(here, "lib"), here]
import busdays

D = datetime.date
span = busdays.Span(D(2026, 12, 20), 120)


def days(xml, scotland=False, organisations={}):
    mask = busdays.runs(ET.fromstring('<OperatingProfile xmlns="http://www.transxchange.org.uk/">%s</OperatingProfile>' % xml), span, organisations, scotland)
    return {d for i, d in enumerate(span.dates) if mask >> i & 1}


weekdays = "<RegularDayType><DaysOfWeek><MondayToFriday/></DaysOfWeek></RegularDayType>"
off = "<BankHolidayOperation><DaysOfNonOperation><AllBankHolidays/></DaysOfNonOperation></BankHolidayOperation>"
got = days(weekdays + off)
assert D(2026, 12, 25) not in got and D(2026, 12, 28) not in got and D(2027, 1, 1) not in got and D(2027, 1, 4) in got and D(2027, 3, 26) not in got
assert D(2027, 3, 29) not in got and D(2027, 3, 29) in days(weekdays + off, scotland=True)
assert D(2027, 1, 4) not in days(weekdays + off.replace("AllBankHolidays/", "Jan2ndScotlandHoliday/"), scotland=True)
only = days("<RegularDayType><HolidaysOnly/></RegularDayType><BankHolidayOperation><DaysOfOperation><ChristmasDay/><BoxingDayHoliday/></DaysOfOperation></BankHolidayOperation>")
assert only == {D(2026, 12, 25), D(2026, 12, 28), D(2027, 12, 25)} & set(span.dates), sorted(only)
school = {"S": (span.range(D(2027, 1, 4), D(2027, 2, 12)), span.all & ~span.range(D(2027, 1, 4), D(2027, 2, 12)))}
term = "<ServicedOrganisationDayType><DaysOfOperation><WorkingDays><ServicedOrganisationRef>S</ServicedOrganisationRef></WorkingDays></DaysOfOperation></ServicedOrganisationDayType>"
got = days(weekdays + term, organisations=school)
assert D(2027, 1, 5) in got and D(2027, 2, 16) not in got and D(2026, 12, 22) not in got
special = "<SpecialDaysOperation><DaysOfNonOperation><DateRange><StartDate>2026-12-24</StartDate><EndDate>2026-12-31</EndDate></DateRange></DaysOfNonOperation></SpecialDaysOperation>"
got = days(weekdays + special)
assert D(2026, 12, 23) in got and D(2026, 12, 29) not in got
print("ok: bank holidays, Scotland, school terms and special dates")

tmp = tempfile.mkdtemp(dir=os.path.join(here, "tests"))
server = None
try:
    os.makedirs(os.path.join(tmp, "root", "TNDSV2.5"))
    for region in "SW":
        with zipfile.ZipFile(os.path.join(tmp, "root", "TNDSV2.5", region + ".zip"), "w") as z:
            z.writestr("a.xml", "<a/>" + region * 50000)
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-subj", "/CN=localhost", "-keyout", "c.pem", "-out", "c.pem", "-days", "2"],
                   cwd=tmp, check=True, capture_output=True)
    code = ("from pyftpdlib.authorizers import DummyAuthorizer as A\nfrom pyftpdlib.handlers import TLS_FTPHandler as H\nfrom pyftpdlib.servers import FTPServer as S\n"
            "a=A(); a.add_user('u','pw','root'); H.authorizer=a; H.certfile='c.pem'; H.tls_control_required=True; S(('127.0.0.1',8769),H).serve_forever()")
    server = subprocess.Popen([sys.executable, "-c", code], cwd=tmp, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(2)
    os.environ.update(TNDS_HOST="127.0.0.1", TNDS_PORT="8769", TNDS_PAUSE="0")
    import tnds
    for region in "SW":
        tnds.fetch("u", "pw", region, os.path.join(tmp, region + ".zip"))
        assert zipfile.ZipFile(os.path.join(tmp, region + ".zip")).testzip() is None
    print("ok: both regions downloaded over encrypted FTP")

    import update
    update.WORK = tmp
    now = datetime.datetime.now(datetime.timezone.utc)
    recent = {"generated": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "source": "Traveline National Dataset"}
    update.TNDS_USER, update.TNDS_PASSWORD = "u", "pw"
    assert len(update.tnds_zips(recent)) == 2
    update.TNDS_PASSWORD = "wrong"
    try:
        update.tnds_zips(recent); raise SystemExit("a recent published build was not preferred")
    except RuntimeError:
        pass
    old = dict(recent, generated=(now - datetime.timedelta(days=60)).strftime("%Y-%m-%dT%H:%M:%SZ"))
    assert update.tnds_zips(old) == [] and update.tnds_zips({"generated": recent["generated"], "source": "BODS"}) == []
    print("ok: a failed download keeps recent published data, else builds without")
finally:
    if server: server.kill()
    shutil.rmtree(tmp, ignore_errors=True)
