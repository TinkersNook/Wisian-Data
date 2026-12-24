"""Signs in to the Traveline National Dataset FTP server and lists its files; nothing is downloaded or changed."""
import ftplib, os, sys

HOST = os.environ.get("TNDS_HOST", "ftp.tnds.basemap.co.uk")
PORT = int(os.environ.get("TNDS_PORT", "21"))


def connect(user, password):
    """An open session and whether it is encrypted: TLS when the server offers it, else plain FTP."""
    try:
        ftp = ftplib.FTP_TLS(timeout=60)
        ftp.connect(HOST, PORT)
        ftp.login(user, password)
        ftp.prot_p()
        return ftp, True
    except Exception as e:
        print("Encrypted sign-in not available (%s); trying plain FTP" % type(e).__name__)
    ftp = ftplib.FTP(timeout=60)
    ftp.connect(HOST, PORT)
    ftp.login(user, password)
    return ftp, False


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
    try:
        ftp, secure = connect(user, password)
        print("Signed in,", "encrypted" if secure else "NOT encrypted")
        show(ftp)
        ftp.quit()
    except Exception as e:
        print("Failed: %s: %s" % (type(e).__name__, str(e).replace(user, "<user>")[:200]))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
