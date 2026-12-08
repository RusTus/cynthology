"""VMware Backup: virtual machines on VMware ESXi / vCenter, backed up to a shared folder - agentless (nothing is
installed in the VMs or on the hosts).

Our own implementation on VMware's public vSphere API (python3-pyvmomi, Apache-licensed, a Debian package) - no
VMware binaries (VDDK) and nothing of Synology's.

How a backup works ("network mode"): the VM gets a snapshot (application-consistent through VMware Tools when they
run), so its disks stop changing; their files are read over HTTPS from the datastore (the /folder file service of
ESXi or vCenter), cut into 4 MiB pieces and stored once each (pieces already on the NAS aren't stored again, empty
ones not at all); then the snapshot is removed - also when something fails. Each backup reads the whole disks (the
transfer is full, the storage is incremental through the deduplication).

In <share>/<folder>/:
  chunks/ab/<sha256>                            - the pieces
  vms/<VM uuid>/<UTC time>/manifest.json         - one per backup: which pieces make up which file, the VM's settings
A backup without manifest.json didn't finish (its pieces go with the next clean-up).

Restore: the files are put back on a datastore (into a new folder, as a new VM: the original is never touched) and
the VM is registered. Disks can also be downloaded as files.

Certificates: a host with a certificate from a trusted authority is checked normally; a self-signed one (ESXi's
default) is pinned - its SHA-256 fingerprint is shown once for the administrator to confirm, and from then on only
that exact certificate is accepted. Certificate checking is never switched off.
"""
import datetime
import hashlib
import json
import os
import re
import socket
import ssl
import stat
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from . import safepath
from . import shares as shares_mod
from .auth import require_admin
from .m365 import Store, safe_name
from .util import DEV, STATE_DIR, run

router = APIRouter(prefix="/api/vmware", tags=["vmware"])

DIR = os.path.join(STATE_DIR, "vmware")
CFG = os.path.join(DIR, "config.json")
STATUS = os.path.join(DIR, "status.json")
LOG = os.path.join(DIR, "run.log")
UNIT = "cyn-vmware"
RUNIT = "cyn-vmware-restore"
CHUNK = 4 << 20
ZERO = bytes(CHUNK)
SNAP_NAME = "Cairnstone backup"
OLD_SNAP_NAMES = (SNAP_NAME, "Cynthology backup")   # (left by a backup that stopped halfway before the rename)
HOST_RE = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9.-]{0,252})$|^\[?[0-9a-fA-F:.]+\]?$")
_lock = threading.Lock()


class VMError(Exception):
    pass


# ---------- settings ----------

def config() -> dict:
    try:
        with open(CFG) as f:
            c = json.load(f)
    except (OSError, ValueError):
        c = {}
    jobs = c.get("jobs") or []
    if not jobs and c.get("vms"):        # (1.10-1.14: one set of VMs and settings - it becomes the job "Default")
        jobs = [{"id": "default", "name": "Default", "vms": list(c.get("vms", [])), "names": dict(c.get("names", {})),
                 "enabled": bool(c.get("enabled", False)), "days": list(range(7)), "hour": int(c.get("hour", 1)),
                 "keep_last": int(c.get("keep", 7)), "keep_daily": 0, "keep_weekly": 0, "keep_monthly": 0,
                 "quiesce": bool(c.get("quiesce", True)), "cbt": bool(c.get("cbt", True))}]
    return {"host": c.get("host", ""), "port": int(c.get("port", 443)), "user": c.get("user", ""),
            "password": c.get("password", ""), "cert": c.get("cert", ""), "fingerprint": c.get("fingerprint", ""),
            "share": c.get("share", ""), "folder": c.get("folder", "VMware"), "parallel": int(c.get("parallel", 2)),
            "boot_host": str(c.get("boot_host", "")), "repo_key": str(c.get("repo_key", "")),
            "repo_info": c.get("repo_info") if isinstance(c.get("repo_info"), dict) else {}, "jobs": [_job(j) for j in jobs]}


def _job(j: dict) -> dict:
    return {"id": str(j.get("id", "")), "name": str(j.get("name", "")), "vms": list(j.get("vms", [])), "names": dict(j.get("names", {})),
            "enabled": bool(j.get("enabled", True)), "days": sorted({int(d) for d in j.get("days", range(7)) if 0 <= int(d) <= 6}),
            "hour": int(j.get("hour", 1)), "minute": int(j.get("minute", 0)),
            "keep_last": int(j.get("keep_last", 7)), "keep_daily": int(j.get("keep_daily", 0)), "keep_weekly": int(j.get("keep_weekly", 0)),
            "keep_monthly": int(j.get("keep_monthly", 0)), "quiesce": bool(j.get("quiesce", True)), "cbt": bool(j.get("cbt", True)),
            "boottest": bool(j.get("boottest", False))}


def job_cfg(c: dict, job: dict) -> dict:
    """The settings one run works with: the connection's and the job's."""
    return {**{k: v for k, v in c.items() if k != "jobs"}, **job, "job": job["id"]}


def retain(times: list[int], job: dict) -> set[int]:
    """Which of these backups (their times, oldest first) the keep rules keep: the last N, plus the newest of each of
    the last D days, W weeks and M months that have one (pure; unit tested)."""
    import datetime as dt
    keep = {len(times) - 1} if times else set()          # (the newest always)
    n = max(0, job.get("keep_last", 0))
    keep |= set(range(max(0, len(times) - n), len(times)))
    for rule, key in (("keep_daily", lambda d: d.date()), ("keep_weekly", lambda d: tuple(d.isocalendar())[:2]),
                      ("keep_monthly", lambda d: (d.year, d.month))):
        want, seen = max(0, job.get(rule, 0)), set()
        for i in range(len(times) - 1, -1, -1):
            if len(seen) >= want:
                break
            k = key(dt.datetime.fromtimestamp(times[i]))
            if k not in seen:
                seen.add(k)
                keep.add(i)
    return keep


def _save_config(c: dict) -> None:
    os.makedirs(DIR, mode=0o700, exist_ok=True)
    os.chmod(DIR, 0o700)
    tmp = CFG + ".tmp"
    with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600), "w") as f:
        os.fchmod(f.fileno(), 0o600)
        json.dump(c, f)
    os.replace(tmp, CFG)


def _public(c: dict) -> dict:
    return {**{k: v for k, v in c.items() if k not in ("password", "cert", "repo_key", "repo_info")}, "has_password": bool(c["password"])}


# ---------- certificates ----------

def fingerprint(pem: str) -> str:
    h = hashlib.sha256(ssl.PEM_cert_to_DER_cert(pem)).hexdigest().upper()
    return ":".join(h[i:i + 2] for i in range(0, len(h), 2))


def ssl_context(cert: str = "") -> ssl.SSLContext:
    """cert: a pinned certificate (PEM) - exactly that certificate is trusted (its name isn't checked: a host's
    self-signed certificate rarely names it the way it's reached). Without one: the system's authorities, by name."""
    if not cert:
        return ssl.create_default_context()
    ctx = ssl.create_default_context(cadata=cert)
    ctx.check_hostname = False
    ctx.verify_flags |= getattr(ssl, "VERIFY_X509_PARTIAL_CHAIN", 0)
    ctx.verify_flags &= ~getattr(ssl, "VERIFY_X509_STRICT", 0)      # (ESXi's own certificates miss some extensions)
    return ctx


def probe(host: str, port: int = 443) -> dict:
    """The certificate the host presents (fetched without trusting it - only to show its fingerprint), and whether
    the system's authorities vouch for it."""
    try:
        pem = ssl.get_server_certificate((host, port), timeout=15)
    except (OSError, ssl.SSLError) as e:
        raise VMError(f"can't reach {host}:{port}: {e}")
    trusted = True
    try:
        with socket.create_connection((host, port), timeout=15) as s, ssl.create_default_context().wrap_socket(s, server_hostname=host):
            pass
    except (OSError, ssl.SSLError):
        trusted = False
    subject = ""
    try:
        import tempfile
        with tempfile.NamedTemporaryFile("w", suffix=".pem") as f:
            f.write(pem)
            f.flush()
            d = ssl._ssl._test_decode_cert(f.name)
        subject = ", ".join(f"{k}={v}" for rdn in d.get("subject", ()) for k, v in rdn)
    except Exception:  # noqa: BLE001 - (only for display)
        pass
    return {"pem": pem, "fingerprint": fingerprint(pem), "trusted": trusted, "subject": subject}


# ---------- vSphere ----------

class VSphere:
    """The handful of vSphere operations a backup needs, on pyVmomi (python3-pyvmomi)."""

    def __init__(self, host: str, user: str, password: str, cert: str = "", port: int = 443):
        try:
            from pyVim.connect import SmartConnect
            from pyVmomi import vim, vmodl
        except ImportError:
            raise VMError("the VMware library isn't installed - run: sudo apt install python3-pyvmomi")
        self.vim, self.vmodl = vim, vmodl
        self.host, self.port, self.ctx = host, port, ssl_context(cert)
        try:
            self.si = SmartConnect(host=host, port=port, user=user, pwd=password, sslContext=self.ctx, connectionPoolTimeout=60)
        except vim.fault.InvalidLogin:
            raise VMError("the user name or password was refused")
        except ssl.SSLCertVerificationError as e:
            raise VMError(f"the host's certificate isn't the one you confirmed ({e.verify_message}) - check it again under Settings")
        except (OSError, ssl.SSLError) as e:
            raise VMError(f"can't connect to {host}: {e}")
        self.content = self.si.RetrieveContent()

    def close(self):
        try:
            from pyVim.connect import Disconnect
            Disconnect(self.si)
        except Exception:  # noqa: BLE001
            pass

    def about(self) -> dict:
        a = self.content.about
        return {"name": a.fullName, "type": a.apiType, "version": a.version}

    # --- reading the inventory (all properties of a kind in one call) ---
    def _all(self, kind, paths: list[str]) -> list[tuple]:
        P = self.vmodl.query.PropertyCollector
        view = self.content.viewManager.CreateContainerView(self.content.rootFolder, [kind], True)
        try:
            spec = P.FilterSpec(objectSet=[P.ObjectSpec(obj=view, skip=True, selectSet=[P.TraversalSpec(name="v", path="view", skip=False, type=self.vim.view.ContainerView)])],
                                propSet=[P.PropertySpec(type=kind, pathSet=paths)])
            out, res = [], self.content.propertyCollector.RetrievePropertiesEx([spec], P.RetrieveOptions())
            while res:
                out += [(o.obj, {p.name: p.val for p in o.propSet}) for o in res.objects]
                res = self.content.propertyCollector.ContinueRetrievePropertiesEx(res.token) if res.token else None
            return out
        finally:
            view.Destroy()

    def _props(self, obj, paths: list[str]) -> dict:
        P = self.vmodl.query.PropertyCollector
        spec = P.FilterSpec(objectSet=[P.ObjectSpec(obj=obj)], propSet=[P.PropertySpec(type=type(obj), pathSet=paths)])
        r = self.content.propertyCollector.RetrievePropertiesEx([spec], P.RetrieveOptions())
        return {p.name: p.val for p in r.objects[0].propSet} if r and r.objects else {}

    def vms(self) -> list[dict]:
        out = []
        for obj, d in self._all(self.vim.VirtualMachine, ["name", "runtime.powerState", "config.template", "config.instanceUuid",
                                                           "guest.toolsRunningStatus", "snapshot", "config.hardware.numCPU",
                                                           "config.hardware.memoryMB", "config.guestFullName", "summary.storage.committed"]):
            if d.get("config.template"):
                continue
            out.append({"id": obj._moId, "name": d.get("name", obj._moId), "uuid": d.get("config.instanceUuid") or obj._moId,
                        "power": d.get("runtime.powerState", ""), "tools": d.get("guest.toolsRunningStatus") == "guestToolsRunning",
                        "snapshots": [s for s in self._snapshots(d.get("snapshot"))],
                        "cpu": d.get("config.hardware.numCPU"), "memory_mb": d.get("config.hardware.memoryMB"),
                        "guest": d.get("config.guestFullName") or "", "used": d.get("summary.storage.committed") or 0})
        return sorted(out, key=lambda v: v["name"].lower())

    def _snapshots(self, info) -> list[str]:
        out = []

        def walk(lst):
            for s in lst or []:
                out.append(s.name)
                walk(s.childSnapshotList)
        walk(getattr(info, "rootSnapshotList", None))
        return out

    def _vm(self, vm_id: str):
        return self.vim.VirtualMachine(vm_id, self.si._stub)

    def snapshot_names(self, vm_id: str) -> list[str]:
        return self._snapshots(self._props(self._vm(vm_id), ["snapshot"]).get("snapshot"))

    def vm_datacenter(self, vm_id: str) -> tuple:
        return self.datacenter_of(self._vm(vm_id))

    def datastore_datacenter(self, name: str) -> tuple:
        """(datacenter, its path) holding the datastore of that name."""
        for dc, d in self._all(self.vim.Datacenter, ["datastore"]):
            for ds in d.get("datastore") or []:
                if self._props(ds, ["summary.name"]).get("summary.name") == name:
                    return dc, self._dc_path(dc)
        raise VMError(f"datastore '{name}' not found")

    def _dc_path(self, dc) -> str:
        parts, p = [], dc
        while p is not None and p != self.content.rootFolder:
            d = self._props(p, ["name", "parent"])
            parts.insert(0, d.get("name"))
            p = d.get("parent")
        return "/".join(parts)

    def hosts(self) -> list[dict]:
        return [{"id": o._moId, "name": d.get("name"), "state": d.get("runtime.connectionState")}
                for o, d in self._all(self.vim.HostSystem, ["name", "runtime.connectionState"])]

    def datastores(self) -> list[dict]:
        return sorted(({"name": d.get("summary.name"), "type": d.get("summary.type"), "free": d.get("summary.freeSpace") or 0,
                        "capacity": d.get("summary.capacity") or 0, "ok": bool(d.get("summary.accessible"))}
                       for _, d in self._all(self.vim.Datastore, ["summary.name", "summary.type", "summary.freeSpace", "summary.capacity", "summary.accessible"])),
                      key=lambda x: x["name"].lower())

    def datacenter_of(self, obj) -> tuple:
        """(the datacenter, its inventory path - for the file service's dcPath)."""
        cur = self._props(obj, ["parent"]).get("parent")
        while cur is not None and not isinstance(cur, self.vim.Datacenter):
            cur = self._props(cur, ["parent"]).get("parent")
        if cur is None:
            raise VMError("couldn't find the VM's datacenter")
        return cur, self._dc_path(cur)

    # --- snapshots ---
    def _wait(self, task, what: str, progress=None):
        last = None
        while True:
            info = self._props(task, ["info.state", "info.error", "info.result"] + (["info.progress"] if progress else []))
            st = info.get("info.state")
            if progress and info.get("info.progress") is not None and info.get("info.progress") != last:
                last = info.get("info.progress")
                try:
                    progress(int(last))
                except Exception:  # noqa: BLE001 - (only for the page)
                    pass
            if st == "success":
                return info.get("info.result")
            if st == "error":
                err = info.get("info.error")
                raise VMError(f"{what}: {getattr(err, 'msg', None) or err}")
            time.sleep(1)

    def snapshot(self, vm_id: str, quiesce: bool) -> str:
        t = self._vm(vm_id).CreateSnapshot_Task(name=SNAP_NAME, description="Made by Cairnstone for a backup - removed when it ends",
                                                memory=False, quiesce=quiesce)
        return self._wait(t, "snapshot")._moId

    def remove_snapshot(self, snap_id: str) -> None:
        self._wait(self.vim.vm.Snapshot(snap_id, self.si._stub).RemoveSnapshot_Task(removeChildren=False, consolidate=True), "removing the snapshot")

    def our_snapshots(self, vm_id: str) -> list[str]:
        """Snapshots this backup left behind (e.g. the NAS restarted mid-backup)."""
        out = []

        def walk(lst):
            for s in lst or []:
                if s.name in OLD_SNAP_NAMES:
                    out.append(s.snapshot._moId)
                walk(s.childSnapshotList)
        walk(getattr(self._props(self._vm(vm_id), ["snapshot"]).get("snapshot"), "rootSnapshotList", None))
        return out

    def layout(self, vm_id: str) -> dict:
        """The VM's files as they are with our snapshot in place. Per disk the chain of files below our snapshot -
        the base disk and the deltas of the VM's own snapshots, all frozen now - not our snapshot's delta (where the
        running VM writes meanwhile)."""
        d = self._props(self._vm(vm_id), ["layoutEx", "config.files.vmPathName", "config.hardware.device", "name"])
        lx = d["layoutEx"]
        files = {f.key: f for f in lx.file}
        labels = {dev.key: (dev.deviceInfo.label if dev.deviceInfo else str(dev.key), getattr(dev, "capacityInBytes", 0))
                  for dev in d.get("config.hardware.device") or [] if isinstance(dev, self.vim.vm.device.VirtualDisk)}
        disks = []
        for dk in lx.disk:
            links = []
            for link in dk.chain:
                fl = [files[k] for k in link.fileKey if k in files]
                desc = next((f.name for f in fl if f.type == "diskDescriptor"), None)
                if desc:
                    links.append({"descriptor": desc, "extents": [f.name for f in fl if f.type == "diskExtent"]})
            if not links:
                continue
            current = links[-1]["descriptor"]
            frozen = links[:-1] if len(links) > 1 else links          # (without our snapshot's delta)
            label, cap = labels.get(dk.key, (str(dk.key), 0))
            disks.append({"key": dk.key, "label": label, "capacity": cap, "chain": frozen, "current": current})
        vmx = d["config.files.vmPathName"]
        vmdir = vmx.rsplit("/", 1)[0] if "/" in vmx else vmx.split("]")[0] + "]"
        extra = [f.name for f in lx.file if f.type in ("nvram", "extendedConfig") and f.name.startswith(vmdir + "/")]
        return {"vmx": vmx, "extra": extra, "disks": disks}

    # --- changed block tracking ---
    def enable_cbt(self, vm_id: str) -> bool:
        """Turn on changed block tracking (takes effect with the next snapshot). -> whether it was already on."""
        if self._props(self._vm(vm_id), ["config.changeTrackingEnabled"]).get("config.changeTrackingEnabled"):
            return True
        self._wait(self._vm(vm_id).ReconfigVM_Task(spec=self.vim.vm.ConfigSpec(changeTrackingEnabled=True)), "turning on changed block tracking")
        return False

    def change_ids(self, snap_id: str) -> dict:
        """Disk key -> its change id at our snapshot."""
        devs = self._props(self.vim.vm.Snapshot(snap_id, self.si._stub), ["config.hardware.device"]).get("config.hardware.device") or []
        return {dev.key: getattr(dev.backing, "changeId", None) for dev in devs if isinstance(dev, self.vim.vm.device.VirtualDisk)}

    def changed_areas(self, vm_id: str, snap_id: str, key: int, change_id: str, capacity: int) -> list[tuple[int, int]]:
        snap = self.vim.vm.Snapshot(snap_id, self.si._stub)
        out, pos = [], 0
        while pos < capacity:
            try:
                r = self._vm(vm_id).QueryChangedDiskAreas(snapshot=snap, deviceKey=key, startOffset=pos, changeId=change_id)
            except Exception as e:  # noqa: BLE001 - (reset tracking, unknown id...: the caller reads everything)
                raise VMError(f"changed block tracking: {getattr(e, 'msg', None) or e}")
            out += [(a.start, a.length) for a in r.changedArea or []]
            nxt = r.startOffset + r.length
            if nxt <= pos:
                break
            pos = nxt
        return out

    # --- disks on datastores ---
    def copy_disk(self, src: str, dst: str, dc, thin: bool, adapter: str) -> None:
        """A standalone copy (a snapshot chain merged into one disk), thin or thick."""
        spec = self.vim.VirtualDiskManager.FileBackedVirtualDiskSpec(diskType="thin" if thin else "preallocated", adapterType=adapter)
        self._wait(self.content.virtualDiskManager.CopyVirtualDisk_Task(sourceName=src, sourceDatacenter=dc, destName=dst, destDatacenter=dc,
                                                                         destSpec=spec, force=False), "copying the disk")

    def delete_disk(self, name: str, dc) -> None:
        self._wait(self.content.virtualDiskManager.DeleteVirtualDisk_Task(name=name, datacenter=dc), "deleting a temporary disk")

    def move_disk(self, src: str, dst: str, dc) -> None:
        self._wait(self.content.virtualDiskManager.MoveVirtualDisk_Task(sourceName=src, sourceDatacenter=dc, destName=dst, destDatacenter=dc,
                                                                         force=False), "renaming the disk")

    # --- files on datastores (the /folder file service) ---
    def _url(self, ds_path: str, dc_path: str) -> str:
        m = re.match(r"^\[([^\]]+)\]\s*(.*)$", ds_path)
        if not m:
            raise VMError(f"not a datastore path: {ds_path}")
        host = f"[{self.host}]" if ":" in self.host else self.host
        return (f"https://{host}:{self.port}/folder/{urllib.parse.quote(m.group(2))}?"
                + urllib.parse.urlencode({"dcPath": dc_path, "dsName": m.group(1)}))

    def _cookie(self) -> str:
        return (self.si._stub.cookie or "").split(";")[0]

    def download(self, ds_path: str, dc_path: str, write) -> int:
        req = urllib.request.Request(self._url(ds_path, dc_path), headers={"Cookie": self._cookie(), "User-Agent": "Cairnstone-VMware-Backup"})
        n = 0
        try:
            with urllib.request.urlopen(req, context=self.ctx, timeout=300) as r:
                while True:
                    b = r.read(1 << 20)
                    if not b:
                        return n
                    write(b)
                    n += len(b)
        except urllib.error.HTTPError as e:
            raise VMError(f"reading {ds_path}: {e.code} {e.reason}")
        except (OSError, ssl.SSLError) as e:
            raise VMError(f"reading {ds_path}: {e}")

    def download_range(self, ds_path: str, dc_path: str, start: int, length: int) -> bytes:
        """Part of a file. VMError("no-range") if the server sends the whole file instead."""
        req = urllib.request.Request(self._url(ds_path, dc_path), headers={"Cookie": self._cookie(), "User-Agent": "Cairnstone-VMware-Backup",
                                                                            "Range": f"bytes={start}-{start + length - 1}"})
        try:
            with urllib.request.urlopen(req, context=self.ctx, timeout=300) as r:
                if r.status != 206:
                    raise VMError("no-range")
                data = r.read(length + 1)
        except urllib.error.HTTPError as e:
            raise VMError(f"reading {ds_path}: {e.code} {e.reason}")
        except (OSError, ssl.SSLError) as e:
            raise VMError(f"reading {ds_path}: {e}")
        if len(data) != length:
            raise VMError(f"reading {ds_path}: got {len(data)} bytes instead of {length}")
        return data

    def upload(self, ds_path: str, dc_path: str, size: int, blocks) -> None:
        req = urllib.request.Request(self._url(ds_path, dc_path), data=blocks, method="PUT",
                                     headers={"Cookie": self._cookie(), "Content-Length": str(size), "Content-Type": "application/octet-stream",
                                              "User-Agent": "Cairnstone-VMware-Backup"})
        try:
            with urllib.request.urlopen(req, context=self.ctx, timeout=300) as r:
                r.read()
        except urllib.error.HTTPError as e:
            raise VMError(f"writing {ds_path}: {e.code} {e.reason}")
        except (OSError, ssl.SSLError) as e:
            raise VMError(f"writing {ds_path}: {e}")

    def mkdir(self, ds_path: str, dc) -> None:
        try:
            self.content.fileManager.MakeDirectory(name=ds_path, datacenter=dc, createParentDirectories=False)
        except self.vim.fault.FileAlreadyExists:
            raise VMError(f"{ds_path} already exists on the datastore - choose another name")

    def register(self, vmx_path: str, name: str, dc, host_id: str | None) -> str:
        hosts = self._all(self.vim.HostSystem, ["name", "parent"])
        if not hosts:
            raise VMError("no hosts")
        host = next((o for o, _ in hosts if o._moId == host_id), hosts[0][0])
        pool = self._props(self._props(host, ["parent"])["parent"], ["resourcePool"])["resourcePool"]
        folder = self._props(dc, ["vmFolder"])["vmFolder"]
        return self._wait(folder.RegisterVM_Task(path=vmx_path, name=name, asTemplate=False, pool=pool, host=host), "registering the VM")._moId

    def attach_disk(self, vm_id: str, path: str) -> None:
        """Add an existing disk file to a VM, on a free slot of its first SCSI controller."""
        vim = self.vim
        devs = self._props(self._vm(vm_id), ["config.hardware.device"]).get("config.hardware.device") or []
        ctl = next((d for d in devs if isinstance(d, vim.vm.device.VirtualSCSIController)), None)
        if ctl is None:
            raise VMError("the VM has no SCSI controller to attach the disk to")
        used = {d.unitNumber for d in devs if getattr(d, "controllerKey", None) == ctl.key}
        unit = next((u for u in range(16) if u != 7 and u not in used), None)
        if unit is None:
            raise VMError("the VM's SCSI controller has no free slot")
        disk = vim.vm.device.VirtualDisk(controllerKey=ctl.key, unitNumber=unit, key=-101,
                                         backing=vim.vm.device.VirtualDisk.FlatVer2BackingInfo(fileName=path, diskMode="persistent"))
        spec = vim.vm.ConfigSpec(deviceChange=[vim.vm.device.VirtualDeviceSpec(operation="add", device=disk)])
        self._wait(self._vm(vm_id).ReconfigVM_Task(spec=spec), "attaching the disk")

    def power_on(self, vm_id: str) -> None:
        self._wait(self._vm(vm_id).PowerOnVM_Task(), "starting the VM")


def connect(c: dict | None = None) -> VSphere:
    c = c or config()
    if not (c["host"] and c["user"] and c["password"]):
        raise VMError("connect to your vCenter or ESXi host first (Settings)")
    return VSphere(c["host"], c["user"], c["password"], c["cert"], c["port"])


# ---------- the store: pieces (once each) + one manifest per backup ----------

def _work_store(share_root: str) -> Store:
    """The work folder for disk images: on the same volume as the shared folder (so pieces can be reflinked), but
    outside every shared folder and root-only - nobody else can plant links in it or read what's there."""
    top = os.path.dirname(share_root)
    if not DEV:
        mnt = subprocess.run(["findmnt", "-n", "-o", "TARGET", "--target", share_root], capture_output=True, text=True).stdout.strip()
        if not mnt or mnt == share_root or top in ("/", "") or not (top == mnt or top.startswith(mnt.rstrip("/") + "/")):
            raise VMError("the backups' shared folder must be a folder inside a volume (e.g. /volume1/Backups) - "
                          "the work folder for disk images goes next to it, outside the shared folder")
    fd = os.open(top, safepath.DIR_FLAGS)
    try:
        for part in (".cynthology-work", WORK):
            d = safepath.makedirs_at(fd, part, 0o700)
            try:
                if not DEV:
                    os.fchown(d, 0, 0)
                os.fchmod(d, 0o700)
            finally:
                os.close(d)
    finally:
        os.close(fd)
    return Store(top, WORK)


def _ds_split(ds_path: str) -> tuple[str, str]:
    m = re.match(r"^\[([^\]]+)\]\s*(.*)$", ds_path)
    return (m.group(1), m.group(2)) if m else ("", ds_path)


WORK = ".cynthology-work/vmware"


class Repo:
    def __init__(self, root: str, base: str, key: bytes | None = None, trusted: dict | None = None):
        """key: the master key of an encrypted folder (vmcrypt.py), when this NAS has it. trusted: this NAS's own copy
        of repo.json - what the folder's encryption state really is. The file in the shared folder is only a copy (for
        another NAS to unlock with the password): if it's gone or changed, it's written back from this NAS's copy, so
        nobody who can write to the shared folder can turn encryption off, change the "converted" state or the key."""
        from . import vmcrypt
        self.root = os.path.realpath(root)
        self.base = base
        self.store = Store(self.root, base)
        self.work = _work_store(self.root)
        for old in (".browse", ".restore", ".instant"):         # (1.12-1.13 kept them in the shared folder)
            self.store.remove(old)
        self._key = key
        try:
            on_disk = self.read_info()
        except VMError:
            on_disk = {}
        self.crypto, self.strict = None, False
        if key:                                                   # (this NAS knows the folder is encrypted)
            info = trusted if trusted and vmcrypt.matches(trusted, key) else None
            if info is None:                                       # (1.19: no copy kept yet - the file, if it's ours)
                if not (on_disk.get("encrypted") and vmcrypt.matches(on_disk, key)):
                    self.close()
                    raise VMError("the VMware backup folder's repo.json is missing or isn't this NAS's - refusing to use the "
                                  "folder (its backups are encrypted with this NAS's key)")
                info = on_disk
            info = vmcrypt.seal_info({k: v for k, v in info.items() if k != "mac"}, key)
            if on_disk != info:
                self.write_info(info, remember=False)              # (put back what someone changed or removed)
            self.info = info
            self.crypto = vmcrypt.Crypto(key)
            self.strict = bool(info.get("converted", True))       # (while existing backups are being encrypted: both kinds)
        else:
            self.info = on_disk
            if on_disk.get("encrypted"):
                self.close()
                raise VMError("the VMware backups are encrypted - unlock them with their password (VMware Backup > Settings)")

    def read_info(self) -> dict:
        raw = self.store.read("repo.json", 64 << 10)
        try:
            d = json.loads(raw) if raw else {}
        except ValueError:
            raise VMError("the VMware backup folder's repo.json is damaged")
        return d if isinstance(d, dict) else {}

    def write_info(self, d: dict, remember: bool = True) -> None:
        from . import vmcrypt
        if self._key and d.get("encrypted"):
            d = vmcrypt.seal_info({k: v for k, v in d.items() if k != "mac"}, self._key)
        data = json.dumps(d, indent=1).encode()
        self.store.write("repo.json", lambda w: (w(data), len(data))[1])
        self.info = d
        if remember and self._key:
            _remember_info(d)

    def work_path(self, rel: str) -> str:
        return os.path.join(self.work.root, WORK, rel)

    def close(self):
        self.store.close()
        self.work.close()

    def has(self, h: str) -> bool:
        try:
            fd = safepath.open_dir(self.root, os.path.join(self.root, self.base, "chunks", h[:2]))
        except Exception:  # noqa: BLE001 - (not there yet)
            return False
        try:
            return safepath.lstat_at(fd, h) is not None
        finally:
            os.close(fd)

    def put(self, data: bytes) -> tuple[str, int]:
        """-> (the piece's name, bytes newly stored)."""
        if data == ZERO[:len(data)]:
            return f"0:{len(data)}", 0
        h = self.crypto.name(data) if self.crypto else hashlib.sha256(data).hexdigest()
        if self.has(h):
            return h, 0
        blob = self.crypto.seal(f"piece:{h}", data) if self.crypto else data
        self.store.write(f"chunks/{h[:2]}/{h}", lambda w: (w(blob), len(blob))[1])
        return h, len(data)

    def put_raw(self, h: str, blob: bytes) -> int:
        """Store a piece as it came (an offsite copy's), after checking it. -> bytes newly stored."""
        self.check_blob(h, blob)
        if self.has(h):
            return 0
        self.store.write(f"chunks/{h[:2]}/{h}", lambda w: (w(blob), len(blob))[1])
        return len(blob)

    def check_blob(self, h: str, blob: bytes) -> bytes:
        """A piece file's content -> the data, if it's what its name says (else VMError)."""
        from . import vmcrypt
        if self.crypto and blob.startswith(vmcrypt.MAGIC):
            try:
                return self.crypto.open_piece(h, blob)
            except ValueError as e:
                raise VMError(f"damaged backup: piece {h[:12]}… {e}")
        if self.crypto and self.strict:
            raise VMError(f"damaged backup: piece {h[:12]}… isn't encrypted")
        if len(blob) > CHUNK or hashlib.sha256(blob).hexdigest() != h:
            raise VMError(f"damaged backup: piece {h[:12]}… doesn't match its checksum")
        return blob

    def get(self, h: str) -> bytes:
        if h.startswith("0:"):
            if not re.fullmatch(r"0:\d{1,8}", h) or int(h[2:]) > CHUNK:
                raise VMError("damaged backup (bad piece name)")
            return bytes(int(h[2:]))
        if not re.fullmatch(r"[0-9a-f]{64}", h):
            raise VMError("damaged backup (bad piece name)")
        from . import vmcrypt
        fd = safepath.open_file(self.root, os.path.join(self.root, self.base, "chunks", h[:2], h), os.O_RDONLY | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as f:
            st = os.fstat(fd)
            limit = CHUNK + (vmcrypt.OVERHEAD if self.crypto else 0)
            if not stat.S_ISREG(st.st_mode) or st.st_size > limit:
                raise VMError(f"damaged backup: piece {h[:12]}… isn't a piece")
            blob = f.read(limit)
        return self.check_blob(h, blob)

    def blocks(self, chunks: list[str]):
        for h in chunks:
            yield self.get(h)

    # --- manifests ---
    def vm_dir(self, uuid: str) -> str:
        return f"vms/{safe_name(uuid)}"

    def save_manifest(self, uuid: str, ver: str, m: dict) -> None:
        data = self.crypto.seal_manifest(uuid, ver, m) if self.crypto else json.dumps(m, indent=1).encode()
        self.store.write(f"{self.vm_dir(uuid)}/{ver}/manifest.json", lambda w: (w(data), len(data))[1])

    def _listdir(self, rel: str) -> list[str]:
        try:
            fd = safepath.open_dir(self.root, os.path.join(self.root, self.base, *[p for p in rel.split("/") if p]))
        except Exception:  # noqa: BLE001
            return []
        try:
            return sorted(n for n in safepath.listdir_now(fd) if not n.startswith("."))
        finally:
            os.close(fd)

    def manifest_blob(self, uuid: str, ver: str) -> bytes | None:
        if not re.fullmatch(r"\d{8}-\d{6}", ver or ""):
            return None
        try:
            fd = safepath.open_file(self.root, os.path.join(self.root, self.base, self.vm_dir(uuid), ver, "manifest.json"),
                                    os.O_RDONLY | os.O_NONBLOCK)
        except Exception:  # noqa: BLE001
            return None
        with os.fdopen(fd, "rb") as f:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                return None
            return f.read(64 << 20)

    def manifest(self, uuid: str, ver: str) -> dict | None:
        blob = self.manifest_blob(uuid, ver)
        return None if blob is None else self.parse_manifest(uuid, ver, blob)

    def parse_manifest(self, uuid: str, ver: str, blob: bytes) -> dict | None:
        from . import vmcrypt
        try:
            if blob.startswith(vmcrypt.MAGIC):
                if not self.crypto:
                    return None
                m = self.crypto.open_manifest(uuid, ver, blob)
            elif self.crypto and self.strict:
                return None                              # (an encrypted folder takes only encrypted manifests)
            else:
                m = json.loads(blob)
        except ValueError:
            return None
        return m if isinstance(m, dict) else None

    def backups(self) -> dict[str, list[tuple[str, dict]]]:
        """uuid -> [(version, manifest)], oldest first; unfinished backups left out."""
        out = {}
        for u in self._listdir("vms"):
            vers = [(v, m) for v in self._listdir(f"vms/{u}") if (m := self.manifest(u, v))]
            if vers:
                out[vers[0][1].get("uuid", u)] = vers
        return out

    def forget(self, uuid: str, ver: str) -> None:
        self.store.remove(f"{self.vm_dir(uuid)}/{ver}")

    def gc(self) -> tuple[int, int]:
        """Remove pieces no finished backup uses, and unfinished backups. -> (pieces removed, bytes freed)."""
        from . import vmcrypt
        used = set()
        for u in self._listdir("vms"):
            for v in self._listdir(f"vms/{u}"):
                m = self.manifest(u, v)
                if m is None:
                    blob = self.manifest_blob(u, v) or b""
                    if blob.startswith(vmcrypt.MAGIC) or (blob and not self.crypto):
                        # (a manifest that's there but can't be read with what this NAS has - never a reason to delete
                        #  anything: the whole clean-up stops)
                        raise VMError(f"clean-up stopped: the backup {u} {v} can't be read here (encrypted, or damaged)")
                    self.store.remove(f"vms/{u}/{v}")            # (a backup that never finished)
                    continue
                for f in m.get("files", []):
                    used.update(f.get("chunks", []))
        n = freed = 0
        for d in self._listdir("chunks"):
            if not re.fullmatch(r"[0-9a-f]{2}", d):
                continue
            for h in self._listdir(f"chunks/{d}"):
                if h not in used:
                    try:
                        fd = safepath.open_dir(self.root, os.path.join(self.root, self.base, "chunks", d))
                        try:
                            st = safepath.lstat_at(fd, h)
                            freed += st.st_size if st else 0
                            safepath.remove_at(fd, h)
                        finally:
                            os.close(fd)
                        n += 1
                    except Exception:  # noqa: BLE001
                        pass
        return n, freed


# ---------- backing up ----------

FULL_DAYS = 30            # (with changed block tracking: still read everything once a month)


class Backup:
    """One job's run. With parallel > 1, several VMs at once - each worker with its own vSphere connection (connect),
    all writing pieces into the same store (the same piece written twice ends up the same file)."""

    def __init__(self, vs, repo: Repo, cfg: dict, log=print, connect_fn=None):
        self.vs, self.repo, self.cfg, self.log = vs, repo, cfg, log
        self.connect_fn = connect_fn
        self.stats = {"vms": 0, "ok": 0, "read": 0, "stored": 0, "errors": []}
        self._shown = 0.0
        self.now = {}
        self.ranges_ok = True
        self._lock = threading.Lock()
        self._local = threading.local()

    @property
    def vs(self):
        return getattr(self._local, "vs", None) or self._vs

    @vs.setter
    def vs(self, v):
        self._vs = v

    def progress(self, force=False, **kw):
        with self._lock:
            name = kw.get("vm") or getattr(self._local, "vm", None)
            if name:
                self._local.vm = name
                cur = self.now.setdefault("running", {}).setdefault(name, {})
                cur.update({k: v for k, v in kw.items() if k not in ("vm", "index", "of")})
            self.now.update({k: v for k, v in kw.items() if k in ("index", "of", "vm")})
            if force or time.monotonic() - self._shown > 3:
                self._shown = time.monotonic()
                _write_status(progress={**self.now, "read": self.stats["read"], "stored": self.stats["stored"]})

    def _done_vm(self, name: str) -> None:
        with self._lock:
            self.now.get("running", {}).pop(name, None)

    def _count(self, key: str, n: int) -> None:
        with self._lock:
            self.stats[key] += n

    def _put(self, piece: bytes) -> str:
        h, new = self.repo.put(piece)
        self._count("stored", new)
        return h

    def file(self, ds_path: str, dc_path: str, label: str) -> dict:
        chunks, buf, size = [], bytearray(), 0

        def flush(final=False):
            nonlocal buf
            while len(buf) >= CHUNK or (final and buf):
                piece, buf = bytes(buf[:CHUNK]), buf[CHUNK:]
                chunks.append(self._put(piece))

        def write(b):
            nonlocal size
            buf.extend(b)
            size += len(b)
            self._count("read", len(b))
            if len(buf) >= CHUNK:
                flush()
                self.progress(file=label, file_done=size)
        self.vs.download(ds_path, dc_path, write)
        flush(final=True)
        return {"name": _ds_split(ds_path)[1].rsplit("/", 1)[-1], "path": ds_path, "size": size, "chunks": chunks}

    def changed(self, path: str, dc_path: str, prev: dict, areas: list[tuple[int, int]], label: str) -> dict:
        """The disk file from the previous backup's pieces, with the pieces that hold changed blocks read again."""
        size = prev["size"]
        chunks = list(prev["chunks"])
        idx = sorted({i for st, ln in areas if ln > 0 for i in range(st // CHUNK, min((st + ln - 1) // CHUNK, len(chunks) - 1) + 1)})
        runs, i = [], 0
        while i < len(idx):                                   # (neighbouring pieces in one request, up to 256 MiB)
            j = i
            while j + 1 < len(idx) and idx[j + 1] == idx[j] + 1 and j + 1 - i < 64:
                j += 1
            runs.append((idx[i], idx[j]))
            i = j + 1
        done = 0
        for first, last in runs:
            start, end = first * CHUNK, min((last + 1) * CHUNK, size)
            data = self.vs.download_range(path, dc_path, start, end - start)
            self._count("read", len(data))
            for k in range(first, last + 1):
                chunks[k] = self._put(data[(k - first) * CHUNK:(k - first + 1) * CHUNK])
            done += len(data)
            self.progress(file=label, file_done=done)
        return {"name": prev["name"], "path": path, "size": size, "chunks": chunks}

    def _previous(self, uuid: str) -> dict | None:
        vers = self.repo.backups().get(uuid) or []
        return _v2(vers[-1][1]) if vers else None

    def vm(self, v: dict) -> None:
        vid, name = v["id"], v["name"]
        for s in self.vs.our_snapshots(vid):            # (left behind by an interrupted backup)
            self.log(f"{name}: removing a snapshot an earlier backup left behind")
            self.vs.remove_snapshot(s)
        own = [s for s in self.vs.snapshot_names(vid) if s not in OLD_SNAP_NAMES]
        cbt = was_on = False
        if self.cfg.get("cbt", True):
            try:
                was_on = self.vs.enable_cbt(vid)
                cbt = True                   # (on from this snapshot: its change ids are the starting point for the next backup)
                if not was_on:
                    self.log(f"{name}: changed block tracking turned on - from the next backup only changes are read")
            except VMError as e:
                self.log(f"{name}: couldn't turn on changed block tracking ({e}) - every backup reads the whole disks")
        quiesced = False
        if self.cfg["quiesce"] and v.get("tools") and v.get("power") == "poweredOn":
            try:
                snap = self.vs.snapshot(vid, True)
                quiesced = True
            except VMError as e:
                self.log(f"{name}: an application-consistent snapshot failed ({e}) - taking a crash-consistent one")
                snap = self.vs.snapshot(vid, False)
        else:
            snap = self.vs.snapshot(vid, False)
        prev = self._previous(v["uuid"]) if was_on else None
        prev_files = {f["path"]: f for f in (prev or {}).get("files", [])}
        prev_disks = {d.get("key"): d for d in (prev or {}).get("disks", [])}
        now = int(time.time())
        try:
            lay = self.vs.layout(vid)
            _, dc_path = self.vs.vm_datacenter(vid)
            ids = self.vs.change_ids(snap) if cbt else {}
            files, disks, incr = [], [], []
            for p in [lay["vmx"], *lay["extra"]]:
                self.progress(True, vm=name, file=p.rsplit("/", 1)[-1], file_done=0)
                files.append({**self.file(p, dc_path, p), "kind": "config" if p == lay["vmx"] else "extra"})
            for d in lay["disks"]:
                if any(not link["extents"] for link in d["chain"]):
                    raise VMError(f"{d['label']}: this kind of disk (vSAN / vVols) can't be read over the network yet")
                self.progress(True, vm=name, file=d["label"], file_done=0, file_size=d["capacity"])
                pd = prev_disks.get(d["key"])
                full_time = now
                areas = None
                single = len(d["chain"]) == 1 and len(d["chain"][0]["extents"]) == 1
                ext = d["chain"][0]["extents"][0] if single else None
                if (cbt and single and pd and pd.get("change_id") and ids.get(d["key"]) and pd.get("capacity") == d["capacity"]
                        and len(pd.get("chain", [])) == 1 and pd["chain"][0]["extents"] == [ext] and ext in prev_files
                        and now - pd.get("full_time", 0) < FULL_DAYS * 86400 and self.ranges_ok):
                    try:
                        areas = self.vs.changed_areas(vid, snap, d["key"], pd["change_id"], d["capacity"])
                    except VMError as e:
                        self.log(f"{name}: {d['label']}: {e} - reading the whole disk")
                for link in d["chain"]:
                    files.append({**self.file(link["descriptor"], dc_path, d["label"]), "kind": "descriptor", "disk": d["label"]})
                    for e in link["extents"]:
                        f = None
                        if areas is not None and e == ext:
                            try:
                                f = self.changed(e, dc_path, prev_files[e], areas, d["label"])
                                full_time = pd.get("full_time", now)
                                incr.append(d["label"])
                            except VMError as err:
                                if str(err) == "no-range":
                                    self.ranges_ok = False
                                    self.log("the host doesn't serve parts of files - every backup reads the whole disks")
                                else:
                                    self.log(f"{name}: {d['label']}: {err} - reading the whole disk")
                        f = f or self.file(e, dc_path, d["label"])
                        files.append({**f, "kind": "extent", "disk": d["label"]})
                disks.append({"key": d["key"], "label": d["label"], "capacity": d["capacity"], "chain": d["chain"], "current": d["current"],
                              "change_id": ids.get(d["key"]), "full_time": full_time, "incremental": areas is not None and d["label"] in incr})
        finally:
            try:
                self.vs.remove_snapshot(snap)
            except VMError as e:
                self.log(f"{name}: removing the backup snapshot failed: {e} - it is retried with the next backup")
        stamp = datetime.datetime.now(datetime.timezone.utc)
        ver = stamp.strftime("%Y%m%d-%H%M%S")
        while self.repo.manifest(v["uuid"], ver):                 # (two backups within a second: never overwrite one)
            stamp += datetime.timedelta(seconds=1)
            ver = stamp.strftime("%Y%m%d-%H%M%S")
        self.repo.save_manifest(v["uuid"], ver, {
            "version": 2, "vm": name, "uuid": v["uuid"], "id": vid, "time": now, "quiesced": quiesced,
            "power": v.get("power"), "cpu": v.get("cpu"), "memory_mb": v.get("memory_mb"), "guest": v.get("guest"),
            "vmx": lay["vmx"], "disks": disks, "files": files, "source": self.cfg["host"], "snapshots": own,
            "incremental": bool(incr)})
        size = sum(f["size"] for f in files)
        how = "only changes read" if incr else "read in full"
        self.log(f"{name}: backed up ({_fmt(size)}, {how}, {'application-consistent' if quiesced else 'crash-consistent'}"
                 + (f", with its {len(own)} snapshot(s) as they are" if own else "") + ")")

    def all(self) -> dict:
        from concurrent.futures import ThreadPoolExecutor
        wanted = set(self.cfg["vms"])
        vms = [v for v in self.vs.vms() if v["id"] in wanted]
        missing = wanted - {v["id"] for v in vms}
        for vid in missing:
            msg = f"{self.cfg['names'].get(vid, vid)}: not found on {self.cfg['host']} any more"
            self.log(msg)
            self.stats["errors"].append(msg)
        self.stats["vms"] = len(vms)
        workers = max(1, min(int(self.cfg.get("parallel", 1)), 8, len(vms) or 1))
        counter = iter(range(1, len(vms) + 1))

        _, busy = in_use()

        def one(v):
            if v["id"] in busy:
                msg = f"{v['name']}: skipped - it's being restored right now (backed up next time)"
                self.log(msg)
                with self._lock:
                    self.stats["errors"].append(msg)
                self._done_vm(v["name"])
                return
            own = None
            if workers > 1 and self.connect_fn:
                own = self._local.vs = self.connect_fn()           # (each worker: its own vSphere session)
            try:
                with self._lock:
                    n = next(counter)
                self.progress(True, vm=v["name"], index=n, of=len(vms), file="", file_done=0, file_size=0)
                self.vm(v)
                self._count("ok", 1)
            except VMError as e:
                self.log(f"{v['name']}: {e}")
                with self._lock:
                    self.stats["errors"].append(f"{v['name']}: {e}")
            finally:
                self._done_vm(v["name"])
                if own is not None:
                    own.close()
                    self._local.vs = None
        if workers == 1:
            for v in vms:
                one(v)
        else:
            with ThreadPoolExecutor(max_workers=workers) as ex:
                list(ex.map(one, vms))
        self.prune()
        return self.stats

    def prune(self) -> None:
        """The keep rules of the job each VM is in (VMs in no job any more keep what they have)."""
        jobs = {vid: j for j in config()["jobs"] for vid in j["vms"]}
        jobs.update({vid: self.cfg for vid in self.cfg.get("vms", [])})
        for uuid, vers in self.repo.backups().items():
            job = jobs.get(vers[-1][1].get("id"))
            if job is None:
                continue
            keep = retain([m.get("time", 0) for _, m in vers], job)
            pinned, _ = in_use()
            for i, (ver, _) in enumerate(vers):
                if i not in keep:
                    if time.time() - (vers[i][1].get("brought_back") or 0) < 14 * 86400:
                        continue                         # (brought back from an offsite copy: kept 14 days, or until deleted)
                    if (uuid, ver) in pinned:
                        self.log(f"{vers[i][1].get('vm', uuid)} {ver}: kept for now - it's being restored or used (removed next time)")
                        continue
                    self.repo.forget(uuid, ver)
        from . import vmoffsite
        with vmoffsite.gc_allowed() as ok:
            if not ok:
                self.log("clean-up of unused pieces postponed - an offsite copy is reading the folder (done next time)")
                return
            n, freed = self.repo.gc()
        if n:
            self.log(f"clean-up: {n} piece(s) no longer needed, {_fmt(freed)} freed")


def _v2(m: dict) -> dict:
    """A backup's manifest in the current form (backups made by 1.10 had one file set per disk, no chains)."""
    if m.get("version", 1) >= 2:
        return m
    disks = []
    for d in m.get("disks", []):
        ext = [f["path"] for f in m["files"] if f["kind"] == "extent" and f.get("disk") == d["label"]]
        disks.append({"key": None, "label": d["label"], "capacity": d.get("capacity", 0),
                      "chain": [{"descriptor": d["descriptor"], "extents": ext}], "current": d["current"]})
    return {**m, "version": 2, "disks": disks}


def _fmt(n: float) -> str:
    for u in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or u == "TB":
            return f"{n:.0f} {u}" if u == "B" else f"{n:.1f} {u}"
        n /= 1024
    return str(n)


# ---------- restoring ----------

_VMX_DROP = re.compile(r"^(uuid\.bios|uuid\.location|vc\.uuid|sched\.swap\.derivedName|ethernet\d+\.generatedAddress(Offset)?|"
                       r"migrate\.hostLog|checkpoint\.vmState|ctkEnabled|scsi\d+:\d+\.ctkEnabled|sata\d+:\d+\.ctkEnabled|nvme\d+:\d+\.ctkEnabled)\s*=", re.I)


_VMX_IDENTITY = re.compile(r"^(uuid\.bios|uuid\.location|vc\.uuid|ethernet\d+\.generatedAddress(Offset)?)\s*=", re.I)


def rewrite_vmx(vmx: str, name: str, disk_names: dict[str, str], keep_identity: bool = False) -> str:
    """The VM's settings for the copy: its new name, its disks (the restored ones, in its own folder), and a new
    identity (BIOS UUID, MAC addresses: the original may still be running) - or, replacing the original, its own
    identity kept. Changed block tracking starts afresh."""
    out = []
    for line in vmx.splitlines():
        if _VMX_DROP.match(line.strip()) and not (keep_identity and _VMX_IDENTITY.match(line.strip())):
            continue
        m = re.match(r'^(\s*displayName\s*=\s*)"', line)
        if m:
            out.append(f'displayName = "{name}"')
            continue
        m = re.match(r'^(\s*[\w:.]+\.fileName\s*=\s*)"(.*)"\s*$', line)
        if m and m.group(2).lower().endswith(".vmdk"):
            base = m.group(2).replace("\\", "/").rsplit("/", 1)[-1]
            out.append(f'{m.group(1)}"{disk_names.get(base, base)}"')
            continue
        out.append(line)
    out.append(f'uuid.action = "{"keep" if keep_identity else "create"}"')
    return "\n".join(out) + "\n"


def rewrite_descriptor(text: str, extents: dict[str, str], parent: str | None = None) -> str:
    def sub(m):
        return f'{m.group(1)}"{extents.get(m.group(2), m.group(2))}"'
    text = re.sub(r'^(\s*(?:RW|RDONLY|NOACCESS)\s+\d+\s+\S+\s+)"([^"]+)"', sub, text, flags=re.M)
    text = re.sub(r'^\s*changeTrackPath\s*=.*\n?', "", text, flags=re.M)                 # (tracking starts afresh)
    if parent is not None:
        text = re.sub(r'^(\s*parentFileNameHint\s*=\s*)"[^"]*"', lambda m: f'{m.group(1)}"{parent}"', text, flags=re.M)
    return text


def _descriptor_info(text: str) -> tuple[bool, str]:
    thin = bool(re.search(r'^\s*ddb\.thinProvisioned\s*=\s*"1"', text, re.M))
    a = (re.search(r'^\s*ddb\.adapterType\s*=\s*"([^"]+)"', text, re.M) or [None, ""])[1].lower()
    return thin, {"buslogic": "busLogic", "ide": "ide"}.get(a, "lsiLogic")


class _Names:
    def __init__(self):
        self.used = set()

    def take(self, n: str, disk: bool = False) -> str:
        """disk: a final disk name - its copy's -flat.vmdk is reserved too."""
        n = safe_name(n)
        stem, ext, i = n, "", 2
        if "." in n:
            stem, ext = n.rsplit(".", 1)
            ext = "." + ext
        while n.lower() in self.used or (disk and n[:-5].lower() + "-flat.vmdk" in self.used):
            n, i = f"{stem}_{i}{ext}", i + 1
        self.used.add(n.lower())
        if disk:
            self.used.add(n[:-5].lower() + "-flat.vmdk")       # (what a copy of this disk will be called)
        return n


def plan_restore(m: dict) -> dict:
    """Where each backed-up file goes in the new VM's folder. A disk with a chain (the VM's own snapshots) is
    uploaded under temporary names and merged into one disk on the datastore."""
    m = _v2(m)
    names = _Names()
    by_path = {f["path"]: f for f in m["files"]}
    out = {"files": {}, "disks": []}
    for f in m["files"]:
        if f["kind"] in ("config", "extra"):
            out["files"][f["path"]] = names.take(f["name"])
    for n, d in enumerate(m["disks"]):
        base = d["chain"][0]["descriptor"].rsplit("/", 1)[-1]
        final = names.take(base, disk=True)
        chained = len(d["chain"]) > 1
        links = []
        for i, link in enumerate(d["chain"]):
            dn = by_path[link["descriptor"]]["name"]
            desc = names.take(f"cyntmp{n}-{i}-{dn}") if chained else final
            ext = {}
            for e in link["extents"]:
                en = by_path[e]["name"]
                ext[en] = names.take(f"cyntmp{n}-{i}-{en}") if chained else (final[:-5] + "-flat.vmdk" if len(link["extents"]) == 1 and en.endswith("-flat.vmdk") else names.take(en))
            links.append({"descriptor": link["descriptor"], "name": desc, "extents": ext})
        out["disks"].append({"label": d["label"], "final": final, "links": links, "current": d["current"].rsplit("/", 1)[-1], "chained": chained})
    return out


def _counting(blocks, start: int, total: int, vm: str, fname: str):
    """Pass the pieces on, showing how far the upload is (every few seconds - not only when a whole disk is done)."""
    sent, shown = start, 0.0
    for b in blocks:
        yield b
        sent += len(b)
        if time.monotonic() - shown > 3:
            shown = time.monotonic()
            _write_status(restore_progress={"vm": vm, "done": sent, "total": total, "file": fname, "step": f"uploading {fname}"})


def _step(vm: str, what: str):
    """Progress of one restore step for the page ("what", done/total; total 0 = no measure), every few seconds."""
    shown = [0.0]
    _write_status(restore_progress={"vm": vm, "step": what, "done": 0, "total": 0})

    def cb(done: int, total: int):
        if time.monotonic() - shown[0] > 2 or (total and done >= total):
            shown[0] = time.monotonic()
            _write_status(restore_progress={"vm": vm, "step": what, "done": done, "total": total})
    return cb


def _flatten_here(vs) -> bool:
    """Merge snapshot chains on the NAS (qemu-img) - vCenter's own merge keeps VMFS6's SE-sparse format ("Flex-SE")."""
    return not DEV and not getattr(vs, "no_local_merge", False)      # (SE-sparse is merged by our own code; other kinds need qemu-img)


def flat_descriptor(text: str, size: int, flat: str) -> str:
    """The base disk's descriptor for a standalone disk: one flat extent of the merged size, no parent."""
    out, put = [], False
    for line in text.splitlines():
        t = line.strip()
        if re.match(r"^(RW|RDONLY|NOACCESS)\s+\d+\s+", t):
            if not put:
                out.append(f'RW {size // 512} VMFS "{flat}"')
                put = True
            continue
        if re.match(r"^parentFileNameHint\s*=", t) or re.match(r"^changeTrackPath\s*=", t):
            continue
        if re.match(r"^parentCID\s*=", t):
            out.append("parentCID=ffffffff")
            continue
        if re.match(r"^createType\s*=", t):
            out.append('createType="vmfs"')
            continue
        out.append(line)
    if not put:
        out.append(f'RW {size // 512} VMFS "{flat}"')
    return "\n".join(out) + "\n"


def _restore_flattened(vs, repo, m, md, d, folder, dc, dc_path, vmname, log) -> str | None:
    """Upload a snapshot chain as one plain disk (merged here), thin if the original was. -> its file name, or None
    if merging failed (the caller then lets vCenter merge it)."""
    import secrets as _s

    from . import vmbrowse
    rel = f"restore/{_s.token_hex(6)}.img"
    try:
        img = vmbrowse.flatten(repo, m, md, rel, log, verify=True, step=lambda what: _step(vmname, f"{d['label']}: {what}"))
    except (RuntimeError, OSError, subprocess.TimeoutExpired) as e:
        log(f"{d['label']}: merging the snapshot files here failed ({e}) - vCenter merges them")
        repo.work.remove(rel)
        return None
    try:
        by_path = {f["path"]: f for f in m["files"]}
        base_desc = b"".join(repo.blocks(by_path[md["chain"][0]["descriptor"]]["chunks"])).decode("utf-8", "replace")
        thin, adapter = _descriptor_info(base_desc)
        size = os.path.getsize(img)
        final = d["final"]
        flat = final[:-5] + "-flat.vmdk"
        log(f"uploading {d['label']} merged ({_fmt(size)})")

        def blocks():
            with open(img, "rb") as f:
                while True:
                    b = f.read(CHUNK)
                    if not b:
                        return
                    yield b
        vs.upload(f"{folder}/{flat}", dc_path, size, _counting(blocks(), 0, size, vmname, f"{d['label']} (merged)"))
        text = flat_descriptor(base_desc, size, flat).encode()
        vs.upload(f"{folder}/{final}", dc_path, len(text), [text])
    finally:
        repo.work.remove(rel)
    if thin:
        tmp = f"{folder}/{final[:-5]}-cynthin.vmdk"
        try:
            vs.copy_disk(f"{folder}/{final}", tmp, dc, True, adapter)
            vs.delete_disk(f"{folder}/{final}", dc)
            vs.move_disk(tmp, f"{folder}/{final}", dc)
            log(f"{d['label']}: snapshots merged into one thin disk")
        except VMError as e:
            log(f"{d['label']}: snapshots merged; kept thick - making it thin failed ({e})")
    else:
        log(f"{d['label']}: snapshots merged into one disk")
    return final


def restore(vs, repo: Repo, m: dict, name: str, datastore: str, host_id: str | None, power_on: bool, log=print,
            keep_identity: bool = False, folder_name: str | None = None) -> str:
    m = _v2(m)
    plan = plan_restore(m)
    by_path = {f["path"]: f for f in m["files"]}
    dc, dc_path = vs.datastore_datacenter(datastore)
    folder = f"[{datastore}] {safe_name(folder_name or name)}"
    vs.mkdir(folder, dc)
    total = sum(f["size"] for f in m["files"])
    done = 0

    def put(f: dict, target: str, text: str | None = None):
        nonlocal done
        if text is not None:
            data = text.encode()
            vs.upload(f"{folder}/{target}", dc_path, len(data), [data])
        else:
            log(f"uploading {f['name']} ({_fmt(f['size'])})")
            vs.upload(f"{folder}/{target}", dc_path, f["size"], _counting(repo.blocks(f["chunks"]), done, total, name, f["name"]))
        done += f["size"]
        _write_status(restore_progress={"vm": name, "done": done, "total": total, "file": f["name"], "step": f"uploading {f['name']}"})

    def text_of(f):
        return b"".join(repo.blocks(f["chunks"])).decode("utf-8", "replace")

    for f in m["files"]:
        if f["kind"] == "extra":
            put(f, plan["files"][f["path"]])
    disk_names = {}
    for di, d in enumerate(plan["disks"]):
        md = m["disks"][di]
        if d["chained"] and _flatten_here(vs):
            use = _restore_flattened(vs, repo, m, md, d, folder, dc, dc_path, name, log)
            if use:
                disk_names[d["current"]] = use
                disk_names[d["links"][0]["descriptor"].rsplit("/", 1)[-1]] = use
                done += sum(by_path[e]["size"] for link in md["chain"] for e in link["extents"])
                continue
        parent = None
        thin, adapter = False, "lsiLogic"
        for i, link in enumerate(d["links"]):
            df = by_path[link["descriptor"]]
            text = text_of(df)
            if i == 0:
                thin, adapter = _descriptor_info(text)
            for e in md["chain"][i]["extents"]:
                put(by_path[e], link["extents"][by_path[e]["name"]])
            put(df, link["name"], rewrite_descriptor(text, link["extents"], parent if i else None))
            parent = link["name"]
        top = f"{folder}/{d['links'][-1]['name']}"
        final = f"{folder}/{d['final']}"
        use = d["final"]
        if d["chained"]:
            try:                                                # (merge the VM's snapshots into one disk)
                vs.copy_disk(top, final, dc, thin, adapter)
                for link in reversed(d["links"]):
                    vs.delete_disk(f"{folder}/{link['name']}", dc)
                log(f"{d['label']}: snapshots merged into one {'thin' if thin else 'thick'} disk")
            except VMError as e:
                use = d["links"][-1]["name"]
                log(f"{d['label']}: couldn't merge the disk's snapshot files ({e}) - the VM uses them as they are; consolidate it in vCenter")
        elif thin:
            tmp = f"{folder}/{d['final'][:-5]}-cynthin.vmdk"
            try:                                                # (an upload writes every byte: make it thin again)
                vs.copy_disk(final, tmp, dc, True, adapter)
                vs.delete_disk(final, dc)
                vs.move_disk(tmp, final, dc)
                log(f"{d['label']}: thin again")
            except VMError as e:
                log(f"{d['label']}: kept thick - making it thin failed ({e})")
        disk_names[d["current"]] = use
        disk_names[d["links"][0]["descriptor"].rsplit("/", 1)[-1]] = use
    cfg = next(f for f in m["files"] if f["kind"] == "config")
    put(cfg, plan["files"][cfg["path"]], rewrite_vmx(text_of(cfg), name, disk_names, keep_identity))
    vmx_new = f"{folder}/{plan['files'][m['vmx']]}"
    vid = vs.register(vmx_new, name, dc, host_id)
    log(f"registered as {name}")
    if power_on:
        vs.power_on(vid)
    return vid


# ---------- runs ----------

def _write_status(**v) -> dict:
    """Merge into status.json - under a lock, as a backup and a restore may run (and write) at the same time."""
    import fcntl
    os.makedirs(DIR, mode=0o700, exist_ok=True)
    with open(STATUS + ".lock", "a") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        try:
            with open(STATUS) as f:
                st = json.load(f)
        except (OSError, ValueError):
            st = {}
        st.update(v)
        tmp = f"{STATUS}.{os.getpid()}.tmp"
        with open(tmp, "w") as f:
            json.dump(st, f)
        os.replace(tmp, STATUS)
    return st


def in_use() -> tuple[set, set]:
    """What a backup mustn't touch right now: versions being read ((uuid, version) - a restore, an instant
    recovery or a browse session using them) and VMs being changed by a restore (their vSphere ids)."""
    versions, vms = set(), set()
    r = read_status().get("restore_busy")
    if r and (DEV or _active(RUNIT)):
        versions.add((r.get("uuid"), r.get("version")))
        vms.update(r.get("vm_ids") or [])
    try:
        from . import instant
        for x in instant.sessions():
            if x.get("state") not in ("moved", "failed"):
                versions.add((x.get("uuid"), x.get("version")))
    except Exception:  # noqa: BLE001
        pass
    try:
        from . import vmbrowse
        b = vmbrowse.state()
        if b:
            versions.add((b.get("uuid"), b.get("version")))
    except Exception:  # noqa: BLE001
        pass
    return versions, vms


def _job_status(job_id: str, **v) -> None:
    jobs = read_status().get("jobs") or {}
    jobs[job_id] = {**jobs.get(job_id, {}), **v}
    _write_status(jobs=jobs)


def read_status() -> dict:
    try:
        with open(STATUS) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def backup_root(cfg: dict) -> str:
    s = next((x for x in shares_mod.load() if x["name"] == cfg["share"]), None)
    if not s:
        raise VMError(f"the shared folder '{cfg['share']}' doesn't exist")
    if s.get("encrypted") and not shares_mod.unlocked(s):
        raise VMError(f"the shared folder '{cfg['share']}' is locked")
    return s["path"]


def _base(cfg: dict) -> str:
    return "/".join(safe_name(p) for p in cfg["folder"].split("/") if p) or "VMware"


def open_repo(cfg: dict | None = None) -> Repo:
    import base64
    cfg = cfg or config()
    key = base64.b64decode(cfg["repo_key"]) if cfg.get("repo_key") else None
    return Repo(backup_root(cfg), _base(cfg), key, cfg.get("repo_info") or None)


def _remember_info(info: dict) -> None:
    """This NAS's own copy of repo.json (see Repo)."""
    with _lock:
        c = config()
        c["repo_info"] = info
        _save_config(c)


def _logger(lf, extra=None):
    def say(msg):
        line = f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}"
        print(line, file=lf, flush=True)
        if extra:
            extra(line)
    return say


def run_backup(vs=None, log=None, job_id: str | None = None) -> dict:
    full = config()
    jobs = [j for j in full["jobs"] if job_id in (None, j["id"])]
    if not jobs:
        return _write_status(state="failed", error="no such backup job", finished=int(time.time()))
    cfg = job_cfg(full, jobs[0])
    os.makedirs(DIR, mode=0o700, exist_ok=True)
    with open(LOG, "w") as lf:
        say = _logger(lf, log)
        _write_status(state="running", job=cfg["id"], job_name=cfg["name"], started=int(time.time()), finished=None, error="",
                      progress={"vm": "", "file": "connecting"})
        _job_status(cfg["id"], state="running", started=int(time.time()))
        repo = None
        own = vs is None
        try:
            if not DEV:
                from . import vmbrowse
                vmbrowse.close()             # (an open disk is closed: the clean-up may remove its pieces)
            repo = open_repo(cfg)
            vs = vs or connect(cfg)
            say(f"job {cfg['name']}: {len(cfg['vms'])} VM(s), {max(1, cfg.get('parallel', 1))} at a time")
            st = Backup(vs, repo, cfg, say, connect_fn=None if own is False else (lambda: connect(cfg))).all()
            state = "partial" if st["errors"] else "ok"
            say(f"done: {st['ok']} of {st['vms']} VM(s), {_fmt(st['read'])} read, {_fmt(st['stored'])} new on the NAS")
            summary = {k: st[k] for k in ("vms", "ok", "read", "stored")}
            _job_status(cfg["id"], state=state, finished=int(time.time()), summary=summary, error="; ".join(st["errors"])[:2000],
                        **({"last_ok": int(time.time())} if state == "ok" else {}))
            return _write_status(state=state, finished=int(time.time()), progress=None,
                                 last_ok=int(time.time()) if state == "ok" else read_status().get("last_ok"),
                                 summary=summary, error="; ".join(st["errors"])[:2000])
        except (VMError, OSError, HTTPException) as e:
            msg = getattr(e, "detail", None) or str(e)
            say(f"failed: {msg}")
            _job_status(cfg["id"], state="failed", finished=int(time.time()), error=str(msg)[:2000])
            return _write_status(state="failed", finished=int(time.time()), error=str(msg)[:2000], progress=None)
        finally:
            if repo:
                repo.close()
            if own and vs:
                vs.close()


def restore_disk(vs, repo: Repo, m: dict, label: str, datastore: str, target_vm: str, log=print) -> str:
    """One backed-up disk onto a datastore (merged and thin like a whole restore) and attached to a VM.
    -> its datastore path."""
    m = _v2(m)
    plan = plan_restore(m)
    di = next((i for i, d in enumerate(m["disks"]) if d["label"] == label), None)
    if di is None:
        raise VMError("no such disk in this backup")
    d, md = plan["disks"][di], m["disks"][di]
    by_path = {f["path"]: f for f in m["files"]}
    dc, dc_path = vs.datastore_datacenter(datastore)
    target_name = vs._props(vs._vm(target_vm), ["name"]).get("name", target_vm) if hasattr(vs, "_props") else target_vm
    folder = f"[{datastore}] {safe_name(target_name)}-disk-{time.strftime('%Y%m%d-%H%M%S')}"
    vs.mkdir(folder, dc)
    use = None
    if d["chained"] and _flatten_here(vs):
        use = _restore_flattened(vs, repo, m, md, d, folder, dc, dc_path, target_name, log)
    if not use:
        parent, thin, adapter = None, False, "lsiLogic"
        for i, link in enumerate(d["links"]):
            df = by_path[link["descriptor"]]
            text = b"".join(repo.blocks(df["chunks"])).decode("utf-8", "replace")
            if i == 0:
                thin, adapter = _descriptor_info(text)
            for e in md["chain"][i]["extents"]:
                f = by_path[e]
                log(f"uploading {f['name']} ({_fmt(f['size'])})")
                vs.upload(f"{folder}/{link['extents'][f['name']]}", dc_path, f["size"], _counting(repo.blocks(f["chunks"]), 0, f["size"], target_name, f["name"]))
            data = rewrite_descriptor(text, link["extents"], parent if i else None).encode()
            vs.upload(f"{folder}/{link['name']}", dc_path, len(data), [data])
            parent = link["name"]
        use = d["links"][-1]["name"] if d["chained"] else d["final"]
        if d["chained"]:
            try:
                vs.copy_disk(f"{folder}/{use}", f"{folder}/{d['final']}", dc, thin, adapter)
                for link in reversed(d["links"]):
                    vs.delete_disk(f"{folder}/{link['name']}", dc)
                use = d["final"]
            except VMError as e:
                log(f"couldn't merge the disk's snapshot files ({e}) - attached as they are")
    path = f"{folder}/{use}"
    vs.attach_disk(target_vm, path)
    log(f"{label} restored to {path} and attached to {target_name}")
    return path


def run_restore(params: dict, vs=None, log=None) -> dict:
    cfg = config()
    with open(LOG + ".restore", "w") as lf:
        _say = _logger(lf, log)

        def say(msg):                                  # (each log line is also the page's "Now: …" until a step reports progress)
            _say(msg)
            _write_status(restore_progress={"vm": params["name"], "step": msg, "done": 0, "total": 0})
        _write_status(restore_state="running", restore_error="", restore_started=int(time.time()), restore_progress={"vm": params["name"], "done": 0, "total": 0})
        repo = None
        own = vs is None
        try:
            repo = open_repo(cfg)
            m = repo.manifest(params["uuid"], params["version"])
            if not m:
                raise VMError("that backup doesn't exist (any more)")
            vs = vs or connect(cfg)
            mode = params.get("mode", "new")
            _write_status(restore_busy={"uuid": params["uuid"], "version": params["version"],
                                        "vm_ids": [m.get("id")] if mode == "replace" else [params.get("target")] if mode == "disk" else []})
            if mode == "disk":
                say(f"restoring {params['disk']} of {m['vm']} ({params['version']}) to {params['datastore']} for {params['target']}")
                restore_disk(vs, repo, m, params["disk"], params["datastore"], params["target"], say)
            elif mode == "replace":
                vid = m["id"]
                cur = vs._props(vs._vm(vid), ["name", "runtime.powerState"])
                if not cur:
                    raise VMError("the original VM isn't there any more - restore it as a new VM instead")
                old = f"{cur['name']}-before-restore-{time.strftime('%Y%m%d-%H%M')}"[:80]
                if cur.get("runtime.powerState") == "poweredOn":
                    say(f"powering off {cur['name']}")
                    vs._wait(vs._vm(vid).PowerOffVM_Task(), "powering off the original")
                vs._wait(vs._vm(vid).Rename_Task(newName=old), "renaming the original")
                say(f"the original is kept, powered off, as {old}")
                say(f"restoring {m['vm']} ({params['version']}) over it, with its own identity")
                restore(vs, repo, m, cur["name"], params["datastore"], params.get("host"), params.get("power_on", False), say,
                        keep_identity=True, folder_name=f"{cur['name']}-restored-{time.strftime('%Y%m%d-%H%M')}")
            else:
                say(f"restoring {m['vm']} ({params['version']}) as {params['name']} to {params['datastore']}")
                restore(vs, repo, m, params["name"], params["datastore"], params.get("host"), params.get("power_on", False), say)
            say("done")
            return _write_status(restore_state="ok", restore_finished=int(time.time()), restore_progress=None, restore_busy=None)
        except (VMError, OSError, HTTPException) as e:
            msg = getattr(e, "detail", None) or str(e)
            say(f"failed: {msg}")
            return _write_status(restore_state="failed", restore_error=str(msg)[:2000], restore_finished=int(time.time()), restore_progress=None, restore_busy=None)
        finally:
            if repo:
                repo.close()
            if own and vs:
                vs.close()


def _active(unit: str) -> bool:
    if DEV:
        return False
    return subprocess.run(["systemctl", "is-active", "--quiet", unit]).returncode == 0


def _start(unit: str, *args: str) -> None:
    if _active(unit):
        raise HTTPException(409, "already running")
    run(["systemctl", "reset-failed", unit], check=False)
    run(["systemd-run", f"--unit={unit}", "--collect", "--property=Nice=10", "--property=IOSchedulingClass=idle",
         f"--setenv=CYN_STATE={STATE_DIR}", "--working-directory=/opt/cairnstone/backend",
         "/usr/bin/python3", "-m", "cairnstone.vmware", *args])


def due(now: float | None = None) -> str | None:
    """The job to run now (its weekday and hour have come and it hasn't run since), or None."""
    c = config()
    if not (c["password"] and c["share"]) or _active(UNIT):
        return None
    now = now or time.time()
    t = time.localtime(now)
    st = read_status().get("jobs") or {}
    for j in c["jobs"]:
        if not (j["enabled"] and j["vms"]) or t.tm_wday not in j["days"]:
            continue
        slot = time.mktime((t.tm_year, t.tm_mon, t.tm_mday, j["hour"], j.get("minute", 0), 0, 0, 0, -1))
        if slot <= now < slot + 6 * 3600 and (st.get(j["id"], {}).get("started") or 0) < slot:
            return j["id"]
    return None


def after_run(st: dict) -> None:
    from .notify import notify
    if st.get("state") in ("ok", "partial"):
        from . import vmoffsite
        try:
            vmoffsite.after_backup_job()
        except Exception as e:  # noqa: BLE001
            notify("warning", "VMware offsite copy didn't start", str(e)[:300], event="backup")
    if st.get("state") == "failed":
        notify("warning", "VMware backup failed", st.get("error", ""), event="backup")
    elif st.get("state") == "partial":
        notify("warning", "VMware backup finished with problems", st.get("error", "")[:500], event="backup")
    elif st.get("state") == "ok":                  # (an "info" notice: sent if notifications are set to include them)
        s = st.get("summary") or {}
        notify("info", f"VMware backup done: {st.get('job_name') or 'backup'}",
               f"{s.get('ok', 0)} of {s.get('vms', 0)} VM(s) backed up - {_fmt(s.get('read', 0))} read, "
               f"{_fmt(s.get('stored', 0))} new on the NAS", event="backup")


# ---------- API ----------

def _err(e: VMError) -> HTTPException:
    return HTTPException(400, str(e))


class Probe(BaseModel):
    host: str = Field(max_length=255)
    port: int = 443


class Connection(BaseModel):
    host: str = Field(max_length=255)
    port: int = 443
    user: str = Field(max_length=200)
    password: str | None = Field(None, max_length=500)       # None: keep the stored one
    fingerprint: str = Field("", max_length=200)              # the one the administrator confirmed ('' : trusted by an authority)


class Settings(BaseModel):
    share: str = Field("", max_length=100)
    folder: str = Field("VMware", max_length=200)
    parallel: int = Field(2, ge=1, le=8)


class Job(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    vms: list[str] = Field([], max_length=2000)
    names: dict[str, str] = Field({}, max_length=2000)
    enabled: bool = True
    days: list[int] = Field([0, 1, 2, 3, 4, 5, 6], max_length=7)
    hour: int = Field(1, ge=0, le=23)
    minute: int = Field(0, ge=0, le=59)
    keep_last: int = Field(7, ge=0, le=1000)
    keep_daily: int = Field(0, ge=0, le=1000)
    keep_weekly: int = Field(0, ge=0, le=520)
    keep_monthly: int = Field(0, ge=0, le=240)
    quiesce: bool = True
    cbt: bool = True
    boottest: bool = False


def _host(h: str) -> str:
    h = h.strip().removeprefix("https://").split("/")[0]
    if not HOST_RE.match(h):
        raise HTTPException(400, "enter the host name or address of your vCenter or ESXi host")
    return h


@router.get("")
def overview(_=Depends(require_admin)):
    c = config()
    backups, repo_error, encrypted = [], "", False
    if c["share"]:
        try:
            repo = open_repo(c)
            encrypted = bool(repo.crypto)
            try:
                for uuid, vers in repo.backups().items():
                    last = vers[-1][1]
                    backups.append({"uuid": uuid, "vm": last["vm"], "id": last.get("id"), "versions": [
                        {"version": v, "time": m["time"], "size": sum(f["size"] for f in m["files"]), "quiesced": m.get("quiesced"),
                         "incremental": bool(m.get("incremental")), "snapshots": m.get("snapshots", []),
                         "files": [{"name": f["name"], "kind": f["kind"], "size": f["size"], "disk": f.get("disk")} for f in m["files"]]}
                        for v, m in reversed(vers)]})
            finally:
                repo.close()
        except VMError as e:
            repo_error, encrypted = str(e), "encrypted" in str(e)
        except (HTTPException, OSError):
            pass
    st = read_status()
    running, restoring = _active(UNIT), _active(RUNIT)
    if st.get("state") == "running" and not running and not DEV:
        st = {**st, "state": "stopped", "progress": None}
    if st.get("restore_state") == "running" and not restoring and not DEV:
        st = {**st, "restore_state": "stopped", "restore_progress": None}
    s = next((x for x in shares_mod.load() if x["name"] == c["share"]), None)
    return {"config": _public(c), "status": {**st, "running": running, "restoring": restoring},
            "backups": sorted(backups, key=lambda b: b["vm"].lower()),
            "shares": [x["name"] for x in shares_mod.load() if not x.get("usb") and not x.get("homes")],
            "share_open_to_users": bool(s and not encrypted and ("@users" in s.get("read_users", []) + s.get("write_users", []))),
            "encrypted": encrypted, "repo_error": repo_error,
            "path": f"{c['share']}/{c['folder']}" if c["share"] else ""}


@router.post("/probe")
def post_probe(b: Probe, _=Depends(require_admin)):
    try:
        p = probe(_host(b.host), b.port)
    except VMError as e:
        raise _err(e)
    return {k: p[k] for k in ("fingerprint", "trusted", "subject")}


@router.put("/connection")
def put_connection(b: Connection, _=Depends(require_admin)):
    old = config()
    host = _host(b.host)
    password = old["password"] if b.password is None else b.password
    if not (b.user.strip() and password):
        raise HTTPException(400, "enter the user name and password")
    try:
        p = probe(host, b.port)
    except VMError as e:
        raise _err(e)
    cert = ""
    if not p["trusted"]:
        if not b.fingerprint:
            raise HTTPException(400, "the host's certificate isn't from a trusted authority - check its fingerprint and confirm it")
        if b.fingerprint.replace(":", "").upper() != p["fingerprint"].replace(":", ""):
            raise HTTPException(400, "the host now presents a different certificate than the one you confirmed - check it again")
        cert = p["pem"]
    try:
        vs = VSphere(host, b.user.strip(), password, cert, b.port)
    except VMError as e:
        raise _err(e)
    try:
        about = vs.about()
    finally:
        vs.close()
    with _lock:
        c = config()
        c.update(host=host, port=b.port, user=b.user.strip(), password=password, cert=cert, fingerprint=p["fingerprint"] if cert else "")
        _save_config(c)
    return {"ok": True, "about": about}


@router.get("/inventory")
def inventory(_=Depends(require_admin)):
    try:
        vs = connect()
    except VMError as e:
        raise _err(e)
    try:
        return {"about": vs.about(), "vms": vs.vms(), "datastores": vs.datastores(), "hosts": vs.hosts()}
    finally:
        vs.close()


@router.put("/settings")
def put_settings(b: Settings, _=Depends(require_admin)):
    if b.share:
        s = next((x for x in shares_mod.load() if x["name"] == b.share), None)
        if not s or s.get("usb"):
            raise HTTPException(400, "choose a shared folder for the backups")
    folder = "/".join(safe_name(p) for p in b.folder.split("/") if p.strip() and p.strip() not in (".", ".."))
    with _lock:
        c = config()
        c.update(share=b.share, folder=folder or "VMware", parallel=b.parallel)
        _save_config(c)
    return overview(None)


@router.put("/jobs/{job_id}")
def put_job(job_id: str, b: Job, _=Depends(require_admin)):
    """Make (job_id "new") or change a backup job."""
    if job_id != "new" and not re.fullmatch(r"[a-z0-9]{1,20}", job_id):
        raise HTTPException(400, "bad job")
    for v in b.vms:
        if not re.fullmatch(r"[A-Za-z0-9_.:-]{1,80}", v):
            raise HTTPException(400, "bad VM id")
    if not any((b.keep_last, b.keep_daily, b.keep_weekly, b.keep_monthly)):
        raise HTTPException(400, "keep at least one backup")
    with _lock:
        c = config()
        jid = secrets_token() if job_id == "new" else job_id
        if job_id != "new" and not any(j["id"] == jid for j in c["jobs"]):
            raise HTTPException(404, "no such job")
        others = {v: j["name"] for j in c["jobs"] if j["id"] != jid for v in j["vms"]}
        clash = next((v for v in b.vms if v in others), None)
        if clash:
            raise HTTPException(400, f"{b.names.get(clash, clash)} is already in the job '{others[clash]}' - a VM can be in one job")
        job = _job({**b.model_dump(), "id": jid, "name": b.name.strip(), "vms": sorted(set(b.vms)),
                    "names": {k: v[:200] for k, v in b.names.items() if k in b.vms}})
        c["jobs"] = [j for j in c["jobs"] if j["id"] != jid] + [job]
        _save_config(c)
    return overview(None)


def secrets_token() -> str:
    import secrets
    return secrets.token_hex(4)


@router.delete("/jobs/{job_id}")
def delete_job(job_id: str, _=Depends(require_admin)):
    """The job goes; its VMs' backups stay (and are kept as they are until they're in a job again)."""
    with _lock:
        c = config()
        c["jobs"] = [j for j in c["jobs"] if j["id"] != job_id]
        _save_config(c)
    return overview(None)


class RunReq(BaseModel):
    job: str | None = Field(None, max_length=20)


@router.post("/run")
def run_now(b: RunReq | None = None, _=Depends(require_admin)):
    c = config()
    jobs = [j for j in c["jobs"] if j["vms"] and (b is None or b.job in (None, j["id"]))]
    if not (c["password"] and c["share"] and jobs):
        raise HTTPException(400, "connect, choose a shared folder and make a job with VMs first")
    if DEV:
        run_backup(job_id=jobs[0]["id"])
    else:
        _start(UNIT, "run", jobs[0]["id"])
    return {"ok": True}


@router.post("/stop")
def stop(_=Depends(require_admin)):
    if not DEV and _active(UNIT):
        run(["systemctl", "stop", UNIT], check=False)
        _write_status(state="stopped", finished=int(time.time()), progress=None)
        # (the snapshot is removed by the next backup - see Backup.vm)
    return {"ok": True}


@router.get("/log")
def get_log(which: str = "backup", _=Depends(require_admin)):
    p = LOG + (".restore" if which == "restore" else "")
    try:
        with open(p, errors="replace") as f:
            return {"log": f.read()[-60000:], "running": _active(UNIT if which != "restore" else RUNIT)}
    except FileNotFoundError:
        return {"log": "", "running": False}


class RestoreReq(BaseModel):
    uuid: str = Field(max_length=100)
    version: str = Field(max_length=20)
    name: str = Field("restored", min_length=1, max_length=80)
    datastore: str = Field(min_length=1, max_length=200)
    host: str | None = Field(None, max_length=80)
    power_on: bool = False
    mode: str = Field("new", pattern="^(new|replace|disk)$")     # (a new VM / over the original / one disk to a VM)
    disk: str | None = Field(None, max_length=200)
    target: str | None = Field(None, max_length=80)


@router.post("/restore")
def post_restore(b: RestoreReq, _=Depends(require_admin)):
    if not re.fullmatch(r"\d{8}-\d{6}", b.version) or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,100}", b.uuid):
        raise HTTPException(400, "bad backup")
    if safe_name(b.name) != b.name.strip() or not b.name.strip():
        raise HTTPException(400, "the new VM's name can't contain / \\ : * ? \" < > |")
    if re.search(r"[\[\]\x00-\x1f]", b.datastore):
        raise HTTPException(400, "bad datastore")
    if b.mode == "disk" and not (b.disk and b.target and re.fullmatch(r"vm-\d{1,10}|\d{1,10}", b.target)):
        raise HTTPException(400, "choose the disk and the VM to attach it to")
    params = {**b.model_dump(), "name": b.name.strip()}
    if DEV:
        run_restore(params)
        return {"ok": True}
    if _active(RUNIT):
        raise HTTPException(409, "a restore is running - wait for it to finish")
    if _active(UNIT) and b.mode in ("replace", "disk"):
        st = read_status()
        job = next((j for j in config()["jobs"] if j["id"] == st.get("job")), None)
        try:
            repo = open_repo()
        except VMError as e:
            raise _err(e)
        try:
            m = repo.manifest(b.uuid, b.version) or {}
        finally:
            repo.close()
        changed = m.get("id") if b.mode == "replace" else b.target
        if job is None or changed in job["vms"]:
            raise HTTPException(409, "that VM is being backed up right now - restore over it when the backup is done")
    os.makedirs(DIR, mode=0o700, exist_ok=True)
    with open(os.path.join(DIR, "restore.json"), "w") as f:
        json.dump(params, f)
    _start(RUNIT, "restore")
    return {"ok": True}


class Forget(BaseModel):
    uuid: str = Field(max_length=100)
    version: str = Field(max_length=20)


# ----- encryption (vmcrypt.py) -----

def encrypt_existing(log=print) -> dict:
    """Encrypt the backups that aren't yet (after encryption was turned on): each version's pieces are stored again
    encrypted, then its manifest; the plain pieces go with the clean-up. Safe to stop and run again."""
    from . import vmoffsite
    repo = open_repo()
    try:
        if not repo.crypto:
            raise VMError("encryption isn't turned on")
        todo = [(u, v) for u, vers in repo.backups().items() for v, _ in vers
                if not (repo.manifest_blob(u, v) or b"").startswith(b"CYN1")]
        _write_status(encrypting={"state": "running", "done": 0, "total": len(todo), "started": int(time.time())})
        log(f"encrypting {len(todo)} backup version(s)")
        names: dict[str, str] = {}
        for i, (u, v) in enumerate(todo):
            m = repo.manifest(u, v)
            for f in m.get("files", []):
                new = []
                for h in f.get("chunks", []):
                    if str(h).startswith("0:"):
                        new.append(h)
                        continue
                    if h not in names:
                        names[h], _ = repo.put(repo.get(h))
                    new.append(names[h])
                f["chunks"] = new
            repo.save_manifest(u, v, m)
            _write_status(encrypting={"state": "running", "done": i + 1, "total": len(todo), "vm": m.get("vm", u)})
        repo.write_info({**repo.info, "converted": True})
        repo.strict = True
        with vmoffsite.gc_allowed() as ok:
            n, freed = repo.gc() if ok else (0, 0)
        log(f"encrypted; {n} unencrypted piece(s) removed ({_fmt(freed)})")
        return _write_status(encrypting={"state": "ok", "done": len(todo), "total": len(todo), "finished": int(time.time())})
    except (VMError, OSError) as e:
        log(f"failed: {e}")
        return _write_status(encrypting={"state": "failed", "error": str(getattr(e, "detail", None) or e)[:500], "finished": int(time.time())})
    finally:
        repo.close()


class EncPassword(BaseModel):
    password: str = Field(min_length=10, max_length=200)


def _plain_repo():
    """The folder without a key (to read repo.json / see whether it holds backups)."""
    c = config()
    if not c["share"]:
        raise HTTPException(400, "choose a shared folder first")
    try:
        return Repo(backup_root(c), _base(c))
    except VMError:
        return None                                    # (encrypted, and this NAS has no key)


@router.get("/encryption")
def encryption_state(_=Depends(require_admin)):
    from . import vmcrypt
    c = config()
    st = read_status().get("encrypting")
    if st and st.get("state") == "running" and not DEV and not _active(UNIT):
        st = {**st, "state": "stopped"}                 # (interrupted - "Finish encrypting" carries on)
    try:
        repo = Repo(backup_root(c), _base(c), base64_key(c), c.get("repo_info") or None)
    except VMError as e:
        return {"encrypted": True, "unlocked": False, "error": str(e), "progress": st}
    try:
        info = repo.info
        return {"encrypted": bool(info.get("encrypted")), "unlocked": bool(repo.crypto), "converted": bool(info.get("converted", True)),
                "cipher": info.get("cipher"), "progress": st, "has_key": bool(c.get("repo_key")) and vmcrypt.matches(info, base64_key(c) or b"")}
    finally:
        repo.close()


def base64_key(c: dict) -> bytes | None:
    import base64
    return base64.b64decode(c["repo_key"]) if c.get("repo_key") else None


@router.post("/encryption")
def encryption_on(b: EncPassword, _=Depends(require_admin)):
    """Turn encryption on (the backups already there are encrypted in the background)."""
    import base64

    from . import vmcrypt
    if _active(UNIT) or _active(RUNIT):
        raise HTTPException(409, "wait for the running backup or restore to finish")
    c = config()
    if c.get("repo_key"):
        raise HTTPException(409, "the backups are encrypted already (this NAS has their key)")
    repo = _plain_repo()
    if repo is None or repo.info.get("encrypted"):
        raise HTTPException(409, "the backups are encrypted already")
    try:
        has = bool(repo.backups())
        info, master = vmcrypt.new_repo_file(b.password)
        info = vmcrypt.seal_info({**info, "converted": not has}, master)
        repo.write_info(info)
    finally:
        repo.close()
    with _lock:
        c = config()
        c["repo_key"] = base64.b64encode(master).decode()
        c["repo_info"] = info
        _save_config(c)
    if has:
        if DEV:
            encrypt_existing()
        else:
            _start(UNIT, "encrypt")
    return {"ok": True, "converting": has}


@router.post("/encryption/continue")
def encryption_continue(_=Depends(require_admin)):
    if _active(UNIT) or _active(RUNIT):
        raise HTTPException(409, "wait for the running backup or restore to finish")
    if DEV:
        encrypt_existing()
    else:
        _start(UNIT, "encrypt")
    return {"ok": True}


@router.post("/encryption/unlock")
def encryption_unlock(b: EncPassword, _=Depends(require_admin)):
    """On a NAS that doesn't have the key (a new one, a reinstall): the password opens the backups."""
    unlock_with_password(b.password)
    return {"ok": True}


def unlock_with_password(password: str) -> None:
    import base64

    from . import vmcrypt
    c = config()
    s = Store(backup_root(c), _base(c))
    try:
        raw = s.read("repo.json", 64 << 10)
    finally:
        s.close()
    try:
        info = json.loads(raw) if raw else {}
    except ValueError:
        info = {}
    if not info.get("encrypted"):
        raise HTTPException(400, "these backups aren't encrypted")
    try:
        master = vmcrypt.unlock(info, password)
    except vmcrypt.BadPassword:
        raise HTTPException(403, "that isn't the password of these backups")
    if info.get("mac") and not vmcrypt.info_ok(info, master):
        raise HTTPException(409, "the folder's repo.json was changed after it was written - its settings can't be trusted")
    with _lock:
        c = config()
        c["repo_key"] = base64.b64encode(master).decode()
        c["repo_info"] = vmcrypt.seal_info({k: v for k, v in info.items() if k != "mac"}, master)
        _save_config(c)


@router.post("/encryption/password")
def encryption_password(b: EncPassword, _=Depends(require_admin)):
    """A new password for the same key (nothing is encrypted again; the old password stops working)."""
    from . import vmcrypt
    c = config()
    key = base64_key(c)
    try:
        repo = Repo(backup_root(c), _base(c), key, c.get("repo_info") or None)
    except VMError as e:
        raise HTTPException(409, str(e))
    try:
        if not repo.crypto:
            raise HTTPException(409, "the backups aren't encrypted")
        repo.write_info(vmcrypt.rewrap(repo.info, key, b.password))
    finally:
        repo.close()
    return {"ok": True}


# ----- offsite copies (vmoffsite.py) -----

@router.get("/offsite")
def offsite(_=Depends(require_admin)):
    from . import backup, vmoffsite
    out = []
    for t in vmoffsite.tasks():
        pub = backup._public(t)
        out.append({"id": t["id"], "name": t["name"], "dest": pub["dest"], "status": pub["status"], "next_run": pub["next_run"],
                    "after_vmware": bool((t.get("schedule") or {}).get("after_vmware")), "enabled": bool((t.get("schedule") or {}).get("enabled"))})
    return {"tasks": out, "bring_back": read_status().get("offsite"), "running": vmoffsite.running()}


def _offsite_err(e: Exception) -> HTTPException:
    return HTTPException(400, str(getattr(e, "detail", None) or e)[:500])


@router.get("/offsite/{tid}/snapshots")
def offsite_snapshots(tid: str, _=Depends(require_admin)):
    from . import vmoffsite
    try:
        return {"snapshots": vmoffsite.snapshots(tid)}
    except (RuntimeError, OSError, subprocess.TimeoutExpired) as e:
        raise _offsite_err(e)


@router.get("/offsite/{tid}/versions")
def offsite_versions(tid: str, snap: str, _=Depends(require_admin)):
    from . import vmoffsite
    try:
        return {"versions": vmoffsite.versions(tid, snap)}
    except (RuntimeError, OSError, ValueError, VMError, subprocess.TimeoutExpired) as e:
        raise _offsite_err(e)


class BringBack(BaseModel):
    snap: str = Field(pattern=r"^([0-9a-f]{8,64}|latest)$")
    uuid: str = Field(pattern=r"^[A-Za-z0-9_.:-]{1,100}$")
    version: str = Field(pattern=r"^\d{8}-\d{6}$")


@router.post("/offsite/{tid}/bring-back")
def offsite_bring_back(tid: str, b: BringBack, _=Depends(require_admin)):
    from . import vmoffsite
    if vmoffsite.running():
        raise HTTPException(409, "a version is already being brought back - wait for it to finish")
    if not any(t["id"] == tid for t in vmoffsite.tasks()):
        raise HTTPException(404, "no such offsite copy")
    try:
        vmoffsite.start_bring_back(tid, b.snap, b.uuid, b.version)
    except (RuntimeError, OSError) as e:
        raise _offsite_err(e)
    return {"ok": True}


class CopyUnlock(BaseModel):
    snap: str = Field(pattern=r"^([0-9a-f]{8,64}|latest)$")
    password: str = Field(min_length=10, max_length=200)


@router.post("/offsite/{tid}/unlock")
def offsite_unlock(tid: str, b: CopyUnlock, _=Depends(require_admin)):
    """A new NAS: open the encrypted VM backups of an offsite copy with their password."""
    from . import vmoffsite
    try:
        vmoffsite.unlock_from_copy(tid, b.snap, b.password)
    except (RuntimeError, OSError, VMError, subprocess.TimeoutExpired) as e:
        raise _offsite_err(e)
    return {"ok": True}


@router.get("/offsite-log")
def offsite_log(_=Depends(require_admin)):
    from . import vmoffsite
    try:
        with open(vmoffsite.LOG, errors="replace") as f:
            return {"log": f.read()[-20000:]}
    except FileNotFoundError:
        return {"log": ""}


@router.post("/forget")
def forget_version(b: Forget, _=Depends(require_admin)):
    if _active(UNIT) or _active(RUNIT):
        raise HTTPException(409, "wait for the running backup or restore to finish")
    try:
        repo = open_repo()
    except VMError as e:
        raise _err(e)
    try:
        if not repo.manifest(b.uuid, b.version):
            raise HTTPException(404, "no such backup")
        repo.forget(b.uuid, b.version)
        from . import vmoffsite
        with vmoffsite.gc_allowed() as ok:
            n, freed = repo.gc() if ok else (0, 0)         # (a copy is reading: the pieces go with the next clean-up)
    finally:
        repo.close()
    return {"ok": True, "freed": freed}


_TICKETS: dict[str, tuple[float, str, str, str]] = {}


class FileReq(BaseModel):
    uuid: str = Field(max_length=100)
    version: str = Field(max_length=20)
    name: str = Field(max_length=300)


@router.post("/download")
def download_ticket(b: FileReq, _=Depends(require_admin)):
    import secrets
    now = time.time()
    for k in [k for k, v in _TICKETS.items() if v[0] < now]:
        del _TICKETS[k]
    t = secrets.token_urlsafe(24)
    _TICKETS[t] = (now + 60, b.uuid, b.version, b.name)
    return {"url": f"/api/vmware/file?ticket={t}"}


@router.get("/file")
def download_file(ticket: str):
    """A backed-up file (a disk's -flat.vmdk is the raw disk image), put together from its pieces as it's sent."""
    from fastapi.responses import StreamingResponse

    from . import files as files_mod
    exp, uuid, ver, name = _TICKETS.pop(ticket, (0, "", "", ""))
    if exp < time.time():
        raise HTTPException(403, "download link expired - try again")
    try:
        repo = open_repo()
    except VMError as e:
        raise _err(e)
    m = repo.manifest(uuid, ver)
    f = next((x for x in (m or {}).get("files", []) if x["name"] == name), None)
    if not f:
        repo.close()
        raise HTTPException(404, "not found")

    def gen():
        try:
            yield from repo.blocks(f["chunks"])
        finally:
            repo.close()
    return StreamingResponse(gen(), media_type="application/octet-stream",
                             headers={**files_mod._disposition(f["name"]), "Content-Length": str(f["size"])})


# ----- single files out of a backed-up disk -----

class BrowseReq(BaseModel):
    uuid: str = Field(max_length=100)
    version: str = Field(max_length=20)
    disk: str = Field(max_length=200)


def _public_browse(st: dict | None) -> dict | None:
    if not st or st.get("kind") == "clonezilla":
        return None
    return {**{k: st.get(k) for k in ("uuid", "version", "vm", "disk", "opened")},
            "parts": [{k: p.get(k) for k in ("name", "fs", "label", "size", "error")} | {"open": bool(p.get("mount"))} for p in st.get("parts", [])]}


@router.post("/browse")
def browse_open(b: BrowseReq, _=Depends(require_admin)):
    import secrets

    from . import vmbrowse
    if _active(UNIT) or _active(RUNIT):
        raise HTTPException(409, "wait for the running backup or restore to finish")
    try:
        repo = open_repo()
    except VMError as e:
        raise _err(e)
    try:
        m = repo.manifest(b.uuid, b.version)
        if not m:
            raise HTTPException(404, "no such backup")
        with _lock:
            st = vmbrowse.open_disk(repo, _v2(m), b.version, b.disk, secrets.token_hex(6))
    finally:
        repo.close()
    return _public_browse(st)


@router.get("/browse")
def browse_state(_=Depends(require_admin)):
    from . import vmbrowse
    return {"session": _public_browse(vmbrowse.state())}


@router.post("/browse/close")
def browse_close(_=Depends(require_admin)):
    from . import vmbrowse
    with _lock:
        vmbrowse.close()
    return {"ok": True}


@router.get("/browse/list")
def browse_list(part: str, path: str = "", offset: int = 0, _=Depends(require_admin)):
    from . import vmbrowse
    return vmbrowse.listing(part, path, offset)


class BrowseGet(BaseModel):
    part: str = Field(max_length=10)
    paths: list[str] = Field(min_length=1, max_length=1000)


_BTICKETS: dict[str, tuple[float, str, list[str]]] = {}


@router.post("/browse/download")
def browse_ticket(b: BrowseGet, _=Depends(require_admin)):
    import secrets

    from . import vmbrowse
    for p in b.paths:
        vmbrowse.target(b.part, p)
    now = time.time()
    for k in [k for k, v in _BTICKETS.items() if v[0] < now]:
        del _BTICKETS[k]
    t = secrets.token_urlsafe(24)
    _BTICKETS[t] = (now + 60, b.part, b.paths)
    return {"url": f"/api/vmware/browse/file?ticket={t}"}


@router.get("/browse/file")
def browse_file(ticket: str):
    import stat as st_

    from fastapi.responses import StreamingResponse

    from . import files as files_mod
    from . import vmbrowse
    exp, part, paths = _BTICKETS.pop(ticket, (0, "", []))
    if exp < time.time():
        raise HTTPException(403, "download link expired - try again")
    items = [vmbrowse.target(part, p) for p in paths]
    root = items[0][0]
    if len(items) == 1:
        pfd, name = safepath.open_parent(root, items[0][1])
        try:
            s = safepath.lstat_at(pfd, name)
        finally:
            os.close(pfd)
        if s is None:
            raise HTTPException(404, "not found")
        if st_.S_ISREG(s.st_mode):
            return files_mod.file_response(root, items[0][1], headers=files_mod._disposition(name))
    label = os.path.basename(items[0][1]) if len(items) == 1 and items[0][1] != root else "files"
    return StreamingResponse(files_mod.zip_stream([(full, os.path.basename(full) or "files") for _, full in items], root=root),
                             media_type="application/zip", headers=files_mod._disposition((label or "files") + ".zip"))


# ----- Instant VM Recovery (instant.py) -----

class InstantReq(BaseModel):
    uuid: str = Field(max_length=100)
    version: str = Field(max_length=20)
    name: str = Field(min_length=1, max_length=80)
    host: str = Field(max_length=80)
    network: bool = False
    power_on: bool = True


class MoveReq(BaseModel):
    datastore: str = Field(min_length=1, max_length=200)


def _instant_unit(cmd: str, sid: str, params: dict) -> None:
    from . import instant
    os.makedirs(DIR, mode=0o700, exist_ok=True)
    with open(os.path.join(DIR, f"instant-{sid}.json"), "w") as f:
        json.dump(params, f)
    if DEV:
        return
    unit = f"{instant.UNIT}-{sid}-{cmd}"
    run(["systemctl", "reset-failed", unit], check=False)
    run(["systemd-run", f"--unit={unit}", "--collect", f"--setenv=CYN_STATE={STATE_DIR}", "--working-directory=/opt/cairnstone/backend",
         "/usr/bin/python3", "-m", "cairnstone.instant", cmd, sid])


@router.get("/instant")
def instant_list(_=Depends(require_admin)):
    from . import instant
    try:
        with open(instant.LOG, errors="replace") as f:
            log = f.read()[-20000:]
    except FileNotFoundError:
        log = ""
    lst = instant.sessions()
    if any(x.get("boottest") for x in lst):
        from . import vmverify
        try:
            with open(vmverify.LOG, errors="replace") as f:
                log = (log + "\n" + f.read()[-8000:]).strip()
        except FileNotFoundError:
            pass
        if not DEV and not _active(CUNIT) and not _active(UNIT):      # (after a backup job, the test runs in its unit)
            # the boot test that started it is gone (stopped, crashed, NAS restarted) - remove its test VM
            for x in lst:
                if x.get("boottest") and x.get("state") not in ("cleaning",):
                    instant._update(x["id"], state="cleaning")
                    _instant_unit("stop", x["id"], {})
            lst = instant.sessions()
    return {"sessions": lst, "log": log}


@router.post("/instant")
def instant_start(b: InstantReq, _=Depends(require_admin)):
    from . import instant
    if not re.fullmatch(r"\d{8}-\d{6}", b.version) or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,100}", b.uuid):
        raise HTTPException(400, "bad backup")
    if not re.fullmatch(r"host-\d{1,10}|ha-host", b.host):
        raise HTTPException(400, "choose a host")
    if safe_name(b.name) != b.name.strip() or not b.name.strip():
        raise HTTPException(400, "the VM's name can't contain / \\ : * ? \" < > |")
    if len([x for x in instant.sessions() if x.get("state") != "moved"]) >= 5:
        raise HTTPException(409, "five instant recoveries are running - move or stop one first")
    try:
        repo = open_repo()
    except VMError as e:
        raise _err(e)
    try:
        m = repo.manifest(b.uuid, b.version)
    finally:
        repo.close()
    if not m:
        raise HTTPException(404, "no such backup")
    params = {**b.model_dump(), "name": b.name.strip(), "vm": m["vm"]}
    s = instant.new_session(params)
    params["id"] = s["id"]
    _instant_unit("start", s["id"], params)
    return s


@router.post("/instant/{sid}/move")
def instant_move(sid: str, b: MoveReq, _=Depends(require_admin)):
    from . import instant
    if not re.fullmatch(r"[0-9a-f]{8}", sid) or re.search(r"[\[\]\x00-\x1f]", b.datastore):
        raise HTTPException(400, "bad request")
    with _lock:                                                  # (claimed here, so a second click can't start a second move)
        s = next((x for x in instant.sessions() if x["id"] == sid), None)
        if not s or s.get("state") != "running":
            raise HTTPException(409, "it's already being moved" if s and s.get("state") == "moving" else "that recovery isn't running")
        instant._update(sid, state="moving", target=b.datastore, error="")
    try:
        _instant_unit("move", sid, {"target": b.datastore})
    except Exception:
        instant._update(sid, state="running")
        raise
    return {"ok": True}


@router.delete("/instant/{sid}")
def instant_dismiss(sid: str, _=Depends(require_admin)):
    """Take a finished move off the list (the VM itself is on its datastore and isn't touched)."""
    from . import instant
    s = next((x for x in instant.sessions() if x["id"] == sid), None)
    if not s or s.get("state") != "moved":
        raise HTTPException(409, "only finished moves can be dismissed - use Stop")
    instant._remove(sid)
    return {"ok": True}


@router.post("/instant/{sid}/stop")
def instant_stop(sid: str, _=Depends(require_admin)):
    from . import instant
    if not re.fullmatch(r"[0-9a-f]{8}", sid) or not any(x["id"] == sid for x in instant.sessions()):
        raise HTTPException(404, "no such instant recovery")
    _instant_unit("stop", sid, {})
    return {"ok": True}


# ----- checking the backups (vmverify.py) -----

CUNIT = "cyn-vmware-check"


class CheckReq(BaseModel):
    what: str = Field("pieces", pattern="^(pieces|boot)$")
    job: str | None = Field(None, max_length=20)
    host: str = Field("", pattern=r"^[A-Za-z0-9_.:-]{0,80}$")         # (boot tests: the host to start them on; remembered)


@router.post("/check")
def start_check(b: CheckReq, _=Depends(require_admin)):
    if _active(UNIT) or _active(RUNIT) or _active(CUNIT):
        raise HTTPException(409, "wait for the running backup, restore or check to finish")
    if b.what == "boot" and b.host:
        with _lock:
            c = config()
            c["boot_host"] = b.host
            _save_config(c)
    if DEV:
        from . import vmverify
        vmverify.run_checks(b.what, b.job)
        return {"ok": True}
    args = ["/usr/bin/python3", "-m", "cairnstone.vmverify", b.what] + ([b.job] if b.job else [])
    run(["systemctl", "reset-failed", CUNIT], check=False)
    run(["systemd-run", f"--unit={CUNIT}", "--collect", "--property=Nice=10", "--property=IOSchedulingClass=idle",
         f"--setenv=CYN_STATE={STATE_DIR}", "--working-directory=/opt/cairnstone/backend", *args])
    return {"ok": True}


@router.get("/boottest/{name}")
def boottest_shot(name: str, _=Depends(require_admin)):
    from fastapi.responses import FileResponse

    from . import vmverify
    if not re.fullmatch(r"[0-9a-f]{8}\.png", name):
        raise HTTPException(404, "not found")
    path = os.path.join(vmverify.SHOTS, name)
    if not os.path.isfile(path):
        raise HTTPException(404, "not found")
    return FileResponse(path, media_type="image/png", headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"})


@router.post("/forget-connection")
def forget_connection(_=Depends(require_admin)):
    """Disconnect: the host details go (the backups stay in the shared folder)."""
    if _active(UNIT) or _active(RUNIT):
        raise HTTPException(409, "wait for the running backup or restore to finish")
    with _lock:
        c = config()
        c.update(host="", user="", password="", cert="", fingerprint="", enabled=False)
        _save_config(c)
    return {"ok": True}


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "run":
        jid = sys.argv[2] if len(sys.argv) > 2 else None
        st = run_backup(job_id=jid)
        after_run(st)
        job = next((j for j in config()["jobs"] if jid in (None, j["id"])), None)
        if job and job.get("boottest") and st.get("state") in ("ok", "partial"):
            from . import vmverify
            vmverify.run_checks("boot", job["id"])
    elif cmd == "encrypt":
        with open(LOG, "a") as lf:
            encrypt_existing(_logger(lf))
    elif cmd == "restore":
        with open(os.path.join(DIR, "restore.json")) as f:
            st = run_restore(json.load(f))
        if st.get("restore_state") == "failed":
            from .notify import notify
            notify("warning", "VMware restore failed", st.get("restore_error", ""), event="backup")
    elif cmd == "due":
        from . import vmbrowse
        vmbrowse.close_if_idle()
        j = due()
        if j:
            _start(UNIT, "run", j)
            print("started", j)
        else:
            lt = time.localtime()
            last = (read_status().get("verify") or {}).get("started") or 0
            c = config()
            if (lt.tm_wday == 6 and lt.tm_hour == 4 and time.time() - last > 20 * 3600 and c["share"] and c["jobs"]
                    and not (_active(UNIT) or _active(RUNIT) or _active("cyn-vmware-check"))):
                run(["systemd-run", "--unit=cyn-vmware-check", "--collect", "--property=Nice=10", "--property=IOSchedulingClass=idle",
                     f"--setenv=CYN_STATE={STATE_DIR}", "--working-directory=/opt/cairnstone/backend",
                     "/usr/bin/python3", "-m", "cairnstone.vmverify", "pieces"])          # (weekly integrity check, Sundays)
                print("started the weekly check")
    else:
        print("usage: python3 -m cairnstone.vmware run|restore|due")
