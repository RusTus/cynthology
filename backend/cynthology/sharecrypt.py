"""Encrypt an existing shared folder, or remove the encryption again (Control Panel > Shared Folders > Edit).

The folder is offline while its data is copied (Samba/NFS/File Station: "being encrypted"); the copy runs in
its own systemd unit (cyn-convert-<id>), so it keeps going when the web interface restarts, and reports
progress, speed and time left. Nothing of the original is removed until the copy is complete and has been
compared with the original; up to then Cancel simply throws the copy away.

Encrypting:  <volume>/<name>  --copy-->  new encrypted store <volume>/@enc/<name> (mounted on a temporary
             folder); then the original is set aside (<volume>/.<name>.old), the share becomes encrypted and is
             unlocked on <volume>/<name>, and the original - with its snapshots, which hold the unencrypted
             data - is deleted.
Decrypting:  the unlocked view <volume>/<name>  --copy-->  new plain folder <volume>/.<name>.plain; then the
             folder is locked, the plain copy takes its place and the encrypted store is deleted.
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import time

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from . import shares as sh
from .auth import require_admin
from .util import DEV, STATE_DIR, write_json

router = APIRouter(prefix="/api/sharecrypt", tags=["sharecrypt"])
STATE = os.path.join(STATE_DIR, "share-convert.json")
PROGRESS_RE = re.compile(r"^\s*([\d,]+)\s+(\d+)%\s+(\S+/s)\s+(\d+:\d+:\d+)")


# ---------- state ----------

def _load() -> dict:
    try:
        with open(STATE) as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _set(name: str, **kw) -> dict:
    d = _load()
    d[name] = {**d.get(name, {}), **kw}
    write_json(STATE, d)
    return d[name]


def _drop(name: str) -> None:
    d = _load()
    d.pop(name, None)
    write_json(STATE, d)


def _unit(name: str) -> str:
    return "cyn-convert-" + hashlib.sha256(name.encode()).hexdigest()[:12]


def _running(name: str) -> bool:
    if DEV:
        return False
    return subprocess.run(["systemctl", "is-active", "--quiet", _unit(name)]).returncode == 0


def _share(name: str) -> dict:
    s = next((x for x in sh.load() if x["name"] == name), None)
    if not s:
        raise HTTPException(404, "no such shared folder")
    return s


def _update_share(name: str, **kw) -> None:
    """Change one share's record (fields set to None are removed) and rewrite the Samba/NFS configs."""
    shares = sh.load()
    for s in shares:
        if s["name"] == name:
            for k, v in kw.items():
                if v is None:
                    s.pop(k, None)
                else:
                    s[k] = v
    sh.write_configs(shares)


def _close_smb(name: str) -> None:
    subprocess.run(["smbcontrol", "smbd", "close-share", name], capture_output=True)


def _size(path: str) -> int:
    """Bytes in the folder itself (-x: not its snapshots, which are separate subvolumes)."""
    r = subprocess.run(["du", "-sxB1", "--exclude=./.snapshots", path], capture_output=True, text=True)
    try:
        return int(r.stdout.split()[0])
    except (IndexError, ValueError):
        return 0


def _free(path: str) -> int:
    st = os.statvfs(path)
    return st.f_bavail * st.f_frsize


def _pool_mount(s: dict) -> str:
    return os.path.dirname(s["path"].rstrip("/"))


def _is_subvolume(path: str) -> bool:
    try:
        return os.stat(path).st_ino == 256 and \
            subprocess.run(["stat", "-f", "-c", "%T", path], capture_output=True, text=True).stdout.strip() == "btrfs"
    except OSError:
        return False


def _delete_tree(path: str) -> None:
    """A folder - a Btrfs subvolume with snapshot subvolumes in it, or a plain directory."""
    if not os.path.lexists(path):
        return
    subprocess.run(["chattr", "-R", "-i", path], capture_output=True)
    if _is_subvolume(path):
        from . import snapshots
        try:       # (only a real .snapshots folder of the system: a link there could point at another share's)
            with snapshots._snapdir(path) as snaps:
                for e in (os.scandir(snaps) if snaps else []):
                    if e.is_dir(follow_symlinks=False) and _is_subvolume(e.path):
                        subprocess.run(["btrfs", "property", "set", "-ts", e.path, "ro", "false"], capture_output=True)
                        subprocess.run(["btrfs", "subvolume", "delete", e.path], capture_output=True)
        except HTTPException:
            pass
        r = subprocess.run(["btrfs", "subvolume", "delete", path], capture_output=True, text=True)
        if r.returncode == 0:
            return
    shutil.rmtree(path, ignore_errors=True)


# ---------- the copy (runs in its own unit) ----------

def _rsync(src: str, dst: str, name: str, total: int) -> int:
    cmd = ["rsync", "-aHAX", "--numeric-ids", "--info=progress2", "--no-inc-recursive",
           "--exclude=/.snapshots", "--exclude=/@eaDir", src.rstrip("/") + "/", dst.rstrip("/") + "/"]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, bufsize=1)
    last = 0.0
    buf = ""
    while True:
        ch = p.stdout.read(1)
        if not ch:
            break
        if ch not in "\r\n":
            buf += ch
            continue
        m = PROGRESS_RE.match(buf)
        buf = ""
        if m and time.time() - last > 2:
            last = time.time()
            done = int(m.group(1).replace(",", ""))
            _set(name, done=done, total=max(total, done), rate=m.group(3), eta=m.group(4))
    p.wait()
    if p.returncode not in (0, 24):              # (24: files vanished meanwhile - nothing writes there now)
        err = (p.stderr.read() or "").strip().splitlines()
        raise RuntimeError(f"copying failed (rsync {p.returncode}): {err[-1] if err else ''}")
    return p.returncode


def _differences(src: str, dst: str) -> list[str]:
    """What still differs (name, size, time, links, permissions) after the copy - must be nothing."""
    r = subprocess.run(["rsync", "-aHAXn", "--numeric-ids", "--itemize-changes", "--exclude=/.snapshots", "--exclude=/@eaDir",
                        src.rstrip("/") + "/", dst.rstrip("/") + "/"], capture_output=True, text=True)
    if r.returncode not in (0, 24):
        return [f"comparison failed: {r.stderr.strip()[-200:]}"]
    return [ln for ln in r.stdout.splitlines() if ln.strip() and not ln.endswith(" ./")]


def _frozen_source(path: str, snap: str) -> str:
    """A read-only Btrfs snapshot of path at snap (a folder only root can reach), or path itself where there are
    no snapshots (not Btrfs)."""
    if not _is_subvolume(path):
        return path
    _delete_tree(snap)
    r = subprocess.run(["btrfs", "subvolume", "snapshot", "-r", path, snap], capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"could not take a snapshot to copy from: {r.stderr.strip()[-200:]}")
    return snap


def _check_encrypted_mount(path: str, cipher: str) -> None:
    """The copy must go through gocryptfs into the encrypted store - never into a plain folder."""
    if not os.path.ismount(path):
        raise RuntimeError(f"{path} is not mounted - stopped before writing anything unencrypted")
    src = ""
    with open("/proc/self/mountinfo") as f:
        for line in f:
            parts = line.split()
            target = parts[4].encode().decode("unicode_escape")
            if target == path:
                fstype = parts[parts.index("-") + 1]
                src = parts[parts.index("-") + 2]
                if fstype != "fuse.gocryptfs":
                    raise RuntimeError(f"{path} is a {fstype} mount, not gocryptfs - stopped")
    if os.path.realpath(src.encode().decode("unicode_escape")) != os.path.realpath(cipher) or \
            not os.path.exists(os.path.join(cipher, "gocryptfs.conf")):
        raise RuntimeError(f"{path} isn't the encrypted store {cipher} - stopped")


def _forget_unencrypted_traces(name: str, root: str) -> None:
    """What the NAS learned about the folder while it was unencrypted: thumbnails in the cache (keyed by path and
    file version), search-index and Photos entries. Removed before the original goes."""
    from . import preview
    removed = 0
    for dirpath, dirnames, filenames in os.walk(root):
        if dirpath == root and ".snapshots" in dirnames:
            dirnames.remove(".snapshots")
        for fn in filenames:
            full = os.path.join(dirpath, fn)
            try:
                st = os.lstat(full)
            except OSError:
                continue
            for size in (256, 1600):
                try:
                    os.remove(preview.cache_path(full, st, size))
                    removed += 1
                except OSError:
                    pass
    for mod in ("search", "photos"):
        try:
            __import__(f"cynthology.{mod}", fromlist=["forget_share"]).forget_share(name)
        except Exception as e:                 # (never stop the conversion over this - but say so)
            print(f"{mod}: could not remove {name}'s entries: {e}", flush=True)
    print(f"removed {removed} cached thumbnails of {name}", flush=True)


def _trim(mount: str) -> None:
    """Tell SSDs the old (unencrypted) blocks are free, so they are erased; on hard disks they stay until overwritten."""
    subprocess.run(["fstrim", mount], capture_output=True)


def run_encrypt(name: str, passfile: str) -> None:
    s = _share(name)
    mount = _pool_mount(s)
    cipher = f"{mount}/@enc/{name}"
    tmp = {"name": f"{name} (copy)", "path": f"{mount}/@enc/.{name}.mnt", "cipher": cipher, "encrypted": True}
    old = f"{mount}/.{name}.old"
    password = open(passfile).read()
    try:
        _set(name, phase="copying", started=time.time())
        os.makedirs(tmp["path"], exist_ok=True)
        if os.listdir(tmp["path"]):
            raise RuntimeError(f"{tmp['path']} isn't empty - remove it first")
        sh.unlock(tmp, password)
        _check_encrypted_mount(tmp["path"], cipher)
        # copied from a read-only snapshot in the root-only @enc folder: nobody can change (or swap for links)
        # what is being read while it runs - the folder is offline for the network, but not for every way in
        src = _frozen_source(s["path"], f"{mount}/@enc/.{name}.src")
        _rsync(src, tmp["path"], name, _load().get(name, {}).get("total", 0))
        _set(name, phase="verifying")
        _check_encrypted_mount(tmp["path"], cipher)
        diff = _differences(src, tmp["path"])
        if diff:
            raise RuntimeError(f"the copy differs from the original ({len(diff)}: {diff[0][:120]}) - the original was kept")
        if src != s["path"]:
            # the network shares were off, but SFTP, Cloud Sync, downloads or containers may have written to the
            # folder since the snapshot the copy was made from: switching now would lose that
            since = _differences(s["path"], src)
            if since:
                raise RuntimeError(f"files changed in the folder while it was being copied ({len(since)}: "
                                   f"{since[0][:120]}) - the original was kept. Stop what writes to it (SFTP, "
                                   "Cloud Sync, Download Station, containers) and start again")
        _set(name, phase="switching")             # (from here on there is no cancelling)
        _forget_unencrypted_traces(name, s["path"])
        sh.lock(tmp)
        subprocess.run(["chattr", "-i", tmp["path"]], capture_output=True)
        os.rmdir(tmp["path"])
        os.rename(s["path"], old)                 # the original, set aside (deleted at the end)
        _set(name, old=old)
        os.makedirs(s["path"])
        os.chown(s["path"], 0, 100)
        os.chmod(s["path"], 0o2775)
        _update_share(name, encrypted=True, cipher=cipher, converting=None)
        rec = _share(name)
        sh.unlock(rec, password, remember=bool(rec.get("auto_unlock")))
        if rec.get("quota_gb"):
            sh.set_quota(cipher, rec["quota_gb"])
        sh.write_configs(sh.load())
        _set(name, phase="cleaning up")
        _delete_tree(f"{mount}/@enc/.{name}.src")
        _delete_tree(old)
        _trim(mount)
        _set(name, phase="done", finished=time.time(), old=None)
    except Exception as e:
        _fail(name, str(e))
        raise
    finally:
        try:
            os.remove(passfile)
        except OSError:
            pass


def run_decrypt(name: str, passfile: str) -> None:
    s = _share(name)
    mount = _pool_mount(s)
    plain = f"{mount}/.{name}.plain"
    priv = {"name": f"{name} (copy)", "path": f"{mount}/@enc/.{name}.mnt", "cipher": s["cipher"], "encrypted": True}
    try:
        _set(name, phase="copying", started=time.time())
        # read from a second mount of the store in the root-only @enc folder - not from the folder users can
        # reach - so nothing can be changed or swapped for links while it is copied
        password = open(passfile).read()
        os.makedirs(priv["path"], exist_ok=True)
        if os.listdir(priv["path"]):
            raise RuntimeError(f"{priv['path']} isn't empty - remove it first")
        sh.lock(s)
        try:
            sh.unlock(priv, password)
            _check_encrypted_mount(priv["path"], s["cipher"])
        except BaseException:
            _put_back(s, priv, password)
            raise
        sh._make_dir(plain)
        _rsync(priv["path"], plain, name, _load().get(name, {}).get("total", 0))
        _set(name, phase="verifying")
        diff = _differences(priv["path"], plain)
        if diff:
            _put_back(s, priv, password)
            raise RuntimeError(f"the copy differs from the original ({len(diff)}: {diff[0][:120]}) - the encrypted folder was kept")
        _set(name, phase="switching")
        sh.lock(priv)
        subprocess.run(["chattr", "-i", priv["path"]], capture_output=True)
        os.rmdir(priv["path"])
        subprocess.run(["chattr", "-i", s["path"]], capture_output=True)
        os.rmdir(s["path"])
        os.rename(plain, s["path"])
        sh._forget_key(s)
        _update_share(name, encrypted=False, cipher=None, auto_unlock=None, converting=None)
        rec = _share(name)
        if rec.get("quota_gb"):
            sh.set_quota(rec["path"], rec["quota_gb"])
        sh.write_configs(sh.load())
        _set(name, phase="cleaning up")
        _delete_tree(s["cipher"])
        _set(name, phase="done", finished=time.time())
    except Exception as e:
        if _load().get(name, {}).get("phase") in ("copying", "verifying"):
            _put_back(s, priv, password if "password" in locals() else "")
        _fail(name, str(e))
        raise
    finally:
        try:
            os.remove(passfile)
        except OSError:
            pass


def _put_back(s: dict, priv: dict, password: str) -> None:
    """Decrypting stopped before the switch: the private mount goes, the folder is unlocked where it was."""
    try:
        sh.lock(priv)
    except HTTPException:
        subprocess.run(["fusermount3", "-uz", priv["path"]], capture_output=True)
    subprocess.run(["chattr", "-i", priv["path"]], capture_output=True)
    try:
        os.rmdir(priv["path"])
    except OSError:
        pass
    if password and not sh.unlocked(s):
        try:
            sh.unlock(s, password)
        except HTTPException as e:
            print(f"{s['name']} stays locked: {e.detail}", flush=True)


def _fail(name: str, msg: str) -> None:
    st = _load().get(name, {})
    _set(name, phase="failed", error=msg[:400], finished=time.time())
    if st.get("phase") not in ("switching", "cleaning up"):
        _discard(name, st)


def _discard(name: str, st: dict) -> None:
    """Throw away an unfinished copy; the folder is back as it was."""
    s = _share(name)
    mount = _pool_mount(s)
    if st.get("to") == "encrypt":
        tmp = {"name": f"{name} (copy)", "path": f"{mount}/@enc/.{name}.mnt", "cipher": f"{mount}/@enc/{name}", "encrypted": True}
        try:
            sh.lock(tmp)
        except HTTPException:
            subprocess.run(["fusermount3", "-uz", tmp["path"]], capture_output=True)
        if not os.path.ismount(tmp["path"]):          # (never a mounted view: only ever our own temporary folder)
            _delete_tree(tmp["path"])
        _delete_tree(tmp["cipher"])
        sh._forget_key(s)
    else:
        _delete_tree(f"{mount}/.{name}.plain")
    _update_share(name, converting=None)


# ---------- API ----------

def status_all() -> dict:
    d = _load()
    for name, st in d.items():           # (a reboot or crash stopped a copy: say so)
        if st.get("phase") in ("starting", "copying", "verifying") and not _running(name) and time.time() - st.get("started", 0) > 30:
            st.update(phase="failed", error="interrupted (the NAS restarted?) - the original is unchanged; Discard and start again")
    return d


@router.get("")
def list_conversions(_=Depends(require_admin)):
    return status_all()


class Encrypt(BaseModel):
    password: str
    remember: bool = False


def _check_space(s: dict, path: str) -> int:
    size = _size(path)
    free = _free(_pool_mount(s))
    if free < size * 1.05 + (1 << 30):
        raise HTTPException(400, f"not enough free space: the copy needs {size / 1e9:.1f} GB, {free / 1e9:.1f} GB are free on the volume")
    return size


def _start(name: str, args: list[str]) -> None:
    if DEV:
        return
    subprocess.run(["systemctl", "reset-failed", _unit(name)], capture_output=True)
    subprocess.run(["systemd-run", f"--unit={_unit(name)}", "--collect", "--property=LimitCORE=0", "--description", f"Cairnstone: converting shared folder {name}",
                    "--working-directory=/opt/cynthology/backend", "--setenv=CYN_STATE=" + STATE_DIR,
                    "python3", "-m", "cynthology.sharecrypt", *args], capture_output=True, check=True)


def _busy_check(name: str, s: dict) -> None:
    if s.get("usb") or s.get("homes") or name in ("home", "homes"):
        raise HTTPException(400, "this folder can't be converted")
    st = _load().get(name)
    if st and st.get("phase") not in ("done",):
        raise HTTPException(409, "this folder is already being converted - wait, or discard the last attempt first")


@router.post("/{name}/encrypt")
def encrypt(name: str, body: Encrypt, _=Depends(require_admin)):
    s = _share(name)
    _busy_check(name, s)
    if s.get("encrypted"):
        raise HTTPException(409, "this folder is already encrypted")
    from .snapshots import nested_subvolumes
    inner = [] if DEV else nested_subvolumes(s)
    if s.get("homes") or inner:
        raise HTTPException(400, "this folder holds " + ("the users' home folders" if s.get("homes") else
                            "other subvolumes (" + ", ".join(inner[:3]) + ")") + ", which the copy can't take along")
    sh.check_password(body.password)
    from .snapshots import locked_snaps
    if not DEV and locked_snaps(s):
        raise HTTPException(423, "this folder has locked (immutable) snapshots - they hold the unencrypted data and can't be deleted until the locks run out")
    mount = _pool_mount(s)
    cipher = f"{mount}/@enc/{name}"
    if os.path.exists(cipher) or os.path.exists(f"{mount}/.{name}.old"):
        raise HTTPException(409, f"{cipher} or an earlier attempt's folder already exists - remove it first")
    size = _check_space(s, s["path"]) if not DEV else 0
    recovery = sh.init_store(cipher, body.password) if not DEV else "a1b2c3d4-" * 7 + "a1b2c3d4"
    if body.remember:
        sh.remember_key({**s, "encrypted": True}, body.password)
    _update_share(name, converting="encrypt", auto_unlock=body.remember)
    _close_smb(name)
    _drop(name)
    _set(name, to="encrypt", phase="starting", total=size, done=0, started=time.time())
    pf = sh._passfile(body.password) if not DEV else ""      # (root-only, removed by the job)
    try:
        _start(name, ["encrypt", name, pf])
    except subprocess.CalledProcessError:
        _discard(name, {"to": "encrypt"})
        _drop(name)
        raise HTTPException(500, "could not start the conversion")
    return {"ok": True, "recovery_key": recovery}


class Decrypt(BaseModel):
    password: str


def _password_right(cipher: str, password: str) -> bool:
    r = subprocess.run(["gocryptfs-xray", "-dumpmasterkey", os.path.join(cipher, "gocryptfs.conf")],
                       input=password + "\n", capture_output=True, text=True, timeout=300)
    return r.returncode == 0 and len(re.sub(r"[^0-9a-f]", "", r.stdout.lower())) == 64


@router.post("/{name}/decrypt")
def decrypt(name: str, body: Decrypt, _=Depends(require_admin)):
    s = _share(name)
    _busy_check(name, s)
    if not s.get("encrypted"):
        raise HTTPException(409, "this folder isn't encrypted")
    if not sh.unlocked(s):
        raise HTTPException(423, "unlock the folder first")
    mount = _pool_mount(s)
    if os.path.exists(f"{mount}/.{name}.plain"):
        raise HTTPException(409, f"{mount}/.{name}.plain already exists - remove it first")
    size = _check_space(s, s["path"]) if not DEV else 0
    if not DEV and not _password_right(s["cipher"], body.password):
        raise HTTPException(400, "wrong password")
    _update_share(name, converting="decrypt")
    _close_smb(name)
    _drop(name)
    _set(name, to="decrypt", phase="starting", total=size, done=0, started=time.time())
    try:
        pf = sh._passfile(body.password) if not DEV else ""      # (root-only, removed by the job)
        _start(name, ["decrypt", name, pf])
    except subprocess.CalledProcessError:
        _discard(name, {"to": "decrypt"})
        _drop(name)
        raise HTTPException(500, "could not start the conversion")
    return {"ok": True}


@router.post("/{name}/cancel")
def cancel(name: str, _=Depends(require_admin)):
    st = _load().get(name)
    if not st:
        raise HTTPException(404, "nothing is being converted")
    if st.get("phase") in ("switching", "cleaning up"):
        raise HTTPException(409, "almost done - it can't be cancelled any more")
    if not DEV:
        subprocess.run(["systemctl", "stop", _unit(name)], capture_output=True)
    _discard(name, st)
    _drop(name)
    return {"ok": True}


@router.post("/{name}/dismiss")
def dismiss(name: str, _=Depends(require_admin)):
    """Clear a finished conversion - or a failed one (its leftovers are thrown away; the folder stays as it was)."""
    st = status_all().get(name)
    if not st:
        return {"ok": True}
    if st.get("phase") == "failed" and not _running(name):
        if st.get("old"):
            raise HTTPException(409, f"interrupted while switching: the original data is in {st['old']} - ask for help before deleting anything")
        _discard(name, st)
    elif st.get("phase") != "done":
        raise HTTPException(409, "still running")
    _drop(name)
    return {"ok": True}


if __name__ == "__main__":
    import sys
    if sys.argv[1:2] == ["encrypt"] and len(sys.argv) == 4:
        run_encrypt(sys.argv[2], sys.argv[3])
    elif sys.argv[1:2] == ["decrypt"] and len(sys.argv) == 4:
        run_decrypt(sys.argv[2], sys.argv[3])
    else:
        sys.exit("usage: python3 -m cynthology.sharecrypt encrypt|decrypt <share> <passfile>")
