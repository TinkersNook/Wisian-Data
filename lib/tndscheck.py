"""Signs in to the Traveline National Dataset FTP server and lists its files; nothing is downloaded or changed."""
import ftplib, os, ssl, sys

HOST = os.environ.get("TNDS_HOST", "ftp.tnds.basemap.co.uk")
PORT = int(os.environ.get("TNDS_PORT", "21"))


class DataSocket(ssl.SSLSocket):
    """A data connection that tolerates a server closing it without the TLS goodbye."""
    def unwrap(self):
        try:
            return super().unwrap()
        except OSError:
            return self


class Session(ftplib.FTP_TLS):
    """FTP over TLS whose data connections resume the sign-in's TLS session, as many servers require."""
    def ntransfercmd(self, cmd, rest=None):
        conn, size = ftplib.FTP.ntransfercmd(self, cmd, rest)
        if self._prot_p:
            conn = self.context.wrap_socket(conn, server_hostname=self.host, session=self.sock.session)
        return conn, size


def connect(user, password, protect):
    """A signed-in session. The sign-in is always encrypted; [protect] encrypts the file transfers too."""
    ftp = Session(timeout=60)
    ftp.context.sslsocket_class = DataSocket
    ftp.connect(HOST, PORT)
    ftp.login(user, password)
    if protect:
        ftp.prot_p()
    else:
        ftp.voidcmd("PBSZ 0")
        ftp.prot_c()
    return ftp


def listing(ftp, folder):
    """(name, is a folder, size, modified) for each entry of [folder]."""
    try:
        return [(n, f.get("type") == "dir", int(f.get("size", 0)), f.get("modify", "")[:8])
                for n, f in ftp.mlsd(folder) if f.get("type") not in ("cdir", "pdir")]
    except ftplib.error_perm:
        lines = []
        ftp.dir(folder, lines.append)
        return [(l, False, 0, "") for l in lines]


def show(ftp, folder="", depth=0):
    for name, is_dir, size, modified in sorted(listing(ftp, folder)):
        path = (folder + "/" + name) if folder else name
        print("%-45s %s" % (path + ("/" if is_dir else ""), "" if is_dir else "%12d  %s" % (size, modified)))
        if is_dir and depth < 1:
            show(ftp, path, depth + 1)


def main():
    user, password = os.environ.get("TNDS_USER", "").strip(), os.environ.get("TNDS_PASSWORD", "")
    if not user or not password:
        print("The TNDS_USER and TNDS_PASSWORD secrets are not both set")
        return 1
    for protect in (True, False):      # the timetables are public, so plain file transfer is an acceptable second choice
        try:
            ftp = connect(user, password, protect)
            print("Signed in, encrypted; file transfers", "encrypted" if protect else "not encrypted")
            show(ftp)
            ftp.quit()
            return 0
        except Exception as e:
            print("Failed: %s: %s" % (type(e).__name__, str(e).replace(user, "<user>")[:200]))
    return 1


if __name__ == "__main__":
    sys.exit(main())
