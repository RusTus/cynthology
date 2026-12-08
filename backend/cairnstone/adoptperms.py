"""Permissions for folders taken over from a Synology (Storage > a Synology volume > Take over).

DSM keeps its permissions in its own ACLs (extended attributes Linux doesn't use) and often leaves the plain
Linux bits empty (---------), so the files would be unreadable here over SMB, SFTP and File Station. This sets
what a shared folder made here has - group "users", folders 2770, files 660 (programs keep their x) - and then
the shared folder's own permission lists, like when they're saved. Never follows a link; DSM's own folders
(@eaDir, #snapshot, #recycle ...) inside are left as they are. Runs in its own unit (python3 -m cairnstone.adoptperms
<share>...), progress in <state>/adoptperms.json.
"""
import grp
import json
import os
import stat
import sys
import time

from .util import STATE_DIR

STATUS = os.path.join(STATE_DIR, "adoptperms.json")


def _status(**kw) -> None:
    try:
        st = json.load(open(STATUS))
    except (OSError, ValueError):
        st = {}
    st.update(kw)
    tmp = STATUS + ".tmp"
    with open(tmp, "w") as f:
        json.dump(st, f)
    os.replace(tmp, STATUS)


def reset_tree(path: str, progress=lambda n: None) -> int:
    gid = grp.getgrnam("users").gr_gid
    n = 0
    root = os.path.realpath(path)
    for dirpath, dirnames, filenames, dfd in os.fwalk(root, follow_symlinks=False):
        dirnames[:] = [d for d in dirnames if not d.startswith(("@", "#")) and not (dirpath == root and d == ".snapshots")]
        try:
            os.fchown(dfd, -1, gid)
            os.fchmod(dfd, 0o2770)
        except OSError:
            pass                                        # (read-only snapshots and the like)
        for name in filenames:
            try:
                st = os.stat(name, dir_fd=dfd, follow_symlinks=False)
                if not stat.S_ISREG(st.st_mode):
                    continue                            # (links, devices, sockets: never)
                fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=dfd)
                try:
                    os.fchown(fd, -1, gid)
                    os.fchmod(fd, 0o660 | (st.st_mode & 0o111 and 0o110))
                finally:
                    os.close(fd)
            except OSError:
                pass
            n += 1
            if n % 2000 == 0:
                progress(n)
    return n


def run(names: list[str]) -> None:
    from . import shares
    _status(state="running", started=int(time.time()), shares=names, done=[], files=0, error="")
    total = 0
    try:
        for name in names:
            s = next((x for x in shares.load() if x["name"] == name), None)
            if not s:
                continue
            _status(current=name)
            total += reset_tree(s["path"], lambda n, t=total: _status(files=t + n))
            shares.apply_acls(s["path"], {}, s)
            st = json.load(open(STATUS))
            _status(done=st.get("done", []) + [name], files=total)
        _status(state="ok", finished=int(time.time()), current="")
    except Exception as e:  # noqa: BLE001
        _status(state="failed", error=str(e)[:500], finished=int(time.time()))
        raise


def start(names: list[str]) -> None:
    from .util import DEV, run as sh
    if DEV or not names:
        return
    sh(["systemctl", "reset-failed", "cyn-adoptperms"], check=False)
    sh(["systemd-run", "--unit=cyn-adoptperms", "--collect", "--property=Nice=10", "--property=IOSchedulingClass=idle",
        f"--setenv=CYN_STATE={STATE_DIR}", "--working-directory=/opt/cairnstone/backend",
        "/usr/bin/python3", "-m", "cairnstone.adoptperms", *names])


if __name__ == "__main__":
    run(sys.argv[1:])
