"""Instant VM Recovery (VMware Backup): a VM runs straight from a backup in seconds, before anything is copied back.

The NAS puts the backup version's files together in its root-only work folder (<volume>/.cynthology-work/vmware/
instant/<id>, outside every shared folder) - reflinked on btrfs, so it takes
no time and no space, and the running VM's writes never touch the backup itself (a snapshot chain is merged first, see
vmbrowse.flatten). That folder is exported over NFS to the chosen ESXi host only, mounted there as a datastore
(cyn-instant-<id>), and the VM is registered and started from it - as a new VM, with its network cards
disconnected unless asked otherwise (the original may still be running).

Then: "Move to datastore" moves the running VM to real storage (vMotion of its storage - the datastore is released
when it's done), or "Stop" powers it off and removes it. Either way the NFS datastore, the export and the folder go.

The exports live in /etc/exports.d/cyn-instant.exports (the shared folders' own file is rewritten on every change).
"""
import json
import os
import re
import secrets
import socket
import subprocess
import sys
import time
import uuid as uuid_mod

from fastapi import HTTPException

from .util import DEV, STATE_DIR, run

DIR = os.path.join(STATE_DIR, "vmware")
STATE = os.path.join(DIR, "instant.json")
EXPORTS = os.path.join(STATE_DIR, "cyn-instant.exports") if DEV else "/etc/exports.d/cyn-instant.exports"
LOG = os.path.join(DIR, "instant.log")
UNIT = "cyn-vmware-instant"


def sessions() -> list[dict]:
    try:
        with open(STATE) as f:
            return json.load(f)
    except (OSError, ValueError):
        return []


def _save(lst: list[dict]) -> None:
    os.makedirs(DIR, mode=0o700, exist_ok=True)
    with open(STATE + ".tmp", "w") as f:
        json.dump(lst, f)
    os.replace(STATE + ".tmp", STATE)


def _update(sid: str, **kw) -> dict:
    lst = sessions()
    s = next((x for x in lst if x["id"] == sid), None)
    if s is None:
        raise HTTPException(404, "no such instant recovery")
    s.update(kw)
    _save(lst)
    return s


def _remove(sid: str) -> None:
    _save([x for x in sessions() if x["id"] != sid])


# ---------- NFS ----------

def render_exports(lst: list[dict]) -> str:
    """One export per session, to that ESXi host's address only (pure; unit tested)."""
    out = ["# Managed by Cairnstone (VMware Backup > Instant recovery) - rewritten as recoveries start and end"]
    for s in lst:
        if s.get("path") and s.get("host_ip") and s.get("fsid"):
            path = s["path"].replace("\\", "\\\\").replace('"', "")
            out.append(f'"{path}" {s["host_ip"]}(rw,no_root_squash,sync,no_subtree_check,fsid={s["fsid"]})')
    return "\n".join(out) + "\n"


def apply_exports() -> None:
    os.makedirs(os.path.dirname(EXPORTS), exist_ok=True)
    with open(EXPORTS + ".tmp", "w") as f:
        f.write(render_exports(sessions()))
    os.replace(EXPORTS + ".tmp", EXPORTS)
    if DEV:
        return
    if any(s.get("path") for s in sessions()):
        run(["systemctl", "start", "nfs-server"], check=False)
    run(["exportfs", "-ra"], check=False)


def nas_address_for(host_ip: str) -> str:
    """This NAS's address as the ESXi host reaches it (the source address of the route to it)."""
    out = subprocess.run(["ip", "-o", "route", "get", host_ip], capture_output=True, text=True).stdout
    m = re.search(r"\bsrc\s+(\S+)", out)
    if not m:
        raise RuntimeError(f"no route to {host_ip}")
    return m.group(1)


# ---------- vSphere (the calls only this feature needs) ----------

def host_ip(vs, host_id: str) -> str:
    """The management address of an ESXi host."""
    h = vs.vim.HostSystem(host_id, vs.si._stub)
    d = vs._props(h, ["name", "config.network.vnic"])
    for v in d.get("config.network.vnic") or []:
        ip = getattr(getattr(v.spec, "ip", None), "ipAddress", "")
        if ip and not ip.startswith("169.254."):
            return ip
    try:
        return socket.getaddrinfo(d.get("name", ""), 443, socket.AF_INET)[0][4][0]
    except OSError:
        raise RuntimeError(f"couldn't find the address of host {d.get('name')}")


def add_nfs_datastore(vs, host_id: str, nas_ip: str, path: str, name: str) -> str:
    h = vs.vim.HostSystem(host_id, vs.si._stub)
    dss = vs._props(h, ["configManager.datastoreSystem"])["configManager.datastoreSystem"]
    spec = vs.vim.host.NasVolume.Specification(remoteHost=nas_ip, remotePath=path, localPath=name, accessMode="readWrite", type="NFS")
    try:
        return dss.CreateNasDatastore(spec=spec)._moId
    except Exception as e:  # noqa: BLE001 - (vSphere faults: shown as they are)
        raise RuntimeError(f"the host couldn't mount the NAS over NFS ({getattr(e, 'msg', None) or e}) - "
                           "is NFS allowed in the NAS's firewall for this host?")


def remove_datastore(vs, host_id: str, ds_id: str) -> None:
    h = vs.vim.HostSystem(host_id, vs.si._stub)
    dss = vs._props(h, ["configManager.datastoreSystem"])["configManager.datastoreSystem"]
    dss.RemoveDatastore(datastore=vs.vim.Datastore(ds_id, vs.si._stub))


def datastore_vms(vs, ds_id: str) -> list[str]:
    return [v._moId for v in vs._props(vs.vim.Datastore(ds_id, vs.si._stub), ["vm"]).get("vm") or []]


def power_off_and_unregister(vs, vm_id: str) -> None:
    vm = vs._vm(vm_id)
    if vs._props(vm, ["runtime.powerState"]).get("runtime.powerState") == "poweredOn":
        vs._wait(vm.PowerOffVM_Task(), "powering off")
    vm.UnregisterVM()


def relocate(vs, vm_id: str, datastore: str, progress=None) -> None:
    target = next((o for o, d in vs._all(vs.vim.Datastore, ["summary.name"]) if d.get("summary.name") == datastore), None)
    if target is None:
        raise RuntimeError(f"datastore '{datastore}' not found")
    vs._wait(vs._vm(vm_id).RelocateVM_Task(spec=vs.vim.vm.RelocateSpec(datastore=target)), "moving the VM's storage", progress)


# ---------- the recovery folder ----------

def build_folder(repo, m: dict, name: str, rel: str, network: bool, log=print) -> dict:
    """The VM's files from the backup, ready to run: settings for the copy, every disk one plain disk.
    -> {"vmx": its file name}."""
    from . import vmbrowse
    from .m365 import safe_name
    from .vmware import _v2, flat_descriptor, plan_restore, rewrite_vmx
    m = _v2(m)
    plan = plan_restore(m)
    by_path = {f["path"]: f for f in m["files"]}
    repo.work.mkdir(rel)
    disk_names = {}
    for di, d in enumerate(plan["disks"]):
        md = m["disks"][di]
        flat = d["final"][:-5] + "-flat.vmdk"
        exts = md["chain"][0]["extents"]
        if len(md["chain"]) > 1 or len(exts) != 1:
            log(f"{d['label']}: merging its snapshot files")
            img = vmbrowse.flatten(repo, m, md, f"{rel}/{flat}", log)
            size = os.path.getsize(img)
        else:
            f = by_path[exts[0]]
            vmbrowse.assemble(repo, f["chunks"], f["size"], f"{rel}/{flat}")
            size = f["size"]
        desc = b"".join(repo.blocks(by_path[md["chain"][0]["descriptor"]]["chunks"])).decode("utf-8", "replace")
        data = flat_descriptor(desc, size, flat).encode()
        repo.work.write(f"{rel}/{d['final']}", lambda w, x=data: (w(x), len(x))[1])
        disk_names[d["current"]] = d["final"]
        disk_names[d["links"][0]["descriptor"].rsplit("/", 1)[-1]] = d["final"]
    for f in m["files"]:
        if f["kind"] == "extra":
            data = b"".join(repo.blocks(f["chunks"]))
            repo.work.write(f"{rel}/{safe_name(plan['files'][f['path']])}", lambda w, x=data: (w(x), len(x))[1])
    cfg = next(f for f in m["files"] if f["kind"] == "config")
    text = rewrite_vmx(b"".join(repo.blocks(cfg["chunks"])).decode("utf-8", "replace"), name, disk_names)
    if not network:
        text = re.sub(r'^(\s*ethernet\d+\.startConnected\s*=).*\n?', "", text, flags=re.M)
        nics = sorted(set(re.findall(r'^\s*(ethernet\d+)\.present\s*=\s*"TRUE"', text, flags=re.M | re.I)))
        text += "".join(f'{n}.startConnected = "FALSE"\n' for n in nics)
    data = text.encode()
    vmx = plan["files"][cfg["path"]]
    repo.work.write(f"{rel}/{vmx}", lambda w, x=data: (w(x), len(x))[1])
    return {"vmx": vmx}


# ---------- start / move / stop (run in a transient unit: merging and mounting take a while) ----------

def start(params: dict, vs=None, repo=None, log=print) -> dict:
    from .vmware import VMError, _v2, connect, open_repo
    sid = params["id"]
    own_vs, own_repo = vs is None, repo is None
    repo = repo or open_repo()
    try:
        m = repo.manifest(params["uuid"], params["version"])
        if not m:
            raise RuntimeError("that backup doesn't exist (any more)")
        rel = f"instant/{sid}"
        path = repo.work_path(rel)
        _update(sid, state="preparing", path=path, rel=rel, fsid=str(uuid_mod.uuid4()))
        log(f"putting {m['vm']} ({params['version']}) together")
        built = build_folder(repo, _v2(m), params["name"], rel, params.get("network", False), log)
        vs = vs or connect()
        hip = host_ip(vs, params["host"])
        nas_ip = nas_address_for(hip) if not DEV else "127.0.0.1"
        _update(sid, host_ip=hip, state="exporting")
        apply_exports()
        ds_name = f"cyn-instant-{sid}"
        log(f"mounting it on the host as datastore {ds_name} (NFS from {nas_ip})")
        ds_id = add_nfs_datastore(vs, params["host"], nas_ip, path, ds_name)
        _update(sid, ds_id=ds_id, ds_name=ds_name, state="registering")
        dc, _ = vs.datastore_datacenter(ds_name)
        vm_id = vs.register(f"[{ds_name}] {built['vmx']}", params["name"], dc, params["host"])
        _update(sid, vm_id=vm_id)
        if params.get("power_on", True):
            vs.power_on(vm_id)
        log(f"{params['name']} is running from the NAS")
        return _update(sid, state="running", ready=int(time.time()))
    except (VMError, RuntimeError, OSError, HTTPException) as e:
        msg = getattr(e, "detail", None) or str(e)
        log(f"failed: {msg}")
        s = _update(sid, state="failed", error=str(msg)[:500])
        try:
            cleanup(sid, vs, repo, log)
        except Exception as ce:  # noqa: BLE001
            log(f"cleaning up after the failure: {ce}")
        return s
    finally:
        if own_vs and vs:
            vs.close()
        if own_repo:
            repo.close()


def cleanup(sid: str, vs, repo, log=print, keep: bool = False) -> None:
    """Release the datastore, the export and the folder (the VM must be gone from the datastore first)."""
    s = next((x for x in sessions() if x["id"] == sid), None)
    if not s:
        return
    if s.get("ds_id") and vs is not None:
        try:
            remove_datastore(vs, s["host"], s["ds_id"])
        except Exception as e:  # noqa: BLE001
            if _datastore_exists(vs, s["ds_id"]):
                raise RuntimeError(f"the host couldn't release datastore {s.get('ds_name')}: {getattr(e, 'msg', None) or e}")
            log(f"datastore {s.get('ds_name')} was already gone")
    _update(sid, path="", state="cleaning")
    try:
        apply_exports()
    except Exception as e:  # noqa: BLE001 - (the folder is removed below either way; the export goes with the next change)
        log(f"updating the NFS exports: {e}")
    if s.get("rel") and repo is not None:
        try:
            repo.work.remove(s["rel"])
        except Exception as e:  # noqa: BLE001
            log(f"removing the work folder: {e}")
    if keep:                                   # (a finished move stays on the page until it's dismissed)
        _update(sid, state="moved", finished=int(time.time()), progress=100)
    else:
        _remove(sid)
    log("cleaned up")


def _datastore_exists(vs, ds_id: str) -> bool:
    try:
        vs._props(vs.vim.Datastore(ds_id, vs.si._stub), ["summary.name"])
        return True
    except Exception as e:  # noqa: BLE001
        return "ManagedObjectNotFound" not in type(e).__name__ + str(e)


def stop(sid: str, vs=None, repo=None, log=print) -> None:
    """Power off the recovered VM, remove it, and release everything."""
    from .vmware import connect, open_repo
    own_vs, own_repo = vs is None, repo is None
    s = next((x for x in sessions() if x["id"] == sid), None)
    if not s:
        raise HTTPException(404, "no such instant recovery")
    vs = vs or connect()
    repo = repo or open_repo()
    try:
        if s.get("vm_id"):
            try:
                power_off_and_unregister(vs, s["vm_id"])
            except Exception as e:  # noqa: BLE001 - (already removed in vCenter: fine)
                log(f"removing the VM: {getattr(e, 'msg', None) or e}")
        cleanup(sid, vs, repo, log)
    finally:
        if own_vs:
            vs.close()
        if own_repo:
            repo.close()


def move(sid: str, datastore: str, vs=None, repo=None, log=print) -> None:
    """Move the running VM's storage to a real datastore, then release the NAS's one."""
    from .vmware import connect, open_repo
    own_vs, own_repo = vs is None, repo is None
    s = next((x for x in sessions() if x["id"] == sid), None)
    if not s or s.get("state") not in ("running", "moving"):          # ("moving": claimed by the API before starting this)
        raise HTTPException(409, "that recovery isn't running")
    vs = vs or connect()
    repo = repo or open_repo()
    try:
        log(f"moving {s['name']}'s storage to {datastore} - it keeps running")
        _update(sid, state="moving", target=datastore, progress=0)
        relocate(vs, s["vm_id"], datastore, lambda p: _update(sid, progress=p))
        left = datastore_vms(vs, s["ds_id"]) if s.get("ds_id") else []
        if left:
            raise RuntimeError("the VM still uses the NAS's datastore after moving")
        log(f"moved to {datastore}; releasing the NAS's datastore")
        cleanup(sid, vs, repo, log, keep=True)
        log(f"{s['name']} now runs from {datastore} - done")
    except Exception as e:  # noqa: BLE001
        _update(sid, state="running", error=f"moving failed: {getattr(e, 'detail', None) or getattr(e, 'msg', None) or e}"[:500])
        raise
    finally:
        if own_vs:
            vs.close()
        if own_repo:
            repo.close()


def new_session(params: dict) -> dict:
    sid = secrets.token_hex(4)
    lst = sessions()
    s = {"id": sid, "uuid": params["uuid"], "version": params["version"], "vm": params.get("vm", ""), "name": params["name"],
         "host": params["host"], "state": "starting", "started": int(time.time()), "error": "",
         "boottest": bool(params.get("boottest"))}
    lst.append(s)
    _save(lst)
    return s


def _logger():
    os.makedirs(DIR, mode=0o700, exist_ok=True)
    lf = open(LOG, "a")

    def say(msg):
        print(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}", file=lf, flush=True)
    return say


if __name__ == "__main__":
    cmd, sid = (sys.argv[1:3] + ["", ""])[:2]
    with open(os.path.join(DIR, f"instant-{sid}.json")) as f:
        params = json.load(f)
    say = _logger()
    try:
        if cmd == "start":
            start(params, log=say)
        elif cmd == "move":
            move(sid, params["target"], log=say)
        elif cmd == "stop":
            stop(sid, log=say)
    except Exception as e:  # noqa: BLE001
        say(f"failed: {getattr(e, 'detail', None) or e}")
        sys.exit(1)
