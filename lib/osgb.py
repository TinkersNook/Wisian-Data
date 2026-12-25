"""British National Grid eastings and northings to WGS84 latitude and longitude, to within a few metres."""
import math


def to_wgs84(e, n):
    a, b, f0 = 6377563.396, 6356256.909, 0.9996012717                  # Airy 1830
    lat0, lon0, e0, n0 = math.radians(49), math.radians(-2), 400000.0, -100000.0
    e2 = 1 - (b * b) / (a * a)
    k = (a - b) / (a + b)
    lat, m = lat0 + (n - n0) / (a * f0), 0.0
    while abs(n - n0 - m) >= 0.0001:
        lat += (n - n0 - m) / (a * f0)
        d, s = lat - lat0, lat + lat0
        m = b * f0 * ((1 + k + 1.25 * k ** 2 + 1.25 * k ** 3) * d - (3 * k + 3 * k ** 2 + 2.625 * k ** 3) * math.sin(d) * math.cos(s)
                      + (1.875 * k ** 2 + 1.875 * k ** 3) * math.sin(2 * d) * math.cos(2 * s) - (35 / 24) * k ** 3 * math.sin(3 * d) * math.cos(3 * s))
    sin, cos, tan = math.sin(lat), math.cos(lat), math.tan(lat)
    nu = a * f0 / math.sqrt(1 - e2 * sin * sin)
    rho = a * f0 * (1 - e2) / (1 - e2 * sin * sin) ** 1.5
    eta2 = nu / rho - 1
    x = e - e0
    phi = (lat - tan / (2 * rho * nu) * x ** 2 + tan / (24 * rho * nu ** 3) * (5 + 3 * tan ** 2 + eta2 - 9 * tan ** 2 * eta2) * x ** 4
           - tan / (720 * rho * nu ** 5) * (61 + 90 * tan ** 2 + 45 * tan ** 4) * x ** 6)
    lam = (lon0 + x / (cos * nu) - x ** 3 / (6 * cos * nu ** 3) * (nu / rho + 2 * tan ** 2)
           + x ** 5 / (120 * cos * nu ** 5) * (5 + 28 * tan ** 2 + 24 * tan ** 4)
           - x ** 7 / (5040 * cos * nu ** 7) * (61 + 662 * tan ** 2 + 1320 * tan ** 4 + 720 * tan ** 6))
    return _shift(phi, lam, a, b)


def _shift(lat, lon, a, b):
    """Helmert transformation from the OSGB36 datum to WGS84."""
    e2 = 1 - (b * b) / (a * a)
    nu = a / math.sqrt(1 - e2 * math.sin(lat) ** 2)
    x, y, z = nu * math.cos(lat) * math.cos(lon), nu * math.cos(lat) * math.sin(lon), (1 - e2) * nu * math.sin(lat)
    tx, ty, tz, s = 446.448, -125.157, 542.060, -20.4894e-6
    rx, ry, rz = (math.radians(v / 3600) for v in (0.1502, 0.2470, 0.8421))
    x, y, z = (tx + (1 + s) * x - rz * y + ry * z, ty + rz * x + (1 + s) * y - rx * z, tz - ry * x + rx * y + (1 + s) * z)
    a2, b2 = 6378137.0, 6356752.314245                                  # WGS84
    e2 = 1 - (b2 * b2) / (a2 * a2)
    p = math.hypot(x, y)
    phi = math.atan2(z, p * (1 - e2))
    for _ in range(6):
        nu = a2 / math.sqrt(1 - e2 * math.sin(phi) ** 2)
        phi = math.atan2(z + e2 * nu * math.sin(phi), p)
    return math.degrees(phi), math.degrees(math.atan2(y, x))


def position(row):
    """(latitude, longitude) of a NaPTAN row, from its grid reference when it gives no latitude and longitude; None when it has neither."""
    if row.get('Latitude') and row.get('Longitude'):
        return float(row['Latitude']), float(row['Longitude'])
    if row.get('GridType', '').strip().upper().startswith('I'):        # the Irish grid is not handled
        return None
    try:
        e, n = float(row['Easting']), float(row['Northing'])
    except (KeyError, ValueError):
        return None
    return to_wgs84(e, n) if e > 0 and n > 0 else None
