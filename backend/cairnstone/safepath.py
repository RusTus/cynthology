"""File operations inside shared folders that can't be redirected by links.

The web server runs as root, and shared folders belong to users, who can rename things and create
symlinks there at any time (SMB, SFTP, rsync...). Checking a path with realpath() and then using the
path string leaves a gap: a folder on the way can be swapped for a link to /etc in between. Here
every path below the share root is walked one component at a time with O_NOFOLLOW, and the work is
then done relative to the opened folder (dir_fd), so it stays inside the share whatever happens to
the names meanwhile.

    fd = open_dir(root, full)          # the folder at full (a realpath inside root)
    fd, name = open_parent(root, full)
    fd = open_file(root, full)         # read-only, the file itself
    proc_path(fd)                      # a path that keeps naming what fd is (for tools / FileResponse)
"""
import ctypes
import errno
import os
import secrets
import stat

from fastapi import HTTPException

DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC


def _parts(root: str, full: str) -> tuple[str, list[str]]:
    root = os.path.realpath(root)
    rel = os.path.relpath(full, root)
    if rel == ".":
        return root, []
    parts = rel.split(os.sep)
    if any(p in ("", ".", "..") for p in parts):
        raise HTTPException(403, "path leaves the shared folder")
    return root, parts


def _walk(root: str, parts: list[str]) -> int:
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        for p in parts:
            try:
                nfd = os.open(p, DIR_FLAGS, dir_fd=fd)
            except OSError as e:
                if e.errno in (errno.ELOOP, errno.ENOTDIR):
                    raise HTTPException(409, f"'{p}' was changed into a link or a file meanwhile - try again")
                if e.errno == errno.ENOENT:
                    raise HTTPException(404, f"'{p}' no longer exists")
                raise
            os.close(fd)
            fd = nfd
    except BaseException:
        os.close(fd)
        raise
    return fd


def open_dir(root: str, full: str) -> int:
    root, parts = _parts(root, full)
    return _walk(root, parts)


def open_parent(root: str, full: str) -> tuple[int, str]:
    root, parts = _parts(root, full)
    if not parts:
        raise HTTPException(400, "that's the shared folder itself")
    return _walk(root, parts[:-1]), parts[-1]


def open_file(root: str, full: str, flags: int = os.O_RDONLY) -> int:
    """The file itself (not a link), opened relative to its checked folder."""
    pfd, name = open_parent(root, full)
    try:
        return os.open(name, flags | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=pfd)
    except OSError as e:
        if e.errno == errno.ELOOP:
            raise HTTPException(409, "that item is a link")
        if e.errno == errno.ENOENT:
            raise HTTPException(404, "no longer exists")
        raise
    finally:
        os.close(pfd)


def proc_path(fd: int) -> str:
    """/proc/<pid>/fd/<fd>: opening this opens exactly what fd is, whatever its name is now
    (also from a child process, as root)."""
    return f"/proc/{os.getpid()}/fd/{fd}"


def lstat_at(dfd: int, name: str) -> os.stat_result | None:
    try:
        return os.stat(name, dir_fd=dfd, follow_symlinks=False)
    except FileNotFoundError:
        return None


def makedirs_at(dfd: int, rel: str, mode: int = 0o2775) -> int:
    """mkdir -p rel below the open folder dfd without following links; returns an fd of the last folder."""
    fd = os.dup(dfd)
    try:
        for p in [p for p in rel.split("/") if p]:
            if p in (".", ".."):
                raise HTTPException(400, "bad path")
            try:
                os.mkdir(p, mode, dir_fd=fd)
            except FileExistsError:
                pass
            try:
                nfd = os.open(p, DIR_FLAGS, dir_fd=fd)
            except OSError as e:
                if e.errno in (errno.ELOOP, errno.ENOTDIR):
                    raise HTTPException(409, f"'{p}' is a link or a file - move it out of the way first")
                raise
            os.close(fd)
            fd = nfd
    except BaseException:
        os.close(fd)
        raise
    return fd


def chown_at(dfd: int, name: str, uid: int, gid: int) -> None:
    os.chown(name, uid, gid, dir_fd=dfd, follow_symlinks=False)


def remove_at(dfd: int, name: str) -> None:
    """rm -rf of one entry of an open folder (never through links: shutil.rmtree's fd-based walk)."""
    import shutil
    st = lstat_at(dfd, name)
    if st is None:
        return
    if stat.S_ISDIR(st.st_mode):
        shutil.rmtree(name, dir_fd=dfd)
    else:
        os.unlink(name, dir_fd=dfd)


def _copy_xattrs(src: int, dst: int) -> None:
    """Extended attributes of one open file/folder onto another: POSIX ACLs (system.posix_acl_*), Windows
    permissions Samba keeps (security.NTACL), Mac metadata (user.*). Best effort - a target file system
    without xattrs still gets the data."""
    try:
        names = os.listxattr(src)
    except OSError:
        return
    for n in names:
        try:
            os.setxattr(dst, n, os.getxattr(src, n))
        except OSError:
            pass


def _copy_file(sfd: int, sname: str, dfd: int, dname: str, st: os.stat_result, progress=None, xattrs: bool = False) -> None:
    # (non-blocking open: a file swapped for a FIFO since the lstat must not hang this thread for ever)
    src = os.open(sname, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK, dir_fd=sfd)
    try:
        if not stat.S_ISREG(os.fstat(src).st_mode):
            return                                   # (no longer a file: not copied, like devices)
        os.set_blocking(src, True)
        dst = os.open(dname, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600, dir_fd=dfd)
        try:
            left = st.st_size
            while left > 0:
                try:     # (on Btrfs within one volume this shares the blocks: instant)
                    n = os.copy_file_range(src, dst, min(left, 1 << 30))
                except OSError as e:
                    if e.errno not in (errno.EXDEV, errno.EINVAL, errno.ENOSYS, errno.EOPNOTSUPP):
                        raise
                    n = os.sendfile(dst, src, None, min(left, 1 << 30))
                if n == 0:
                    break
                left -= n
                if progress:
                    progress(n)              # (may raise to stop: the caller removes the half-made copy)
            os.fchmod(dst, stat.S_IMODE(st.st_mode) & 0o777)          # (never setuid/setgid copies)
            if xattrs:
                _copy_xattrs(src, dst)
            os.utime(dst, ns=(st.st_atime_ns, st.st_mtime_ns))
        finally:
            os.close(dst)
    finally:
        os.close(src)


def listdir_now(fd: int) -> list[str]:
    """os.listdir of an open folder as it is NOW. Btrfs only lists entries that existed when a folder was
    opened (a guard against endless listings), so a folder filled after it was opened looks empty through
    that open fd - this reopens it ("." relative to the fd: still the same folder, no path involved)."""
    f = os.open(".", DIR_FLAGS, dir_fd=fd)
    try:
        return os.listdir(f)
    finally:
        os.close(f)


def copy_at(sfd: int, sname: str, dfd: int, dname: str, owner: tuple[int, int] | None = None, progress=None) -> None:
    """cp -a of one entry from one open folder into another; links are copied as links, never followed.
    The copy belongs to owner (uid, gid) when given (and gets the destination's permissions, like a copy in
    Windows), else keeps the original owner, ACLs and other extended attributes (moves, restores).
    progress(bytes) is called as file data is copied (and once with 0 per item); it may raise to stop."""
    if progress:
        progress(0)
    st = lstat_at(sfd, sname)
    if st is None:
        raise HTTPException(404, f"{sname} no longer exists")
    own = owner or (st.st_uid, st.st_gid)
    if stat.S_ISLNK(st.st_mode):
        os.symlink(os.readlink(sname, dir_fd=sfd), dname, dir_fd=dfd)
    elif stat.S_ISREG(st.st_mode):
        _copy_file(sfd, sname, dfd, dname, st, progress, xattrs=owner is None)
    elif stat.S_ISDIR(st.st_mode):
        os.mkdir(dname, 0o700, dir_fd=dfd)
        s2 = os.open(sname, DIR_FLAGS, dir_fd=sfd)
        try:
            d2 = os.open(dname, DIR_FLAGS, dir_fd=dfd)
            try:
                for n in os.listdir(s2):
                    copy_at(s2, n, d2, n, owner, progress)
                os.fchmod(d2, stat.S_IMODE(st.st_mode) & 0o2777)
                if owner is None:
                    _copy_xattrs(s2, d2)
                os.utime(d2, ns=(st.st_atime_ns, st.st_mtime_ns))
            finally:
                os.close(d2)
        finally:
            os.close(s2)
    else:
        return      # (devices, sockets, fifos: not copied)
    try:
        os.chown(dname, *own, dir_fd=dfd, follow_symlinks=False)
    except OSError:
        pass


def same_tree(sfd: int, sname: str, dfd: int, dname: str) -> str | None:
    """None when dname holds everything copy_at copies from sname (files of the same size, links, folders),
    else what is missing or different. Checked before a move deletes its source."""
    st, dt = lstat_at(sfd, sname), lstat_at(dfd, dname)
    if st is None:
        return f"{sname} disappeared"
    kind = stat.S_IFMT(st.st_mode)
    if kind not in (stat.S_IFREG, stat.S_IFDIR, stat.S_IFLNK):
        return None                                   # (devices, sockets, fifos aren't copied)
    if dt is None or stat.S_IFMT(dt.st_mode) != kind:
        return f"{dname} is missing in the copy"
    if kind == stat.S_IFREG and dt.st_size != st.st_size:
        return f"{dname} has {dt.st_size} bytes in the copy instead of {st.st_size}"
    if kind == stat.S_IFDIR:
        s2 = os.open(sname, DIR_FLAGS, dir_fd=sfd)
        try:
            d2 = os.open(dname, DIR_FLAGS, dir_fd=dfd)
            try:
                for n in listdir_now(s2):
                    bad = same_tree(s2, n, d2, n)
                    if bad:
                        return f"{dname}/{bad}"
            finally:
                os.close(d2)
        finally:
            os.close(s2)
    return None


_libc = None
RENAME_NOREPLACE = 1


def _renameat2(sfd: int, sname: str, dfd: int, dname: str, flags: int) -> None:
    global _libc
    if _libc is None:
        _libc = ctypes.CDLL(None, use_errno=True)
    if _libc.renameat2(sfd, os.fsencode(sname), dfd, os.fsencode(dname), flags) != 0:
        e = ctypes.get_errno()
        raise OSError(e, os.strerror(e), dname)


def rename_noreplace(sfd: int, sname: str, dfd: int, dname: str) -> None:
    """rename that never replaces anything: FileExistsError if dname exists - checked and done in one step
    by the kernel, so nothing created there meanwhile (by SMB, another job) can be overwritten."""
    try:
        _renameat2(sfd, sname, dfd, dname, RENAME_NOREPLACE)
    except OSError as e:
        if e.errno == errno.EEXIST:
            raise FileExistsError(errno.EEXIST, "already exists", dname) from None
        if e.errno not in (errno.ENOSYS, errno.EINVAL) or lstat_at(sfd, sname) is None:
            raise
        if lstat_at(dfd, dname) is not None:            # (a file system without the flag: the old check)
            raise FileExistsError(errno.EEXIST, "already exists", dname) from None
        os.rename(sname, dname, src_dir_fd=sfd, dst_dir_fd=dfd)


def tmp_name(kind: str) -> str:
    """A hidden name to build something under before it gets its real name (never the real name itself:
    cleaning up after a failure can then only ever remove what was being built)."""
    return f".cyn-{kind}-{secrets.token_hex(6)}.part"


def names(name: str):
    """name, then 'name (2)', 'name (3)'... (the extension stays at the end)."""
    yield name
    base, ext = (name, "") if "." not in name[1:] else (name.rsplit(".", 1)[0], "." + name.rsplit(".", 1)[1])
    if base.lower().endswith(".tar"):
        base, ext = base[:-4], ".tar" + ext
    for i in range(2, 1000):
        yield f"{base} ({i}){ext}"
    raise HTTPException(409, f"too many items called {name}")


def publish(sfd: int, sname: str, dfd: int, name: str, unique: bool = True) -> str:
    """Give a finished item its real name without replacing anything: the first free one of names(name)
    (unique) or exactly name (FileExistsError when taken). Returns the name it got."""
    for cand in names(name) if unique else [name]:
        try:
            rename_noreplace(sfd, sname, dfd, cand)
            return cand
        except FileExistsError:
            if not unique:
                raise
    raise HTTPException(409, f"too many items called {name}")


def _discard(dfd: int, name: str) -> None:
    try:
        remove_at(dfd, name)
    except OSError:
        pass


def copy_into(sfd: int, sname: str, dfd: int, name: str, owner: tuple[int, int] | None = None, progress=None,
              unique: bool = True) -> str:
    """copy_at under a hidden name, then publish(): a copy that fails or is stopped is removed, and nothing
    that exists in the destination - whatever appears there meanwhile - is ever touched. Returns the name."""
    tmp = tmp_name("copy")
    try:
        copy_at(sfd, sname, dfd, tmp, owner, progress)
        if lstat_at(dfd, tmp) is None:
            raise HTTPException(404, f"{sname} no longer exists")
        return publish(dfd, tmp, dfd, name, unique)
    except BaseException:
        _discard(dfd, tmp)
        raise


def move_at(sfd: int, sname: str, dfd: int, dname: str, progress=None) -> None:
    """mv: a rename when both are on the same file system (subvolume), else copy, check the copy, delete.
    Never replaces anything at dname. The source is only deleted once the copy holds every file with the
    same size, and the copy only takes the name once it is complete."""
    if lstat_at(sfd, sname) is None:
        raise HTTPException(404, f"{sname} no longer exists")
    try:
        rename_noreplace(sfd, sname, dfd, dname)
        return
    except FileExistsError:
        raise HTTPException(409, f"{dname} already exists")
    except OSError as e:
        if e.errno != errno.EXDEV:
            raise
    tmp = tmp_name("move")
    try:
        copy_at(sfd, sname, dfd, tmp, **({"progress": progress} if progress else {}))
        bad = same_tree(sfd, sname, dfd, tmp)
        if bad:
            raise HTTPException(500, f"the copy didn't come out complete ({bad.replace(tmp, dname, 1)}) - nothing was deleted, the original is still there")
        try:
            rename_noreplace(dfd, tmp, dfd, dname)
        except FileExistsError:
            raise HTTPException(409, f"{dname} appeared in the destination meanwhile - nothing was moved")
    except BaseException:
        _discard(dfd, tmp)                           # (only the hidden copy: never what has the real name)
        raise
    remove_at(sfd, sname)
