"""Fetches regional timetable zips from the Traveline National Dataset (FTP over TLS)."""
import ftplib, os, ssl

HOST = os.environ.get("TNDS_HOST", "ftp.tnds.basemap.co.uk")
PORT = int(os.environ.get("TNDS_PORT", "21"))
FOLDER = "TNDSV2.5"


class DataSocket(ssl.SSLSocket):
    """A data connection that tolerates a server closing it without the TLS goodbye."""
    def unwrap(self):
        try:
            return super().unwrap()
        except OSError:
            return self


class Session(ftplib.FTP_TLS):
    """FTP over TLS whose data connections resume the sign-in's TLS session, as the server requires."""
    def ntransfercmd(self, cmd, rest=None):
        conn, size = ftplib.FTP.ntransfercmd(self, cmd, rest)
        if self._prot_p:
            conn = self.context.wrap_socket(conn, server_hostname=self.host, session=self.sock.session)
        return conn, size


def fetch(user, password, region, path):
    """Saves a region's zip to [path]; raises when it cannot be had complete."""
    name = "%s/%s.zip" % (FOLDER, region)
    ftp = Session(timeout=120)
    ftp.context.sslsocket_class = DataSocket
    ftp.connect(HOST, PORT)
    ftp.login(user, password)          # always encrypted
    ftp.prot_p()
    with open(path, "wb") as f:
        ftp.retrbinary("RETR " + name, f.write)
    ftp.voidcmd("TYPE I")
    size = ftp.size(name)
    if size is not None and size != os.path.getsize(path):
        raise RuntimeError("%s arrived incomplete: %d of %d bytes" % (name, os.path.getsize(path), size))
    try:
        ftp.quit()
    except Exception:
        ftp.close()
