"""Storage manager: disks, SMART health, RAID pools (mdadm) with Btrfs volumes on top.

Every pool uses the same stack: GPT partitions -> mdadm array(s) -> LVM -> Btrfs (or ext4),
mounted at /volumeN. SHR uses several md arrays (one per size tier) - see raidplan.py. Shared folders are Btrfs subvolumes, which gives cheap snapshots.
"""
import glob
import json
import os
import re
import shutil
import subprocess
import time

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from .auth import current_user, require_admin
from . import raidplan
from .util import DEV, read_only, run, STATE_DIR, write_atomic, write_json

router = APIRouter(prefix="/api/storage", tags=["storage"])
POOLS_FILE = os.path.join(STATE_DIR, "pools.json")


def load_pools() -> list[dict]:
    try:
        with open(POOLS_FILE) as f:
            return json.load(f)
    except (OSError, ValueError):
        return []


def save_pools(pools: list[dict]) -> None:
    write_json(POOLS_FILE, pools, indent=2)


MOCK_DISKS = [
    {"name": "nvme0n1", "path": "/dev/nvme0n1", "size": 256060514304, "model": "Samsung 970 EVO", "serial": "S4-MOCK0", "rota": False, "in_use": True, "system": True,
     "port": {"kind": "nvme", "n": 1, "pci": "01:00.0", "controller": "Samsung NVMe controller", "label": "M.2 slot (NVMe 01:00.0)"}},
    {"name": "sda", "path": "/dev/sda", "size": 4000787030016, "model": "WDC WD40EFRX", "serial": "WD-MOCK1", "rota": True, "in_use": False, "system": False,
     "port": {"kind": "sata", "n": 1, "pci": "00:17.0", "controller": "Intel SATA controller", "label": "SATA port 1 · Intel SATA controller"}},
    {"name": "sdb", "path": "/dev/sdb", "size": 4000787030016, "model": "WDC WD40EFRX", "serial": "WD-MOCK2", "rota": True, "in_use": False, "system": False,
     "port": {"kind": "sata", "n": 2, "pci": "00:17.0", "controller": "Intel SATA controller", "label": "SATA port 2 · Intel SATA controller"}},
    {"name": "sdc", "path": "/dev/sdc", "size": 8001563222016, "model": "ST8000VN004", "serial": "ZA-MOCK3", "rota": True, "in_use": False, "system": False,
     "port": {"kind": "sata", "n": 5, "pci": "00:17.0", "controller": "Intel SATA controller", "label": "SATA port 5 · Intel SATA controller"}},
    {"name": "sdd", "path": "/dev/sdd", "size": 8001563222016, "model": "ST8000VN004", "serial": "ZA-MOCK4", "rota": True, "in_use": False, "system": False,
     "port": {"kind": "sata", "n": 6, "pci": "00:17.0", "controller": "Intel SATA controller", "label": "SATA port 6 · Intel SATA controller"}},
]


def array_members(md: str) -> list[str]:
    """Disks currently in an md array, read live from sysfs (disk names change across reboots)."""
    if DEV or not md:
        return []
    mdname = os.path.basename(os.path.realpath(md))          # /dev/md/cyn1t1 -> md127
    slaves = f"/sys/block/{mdname}/slaves"
    disks = []
    for part in sorted(os.listdir(slaves)) if os.path.isdir(slaves) else []:
        try:
            with open(f"/sys/block/{mdname}/md/dev-{part}/state") as f:
                state = f.read()
            with open(f"/sys/block/{mdname}/md/dev-{part}/slot") as f:
                slot = f.read().strip()
            if "faulty" in state or (slot == "none" and "in_sync" not in state):
                continue                                   # failed drive or idle hot spare
        except OSError:
            pass
        parent = os.path.basename(os.path.dirname(os.path.realpath(f"/sys/class/block/{part}")))
        disks.append(parent)
    return disks


def member_states(md: str) -> list[tuple[str, str, str]]:
    """(disk, partition, role) for every device in an md array, read live from sysfs.
    role: 'active' (in sync), 'rebuilding', 'spare' (idle hot spare) or 'failed'."""
    if DEV or not md:
        return []
    mdname = os.path.basename(os.path.realpath(md))
    base = f"/sys/block/{mdname}/md"
    out = []
    for part in sorted(os.listdir(f"/sys/block/{mdname}/slaves")) if os.path.isdir(f"/sys/block/{mdname}/slaves") else []:
        try:
            state = open(f"{base}/dev-{part}/state").read().strip()
            slot = open(f"{base}/dev-{part}/slot").read().strip()
        except OSError:
            continue
        if "faulty" in state:
            role = "failed"
        elif "in_sync" in state:
            role = "active"
        elif slot != "none":
            role = "rebuilding"      # has a slot but not in sync yet: recovery onto this device
        else:
            role = "spare"
        disk = os.path.basename(os.path.dirname(os.path.realpath(f"/sys/class/block/{part}")))
        out.append((disk, part, role))
    return out


def pool_roles(pool: dict) -> dict[str, str]:
    """disk -> worst role over all tiers (failed > rebuilding > active > spare)."""
    rank = {"failed": 3, "rebuilding": 2, "active": 1, "spare": 0}
    roles: dict[str, str] = {}
    for a in pool.get("arrays", []):
        for disk, _part, role in member_states(a["md"]):
            if disk not in roles or rank[role] > rank[roles[disk]]:
                roles[disk] = role
    return roles


def pool_disks(pool: dict) -> list[str]:
    if DEV:
        return pool["disks"]
    if pool.get("zoned"):                          # (one drive, Btrfs straight on it: found by its file system's UUID -
        dev = read_only(["blkid", "-U", pool.get("uuid", "")]).strip()      # drive names change between boots)
        return [os.path.basename(dev)] if dev else pool["disks"]
    live = sorted({d for a in pool.get("arrays", []) for d in array_members(a["md"])})
    return live or pool["disks"]


def _mounts(dev: dict) -> list[str]:
    """All mount points on a device and everything stacked on it (partitions, LVM, md...)."""
    out = [dev["mountpoint"]] if dev.get("mountpoint") else []
    for c in dev.get("children") or []:
        out += _mounts(c)
    return out


PCI_VENDORS = {"8086": "Intel", "1022": "AMD", "1b21": "ASMedia", "1b4b": "Marvell", "197b": "JMicron",
               "1000": "Broadcom / LSI", "9005": "Microchip / Adaptec", "1095": "Silicon Image", "144d": "Samsung",
               "15b7": "Sandisk / WD", "1987": "Phison", "126f": "Silicon Motion", "1c5c": "SK hynix", "c0a9": "Micron/Crucial",
               "2646": "Kingston", "10de": "NVIDIA", "1af4": "Virtio"}
_CTRL: dict[str, str] = {}


def controller_name(pci: str) -> str:
    """'Intel SATA controller' for a PCI address like 0000:00:17.0 (lspci when there, else the vendor id)."""
    if pci in _CTRL:
        return _CTRL[pci]
    name = ""
    try:
        r = subprocess.run(["lspci", "-s", pci], capture_output=True, text=True, timeout=5)
        line = r.stdout.strip().splitlines()[0] if r.stdout.strip() else ""
        if ": " in line:
            kind, _, rest = line.split(" ", 1)[1].partition(": ")
            rest = re.sub(r"\s*\(rev [0-9a-f]+\)$", "", rest).replace(" Corporation", "").replace(" Technology", "")
            rest = re.sub(r"\s*\[[^]]*\]", "", rest)
            name = rest if len(rest) <= 60 else rest[:57] + "..."
    except (OSError, subprocess.SubprocessError, IndexError):
        pass
    if not name:
        try:
            with open(f"/sys/bus/pci/devices/{pci}/vendor") as f:
                v = f.read().strip().removeprefix("0x")
            name = f"{PCI_VENDORS.get(v, 'Unknown')} controller"
        except OSError:
            name = "controller"
    _CTRL[pci] = name
    return name


def parse_by_path(link: str) -> dict | None:
    """Where a drive is plugged in, from its /dev/disk/by-path name:
    pci-0000:00:17.0-ata-5(.0) -> SATA port 5; ...-sas-phy2-lun-0 -> card port 2; ...-nvme-1 -> NVMe."""
    m = re.match(r"pci-((?:[0-9a-f]{4}:)?[0-9a-f]{2}:[0-9a-f]{2}\.[0-9a-f])-(.*)$", link)
    if not m or "-part" in link or "-usb-" in link:
        return None
    pci, rest = m.group(1), m.group(2)
    short = pci[5:] if len(pci) > 7 and pci[4] == ":" else pci
    if a := re.fullmatch(r"ata-(\d+)(?:\.(\d+))?", rest):
        return {"kind": "sata", "n": int(a.group(1)), "pci": short, "full_pci": pci}
    if a := re.search(r"sas-(?:exp0x[0-9a-f]+-)?phy(\d+)", rest):
        return {"kind": "sas", "n": int(a.group(1)), "pci": short, "full_pci": pci}
    if a := re.fullmatch(r"nvme-(\d+)", rest):
        return {"kind": "nvme", "n": int(a.group(1)), "pci": short, "full_pci": pci}
    if a := re.fullmatch(r"scsi-(\d+):(\d+):(\d+):(\d+)", rest):
        return {"kind": "scsi", "n": int(a.group(2)), "pci": short, "full_pci": pci}
    return None


def port_label(p: dict, controller: str) -> str:
    if p["kind"] == "sata":
        return f"SATA port {p['n']} · {controller}"
    if p["kind"] == "sas":
        return f"Card port {p['n']} · {controller}"
    if p["kind"] == "nvme":
        return f"M.2 slot {p['n']} (NVMe {p['pci']})"
    return f"Port {p['n']} · {controller}"


def drive_ports() -> dict[str, dict]:
    """Drive name -> where it is plugged in."""
    out = {}
    try:
        links = os.listdir("/dev/disk/by-path")
    except OSError:
        return out
    for link in sorted(links):
        p = parse_by_path(link)
        if not p:
            continue
        name = os.path.basename(os.path.realpath(os.path.join("/dev/disk/by-path", link)))
        if name in out:
            continue
        out[name] = p
    number_nvme(out)
    for name, p in out.items():
        ctrl = controller_name(p.pop("full_pci"))
        out[name] = {**p, "controller": ctrl, "label": port_label(p, ctrl)}
    return out


def number_nvme(ports: dict[str, dict]) -> None:
    """Each NVMe drive is its own controller and Linux calls every one of them "nvme-1": number the M.2 slots
    1, 2, 3... by their PCI address instead (fixed by the board's wiring), so each drive has its own place."""
    slots = sorted({p["full_pci"] for p in ports.values() if p["kind"] == "nvme"})
    for p in ports.values():
        if p["kind"] == "nvme":
            p["n"] = slots.index(p["full_pci"]) + 1


def list_disks() -> list[dict]:
    if DEV:
        used = {d for p in load_pools() for d in p["disks"]}
        if os.environ.get("CYN_MOCK_FOREIGN"):
            used |= {d for f in foreign_pools() for d in f["disks"]}
        return [{**d, "in_use": d["in_use"] or d["name"] in used} for d in MOCK_DISKS]
    out = read_only(["lsblk", "-J", "-b", "-o", "NAME,PATH,SIZE,MODEL,SERIAL,ROTA,TYPE,MOUNTPOINT,FSTYPE,TRAN,HOTPLUG"])
    disks = []
    ports = drive_ports()
    for d in json.loads(out or '{"blockdevices":[]}')["blockdevices"]:
        test_loop = os.environ.get("CYN_TEST_LOOP") == "1" and d.get("type") == "loop"
        if not test_loop and (d.get("type") != "disk" or d["name"].startswith(("loop", "zram", "sr"))):
            continue
        if d.get("tran") == "usb":
            continue   # external drives are handled by External Devices, never offered for pools
        children = d.get("children") or []
        mounts = _mounts(d)
        disks.append({
            "name": d["name"], "path": d["path"], "size": int(d["size"]),
            "model": (d.get("model") or "").strip(), "serial": d.get("serial"),
            "rota": bool(d.get("rota")),
            "in_use": bool(children) or bool(d.get("fstype")),
            "system": any(m in ("/", "/boot", "/boot/efi") for m in mounts if m),
            "port": ports.get(d["name"]),
            "zoned": _zoned(d["name"]),
        })
    return disks


ZONED_WHY = ("{name} is a host-managed SMR drive (zoned): it only takes writes in strict order, so it can't be part of "
             "a RAID pool with other drives. Build the pool from the other drives - it can be an archive pool of its own "
             "(Create, then pick only this drive).")


def _zoned(name: str) -> str:
    """"host-managed" for drives that only take writes in order (zoned SMR, e.g. HGST Ultrastar HC620 "HSH72...") -
    no partitions, no RAID, no ordinary file system on them; "host-aware" / "" otherwise."""
    try:
        z = open(f"/sys/block/{name}/queue/zoned").read().strip()
    except OSError:
        return ""
    return "" if z == "none" else z


@router.get("/disks")
def disks(_=Depends(current_user)):
    """usage: system | pool (member of a pool here) | foreign (has data from elsewhere) | free"""
    pooled = _pooled_disks()
    out = []
    for d in list_disks():
        usage = ("system" if d["system"] else "pool" if d["name"] in pooled else "zoned" if d.get("zoned") == "host-managed"
                 else "foreign" if d["in_use"] else "free")
        out.append({**d, "usage": usage, "pool": pooled.get(d["name"])})
    return out


LOCATING: dict[str, dict] = {}            # drive name -> {"until": t, "stop": Event}
LOCATE_MAX = 180


def _rebuilding(name: str) -> bool:
    """A resync/rebuild/check is running on an array that uses this drive (reading it then would slow that)."""
    try:
        with open("/proc/mdstat") as f:
            text = f.read()
    except OSError:
        return False
    for block in text.split("\n\n"):
        if re.search(r"(resync|recovery|reshape|check)\s*=", block) and re.search(rf"\b{re.escape(name)}(p?\d+)?\[", block):
            return True
    return False


def _locate_reads(dev: str, until: float, stop) -> None:
    """Read 1 MiB blocks from all over the drive: its light flickers and you can feel and hear it seek."""
    import random
    try:
        fd = os.open(dev, os.O_RDONLY)
    except OSError:
        return
    try:
        size = os.lseek(fd, 0, os.SEEK_END)
        blocks = max(1, size // (1 << 20) - 1)
        while time.time() < until and not stop.is_set():
            off = random.randrange(blocks) << 20
            try:
                os.posix_fadvise(fd, off, 1 << 20, os.POSIX_FADV_DONTNEED)
                os.pread(fd, 1 << 20, off)
            except OSError:
                time.sleep(0.2)
    finally:
        os.close(fd)


@router.post("/disks/{name}/locate")
def locate(name: str, seconds: int = 60, _=Depends(require_admin)):
    """Find this drive in the case: read from it (never write) for a while, so it stands out."""
    import threading
    if not re.fullmatch(r"[a-z0-9]+", name) or name not in {d["name"] for d in list_disks()}:
        raise HTTPException(404, "no such drive")
    if not DEV and _rebuilding(name):
        raise HTTPException(409, "This drive's array is rebuilding or being checked - try again when that is done.")
    seconds = max(10, min(LOCATE_MAX, seconds))
    old = LOCATING.get(name)
    if old:
        old["stop"].set()
    ev = threading.Event()
    until = time.time() + seconds
    LOCATING[name] = {"until": until, "stop": ev}
    if not DEV:
        threading.Thread(target=_locate_reads, args=(f"/dev/{name}", until, ev), daemon=True).start()
    return {"ok": True, "until": until, "seconds": seconds}


@router.delete("/disks/{name}/locate")
def locate_stop(name: str, _=Depends(require_admin)):
    old = LOCATING.pop(name, None)
    if old:
        old["stop"].set()
    return {"ok": True}


@router.get("/disks/{name}/smart")
def smart(name: str, let_sleep: bool = False, _=Depends(require_admin)):
    """let_sleep: don't wake a drive that has spun down (background checks); returns asleep=True."""
    if DEV:
        return {"supported": True, "passed": True, "temperature": 34, "power_on_hours": 12034, "reallocated": 0,
                "counters": {"reallocated": 0, "pending": 0, "crc_errors": 0}}
    if not re.fullmatch(r"[a-z0-9]+", name):
        raise HTTPException(400, "bad drive name")
    r = subprocess.run(["smartctl", "-j", "-a", *(["-n", "standby"] if let_sleep else []), f"/dev/{name}"],
                       capture_output=True, text=True, timeout=60)
    data = json.loads(r.stdout or "{}")
    if let_sleep and r.returncode == 2 and "smart_status" not in data:
        return {"supported": True, "asleep": True, "passed": None}
    if "smart_status" not in data:
        return {"supported": False, "passed": None}
    attrs = {a["id"]: a["raw"]["value"] for a in data.get("ata_smart_attributes", {}).get("table", [])}
    # self-tests: ATA log, or NVMe log
    tests = data.get("ata_smart_self_test_log", {}).get("standard", {}).get("table", []) or \
        data.get("nvme_self_test_log", {}).get("table", [])
    last = None
    if tests:
        t = tests[0]
        st = t.get("status", {}) if isinstance(t.get("status"), dict) else {}
        last = {"type": (t.get("type", {}) or {}).get("string") or (t.get("self_test_code", {}) or {}).get("string", "test"),
                "passed": st.get("passed", (t.get("self_test_result", {}) or {}).get("value", 0) == 0),
                "result": st.get("string") or (t.get("self_test_result", {}) or {}).get("string", ""),
                "hours": t.get("lifetime_hours") or t.get("power_on_hours")}
    run_st = data.get("ata_smart_data", {}).get("self_test", {}).get("status", {})
    running = run_st.get("remaining_percent") if run_st.get("value", 0) >> 4 == 0xF else None
    return {
        "supported": True,
        "passed": data.get("smart_status", {}).get("passed"),
        "temperature": data.get("temperature", {}).get("current"),
        "power_on_hours": data.get("power_on_time", {}).get("hours"),
        "reallocated": attrs.get(5),
        # the warning signs whose trend Forecasts follows (forecast.py)
        "counters": {k: v for k, v in {
            "reallocated": attrs.get(5), "reported_uncorrect": attrs.get(187), "pending": attrs.get(197),
            "offline_uncorrectable": attrs.get(198), "crc_errors": attrs.get(199),
            "media_errors": data.get("nvme_smart_health_information_log", {}).get("media_errors"),
            "percentage_used": data.get("nvme_smart_health_information_log", {}).get("percentage_used"),
            "available_spare": data.get("nvme_smart_health_information_log", {}).get("available_spare"),
        }.items() if isinstance(v, int)},
        "last_test": last,
        "test_running_remaining_pct": running,
    }


class SmartTest(BaseModel):
    test: str = "short"     # short (~2 min) | long (hours)


@router.post("/disks/{name}/smart-test")
def smart_test(name: str, body: SmartTest, _=Depends(require_admin)):
    if body.test not in ("short", "long"):
        raise HTTPException(400, "test must be short or long")
    if not re.fullmatch(r"[a-z0-9]+", name) or name not in {d["name"] for d in list_disks()}:
        raise HTTPException(404, "no such drive")
    if DEV:
        return {"ok": True, "message": "Test started (dev)"}
    r = subprocess.run(["smartctl", "-t", body.test, f"/dev/{name}"], capture_output=True, text=True)
    if r.returncode & 0b11 or "not supported" in r.stdout.lower():
        raise HTTPException(400, f"{name} can't run self-tests (virtual disks and some USB enclosures don't support them)")
    wait = next((ln.strip() for ln in r.stdout.splitlines() if "Please wait" in ln), "")
    return {"ok": True, "message": f"{body.test.capitalize()} test started on {name}. {wait}"}


@router.get("/pools")
def pools(_=Depends(current_user)):
    result = []
    for p in load_pools():
        usage = {"total": 0, "used": 0}
        if not DEV and os.path.ismount(p["mount"]):
            st = os.statvfs(p["mount"])
            usage = {"total": st.f_blocks * st.f_frsize, "used": (st.f_blocks - st.f_bfree) * st.f_frsize}
        elif DEV:
            usage = {"total": p.get("mock_total", 0), "used": p.get("mock_total", 0) // 3}
        status = "healthy"
        for a in ([] if DEV else p.get("arrays", [])):
            md = read_only(["mdadm", "--detail", a["md"]])
            state = next((ln.split(":", 1)[1] for ln in md.splitlines() if ln.strip().startswith("State :")), "")
            if not md.strip():
                status = "not available"
                break
            if any(w in state for w in ("recovering", "resyncing", "reshaping")):
                # resync = first sync after creation (pool usable) | recovery = drive replaced | reshape = growing
                word = "rebuilding" if "recovering" in state else "expanding" if "reshaping" in state else "optimizing"
                progress = next((ln.split(":", 1)[1].strip() for ln in md.splitlines()
                                 if "Rebuild Status" in ln or "Reshape Status" in ln or "Resync Status" in ln), "")
                left = sync_time_left(os.path.basename(os.path.realpath(a["md"])))
                status = (f"{word} ({progress.split()[0]}{', ' + left + ' left' if left else ''})" if progress else word)
                if word == "rebuilding":
                    break
            elif "degraded" in state or "FAILED" in state or "inactive" in state:
                status = "degraded"
                break
        if not DEV and status == "healthy" and not os.path.ismount(p["mount"]):
            status = "not available"          # (arrays didn't start, or the volume isn't mounted - never "healthy")
        if p.get("cache") and not DEV and status == "healthy":
            cstate = _md_info(p["cache"]["md"])["state"]
            if any(w in cstate for w in ("degraded", "FAILED", "inactive")):
                status = "SSD cache degraded"
        roles = {} if DEV else pool_roles(p)
        spares = sorted(d for d, r in roles.items() if r == "spare") if roles else p.get("dev_spares", [])
        failed = sorted(d for d, r in roles.items() if r == "failed")
        result.append({**p, **usage, "status": status, "disks": pool_disks(p), "spares": spares, "failed": failed,
                       "cache": cache_stats(p)})
    return result


class PoolCreate(BaseModel):
    raid: str                  # basic | raid0 | raid1 | raid5 | raid6 | raid10 | shr | shr2
    disks: list[str]
    label: str = ""
    fs: str = "btrfs"          # btrfs (snapshots, checksums, compression) | ext4


def mdadm_conf_lines(scan: str) -> list[str]:
    """ARRAY lines for mdadm.conf from `mdadm --detail --scan` (pure; unit tested).
    Only ARRAY lines (mdadm prints warnings on stdout too), and our arrays always under their
    plain name - /dev/md/cyn1t2, never /dev/md/<hostname>:cyn1t2 - so device names stay the
    same across reboots and after the NAS is renamed.
    One line per array (the same array can be listed twice, under /dev/md/<name> and /dev/mdNNN), and
    no spares=N: that count changes whenever a drive is added or comes back, and a stale count in the
    file must never stand in the way of assembling the array at boot."""
    out, seen = [], set()
    for ln in scan.splitlines():
        if not ln.startswith("ARRAY "):
            continue
        if not (re.match(r"ARRAY /dev/md/(?:[^ /:]+:)?cyn\d+[a-z]\d*\b", ln) or re.search(r"\bname=(?:\S+:)?cyn\d+[a-z]\d*\b", ln)):
            continue                    # (only this NAS's arrays - never another NAS's drives that happen to be running)
        ln = re.sub(r"^ARRAY /dev/md/[^ /:]+:(cyn\d+[a-z]\d*)\b", r"ARRAY /dev/md/\1", ln)
        ln = re.sub(r" spares=\d+", "", ln)
        uuid = re.search(r"UUID=(\S+)", ln)
        key = uuid.group(1) if uuid else ln
        if key in seen:
            continue
        seen.add(key)
        out.append(ln)
    return out


def _save_mdadm_conf(initramfs: bool = False) -> None:
    """Rewrite the ARRAY lines of mdadm.conf (keeping the rest) so arrays assemble at boot."""
    if DEV:
        return
    scan = subprocess.run(["mdadm", "--detail", "--scan"], capture_output=True, text=True).stdout
    lines = mdadm_conf_lines(scan)
    try:
        keep = [ln for ln in open("/etc/mdadm/mdadm.conf").read().splitlines()
                if not ln.startswith("ARRAY") and not ln.startswith("mdadm:")]
    except OSError:
        keep = []
    write_atomic("/etc/mdadm/mdadm.conf.new", "\n".join(keep + lines) + "\n")
    os.replace("/etc/mdadm/mdadm.conf.new", "/etc/mdadm/mdadm.conf")
    # the plain name must work right now too, not only after the next boot
    for ln in lines:
        m = re.match(r"ARRAY (/dev/md/cyn\d+[a-z]\d*) .*UUID=(\S+)", ln)
        if not m or os.path.exists(m.group(1)):
            continue
        for dev in glob.glob("/dev/md[0-9]*"):
            if m.group(2) in subprocess.run(["mdadm", "--detail", "--export", dev], capture_output=True, text=True).stdout:
                os.makedirs("/dev/md", exist_ok=True)
                os.symlink(os.path.relpath(dev, "/dev/md"), m.group(1))
                break
    if initramfs:
        run(["update-initramfs", "-u"], check=False)
        os.sync()                                        # (a half-written start-up image stops the NAS starting)


def _blank(md: str) -> None:
    """A new array built on drives that were in an earlier pool can expose that pool's old LVM
    label at the same offset - LVM then sees a duplicate of a live volume and refuses. Blank the
    start of the new array (and drop old signatures) before LVM looks at it."""
    if DEV:
        return
    run(["wipefs", "-a", md], check=False)
    run(["dd", "if=/dev/zero", f"of={md}", "bs=1M", "count=16", "oflag=direct", "status=none"], check=False)
    run(["pvscan", "--cache"], check=False)


def _part(dev: str, n: int) -> str:
    return f"{dev}p{n}" if dev[-1].isdigit() else f"{dev}{n}"


def recent_io_errors_text(name: str, label: str, lines: list[str]) -> str:
    """The message when a drive's new partitions don't show up and the kernel logged errors for it. (pure)"""
    n = len(lines)
    return (f"{label} gave {n} read/write error{'s' if n != 1 else ''} while it was being prepared, so the system "
            f"couldn't use it. The drive - or its cable or port - is most likely failing. Leave {name} out of the pool "
            f"(or try it on another cable and port), and check its health in Storage Manager > Drives. "
            f"Latest: {lines[-1][:200]}")


def _recent_io_errors(dev: str, minutes: int = 15) -> str:
    """A plain explanation if the kernel logged I/O errors for this drive in the last few minutes ("" if none)."""
    name = os.path.basename(dev)
    try:
        from . import diskerrors, myhw
        hits = diskerrors.parse_kernel(diskerrors._journal(time.time() - minutes * 60))
        port = (myhw.where(name).split("(", 1) + [""])[1].rstrip(")")        # ("SATA 9")
        mine = [h["line"] for h in hits if re.sub(r"(?<=[a-z])\d+$|(?<=\d)p\d+$", "", h["dev"]) == name
                or (port and h["dev"].startswith("ata") and myhw.where(h["dev"]).endswith(f"({port})"))]
        return recent_io_errors_text(name, myhw.where(name), mine) if mine else ""
    except Exception:  # noqa: BLE001
        return ""


def _wait_for_parts(dev: str, nums: list[int], timeout: float = 30) -> None:
    """Wait until the kernel shows the new partitions. Drives that held old arrays can be slow to let go of
    their old partition table: ask again (partprobe, then partx) until they appear, or say why not."""
    if DEV:
        return
    end, why = time.monotonic() + timeout, ""
    while True:
        missing = [_part(dev, n) for n in nums if not os.path.exists(_part(dev, n))]
        if not missing:
            return
        if time.monotonic() > end:
            sick = _recent_io_errors(dev)
            if sick:
                raise RuntimeError(sick)
            raise RuntimeError(f"{os.path.basename(dev)}: the system did not pick up its new partitions "
                               f"({', '.join(missing)}){': ' + why if why else ''}. Restart the NAS and try again.")
        r = subprocess.run(["partprobe", dev], capture_output=True, text=True)
        why = (r.stderr or "").strip().splitlines()[-1] if r.returncode and r.stderr.strip() else why
        subprocess.run(["partx", "-u", dev], capture_output=True)
        subprocess.run(["udevadm", "settle", "--timeout=10"], capture_output=True)
        time.sleep(1)


def _free_disks(names: list[str], zoned_alone: bool = False) -> dict[str, dict]:
    known = {d["name"]: d for d in list_disks()}
    pooled = _pooled_disks()
    for name in names:
        if name not in known:
            raise HTTPException(400, f"unknown disk {name}")
        alone = zoned_alone and len(names) == 1 and known[name].get("zoned") == "host-managed"
        if known[name].get("zoned") == "host-managed" and not alone:
            raise HTTPException(400, ZONED_WHY.format(name=name))
        if known[name]["system"] or name in pooled or (known[name]["in_use"] and not alone):
            raise HTTPException(400, f"disk {name} is in use")
    return {n: known[n] for n in names}


@router.post("/plan")
def plan_preview(body: PoolCreate, _=Depends(current_user)):
    """Capacity preview for a layout, plus a comparison of every layout for the selected disks."""
    known = {d["name"]: d["size"] for d in list_disks()}
    sizes = {d: known[d] for d in body.disks if d in known}
    result = {"compare": raidplan.compare(sizes) if sizes else []}
    try:
        p = raidplan.plan(body.raid, sizes)
        result["plan"] = {"usable": p.usable_bytes, "raw": p.raw_bytes, "tolerance": p.tolerance,
                          "warnings": p.warnings,
                          "tiers": [{"level": t.level, "members": t.members, "usable": t.usable_mib * raidplan.MiB}
                                    for t in p.tiers]}
    except ValueError as e:
        result["error"] = str(e)
    return result


POOL_JOBS: dict[str, dict] = {}
CREATE_STEPS = ["Preparing drives", "Building RAID arrays", "Updating boot configuration",
                "Creating the volume", "Creating the file system", "Mounting"]


@router.post("/pools")
def create_pool(body: PoolCreate, _=Depends(require_admin)):
    """Validates, then builds the pool in the background (minutes); poll /api/storage/jobs/<id>."""
    if body.fs not in ("btrfs", "ext4"):
        raise HTTPException(400, "filesystem must be btrfs or ext4")
    disks = _free_disks(body.disks, zoned_alone=True)
    zoned = any(d.get("zoned") == "host-managed" for d in disks.values())
    if zoned and (body.fs != "btrfs" or body.raid != "basic"):
        raise HTTPException(400, "a host-managed SMR drive becomes an archive pool on its own: Basic, with Btrfs "
                                 "(the only file system that writes in the order such a drive needs)")
    try:
        p = raidplan.plan(body.raid, {n: d["size"] for n, d in disks.items()})
    except ValueError as e:
        raise HTTPException(400, str(e))
    if any(j["state"] == "running" for j in POOL_JOBS.values()):
        raise HTTPException(409, "another storage pool is being created - wait for it to finish")
    import secrets
    import threading
    jid = secrets.token_hex(4)
    job = {"id": jid, "state": "running", "steps": CREATE_STEPS, "step": 0, "error": None, "pool": None,
           "started": time.time()}
    POOL_JOBS[jid] = job

    def work():
        try:
            job["pool"] = (_build_zoned_pool if zoned else _build_pool)(body, p, job)
            job["state"] = "done"
        except HTTPException as e:
            job.update(state="failed", error=e.detail)
            _undo_failed_pool(job.get("made"))
        except Exception as e:
            job.update(state="failed", error=str(e))
            _undo_failed_pool(job.get("made"))
        job["finished"] = time.time()

    threading.Thread(target=work, daemon=True).start()
    return {"job": jid}


@router.get("/jobs/{jid}")
def pool_job(jid: str, _=Depends(current_user)):
    j = POOL_JOBS.get(jid)
    if not j:
        raise HTTPException(404, "no such job")
    return j


def _undo_failed_pool(made: dict | None) -> None:
    """A pool that failed half-way: take down what was built so the drives are free again."""
    if not made or DEV:
        return
    subprocess.run(["umount", made["mount"]], capture_output=True)
    if made.get("zoned"):
        for d in made["disks"]:
            run(["blkzone", "reset", f"/dev/{d}"], check=False)
        return
    run(["vgremove", "-ff", "-y", made["vg"]], check=False)
    for md in made["mds"]:
        run(["pvremove", "-ff", "-y", md], check=False)
        run(["mdadm", "--stop", md], check=False)
    for d in made["disks"]:
        try:
            _scrub_disk(f"/dev/{d}")
        except Exception as e:
            print(f"cleanup of {d} failed:", e)
    _save_mdadm_conf()


def _build_pool(body: "PoolCreate", p, job: dict) -> dict:
    def step(i):
        job["step"] = i
        if DEV:
            time.sleep(0.7)   # let the progress view be seen in dev mode

    pools = load_pools()
    n = max([x["id"] for x in pools], default=0) + 1
    mount, vg = f"/volume{n}", f"vg_cyn{n}"

    # 1. partition every disk: one GPT partition per tier it belongs to (type FD00 = Linux RAID)
    step(0)
    # (from here on a failure wipes the drives again, so they show up as free for the next try - not "still hold data")
    job["made"] = {"vg": vg, "mds": [], "disks": list(body.disks), "mount": mount}
    for name in body.disks:
        dev = f"/dev/{name}"
        _scrub_disk(dev)
        for i, t in enumerate(p.tiers, start=1):
            if name in t.members:
                end = "0" if t.size_mib == 0 else f"{t.start_mib + t.size_mib - 1}M"
                run(["sgdisk", "-n", f"{i}:{t.start_mib}M:{end}", "-t", f"{i}:FD00",
                     "-c", f"{i}:cyn{n}-t{i}", dev])
        run(["partprobe", dev], check=False)
    run(["udevadm", "settle"], check=False)
    for name in body.disks:
        _wait_for_parts(f"/dev/{name}", [i for i, t in enumerate(p.tiers, start=1) if name in t.members])

    # 2. one md array per tier
    step(1)
    arrays = []
    for i, t in enumerate(p.tiers, start=1):
        md = f"/dev/md/cyn{n}t{i}"
        parts = [_part(f"/dev/{m}", i) for m in t.members]
        run(["mdadm", "--create", md, "--run", "--force", "--metadata=1.2", "--homehost=<none>", f"--level={t.level}",
             f"--raid-devices={len(parts)}", *(["--bitmap=internal"] if t.level in ("1", "5", "6", "10") else []),
             f"--name=cyn{n}t{i}", *parts])
        arrays.append({"md": md, "level": t.level, "members": t.members, "part": i})
        job["made"] = {"vg": vg, "mds": [a["md"] for a in arrays], "disks": list(body.disks), "mount": mount}
    step(2)
    _save_mdadm_conf(initramfs=True)

    # 3. LVM joins the tier arrays into one volume (lets SHR volumes grow later)
    step(3)
    mds = [a["md"] for a in arrays]
    for md in mds:
        _blank(md)
    run(["pvcreate", "-ff", "-y", *mds])
    run(["vgcreate", vg, *mds])
    run(["lvcreate", "-y", "-l", "100%FREE", "-n", "data", vg])
    lv = f"/dev/{vg}/data"

    # 4. filesystem
    step(4)
    label = (body.label or f"volume{n}")[:15]
    if body.fs == "btrfs":
        run(["mkfs.btrfs", "-f", "-L", label, lv])
        opts = "defaults,noatime,compress=zstd:3,space_cache=v2"
    else:
        run(["mkfs.ext4", "-F", "-L", label, lv])
        opts = "defaults,noatime"
    step(5)
    run(["mkdir", "-p", mount])
    guard_mountpoint(mount)
    uuid = run(["blkid", "-s", "UUID", "-o", "value", lv]).strip()
    run(["sh", "-c", f"echo 'UUID={uuid} {mount} {body.fs} {opts},nofail 0 0' >> /etc/fstab"])
    run(["systemctl", "daemon-reload"], check=False)
    run(["mount", mount])

    pool = {"id": n, "label": body.label or f"Volume {n}", "raid": body.raid, "fs": body.fs,
            "disks": body.disks, "arrays": arrays, "vg": vg, "lv": lv, "mount": mount, "uuid": uuid,
            "tolerance": p.tolerance, "mock_total": p.usable_bytes}
    pools = load_pools()
    pools.append(pool)
    save_pools(pools)
    write_pool_meta(pool)
    job["step"] = len(CREATE_STEPS)
    return pool


def zoned_mkfs_args(dev: str, label: str, dup: bool = True) -> list[str]:
    """mkfs for a host-managed SMR drive: Btrfs on the whole drive (no partitions, no RAID, no LVM - it writes in
    zone order, which nothing in between would keep). Metadata twice (dup) so a bad spot doesn't lose the folder tree;
    data once. btrfs-progs sees the zones itself and resets them (pure; unit tested)."""
    return ["mkfs.btrfs", "-f", "-L", label[:15], "-d", "single", "-m", "dup" if dup else "single", dev]


def _build_zoned_pool(body: "PoolCreate", p, job: dict) -> dict:
    """An archive pool: one host-managed SMR drive, Btrfs in zoned mode straight on it."""
    def step(i):
        job["step"] = i
        if DEV:
            time.sleep(0.7)

    pools = load_pools()
    n = max([x["id"] for x in pools], default=0) + 1
    mount, name = f"/volume{n}", body.disks[0]
    dev = f"/dev/{name}"
    step(0)
    job["made"] = {"vg": None, "mds": [], "disks": [name], "mount": mount, "zoned": True}
    if not DEV:
        _refuse_if_in_use(dev)
        run(["blkzone", "reset", dev], check=False)      # (every zone empty again: old data and signatures gone)
        run(["wipefs", "-a", dev], check=False)
    step(4)
    label = (body.label or f"volume{n}")[:15]
    try:
        run(zoned_mkfs_args(dev, label))
    except Exception:  # noqa: BLE001 - an older kernel/btrfs-progs without dup metadata on zones
        run(zoned_mkfs_args(dev, label, dup=False))
    step(5)
    run(["mkdir", "-p", mount])
    guard_mountpoint(mount)
    uuid = run(["blkid", "-s", "UUID", "-o", "value", dev]).strip() if not DEV else f"dev-zoned-{n}"
    opts = "defaults,noatime,compress=zstd:3"
    run(["sh", "-c", f"echo 'UUID={uuid} {mount} btrfs {opts},nofail 0 0' >> /etc/fstab"])
    run(["systemctl", "daemon-reload"], check=False)
    run(["mount", mount])
    pool = {"id": n, "label": body.label or f"Archive {n}", "raid": "basic", "fs": "btrfs", "disks": [name],
            "arrays": [], "vg": None, "lv": dev, "mount": mount, "uuid": uuid, "tolerance": 0, "zoned": True,
            "mock_total": p.usable_bytes}
    pools = load_pools()
    pools.append(pool)
    save_pools(pools)
    write_pool_meta(pool)
    job["step"] = len(CREATE_STEPS)
    return pool


def parse_finish(mdstat: str, md: str) -> str:
    """The kernel's estimate for an array's sync from /proc/mdstat ('finish=373.4min') as '6 h' (pure; unit tested)."""
    block = re.search(rf"^{re.escape(md)} :.*?(?=^\S|\Z)", mdstat, re.M | re.S)
    m = re.search(r"finish=([\d.]+)min", block.group(0)) if block else None
    if not m:
        return ""
    mins = float(m.group(1))
    if mins < 60:
        return f"{max(1, round(mins))} min"
    if mins < 48 * 60:
        return f"{round(mins / 60)} h"
    return f"{round(mins / 1440)} days"


def sync_time_left(md: str) -> str:
    try:
        return parse_finish(open("/proc/mdstat").read(), md)
    except OSError:
        return ""


def md_tune_soon() -> None:
    """A rebuild just started (a drive was added): give it its speed now, not at the next health check."""
    if DEV or not os.path.exists("/usr/lib/cairnstone/md-tune"):
        return
    subprocess.Popen(["sh", "-c", "sleep 5; for m in /sys/block/md*; do /usr/lib/cairnstone/md-tune ${m##*/}; done"],
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)


RAID_SPEED_FILE = "/etc/cairnstone/raid-sync-speed"


def raid_sync_speed() -> str:
    try:
        return open(RAID_SPEED_FILE).read().strip() or "low"
    except OSError:
        return "low"


def cache_chunk_kib(size: int) -> int:
    """dm-cache allows at most 1,000,000 chunks, and LVM's default chunk (64 KiB) covers only ~60 GB:
    the chunk size (a power of two, from 64 KiB) that keeps a cache of `size` bytes within that, with
    room for the cache's own metadata (pure; unit tested)."""
    kib = 64
    while size / (kib * 1024) > 900_000:
        kib *= 2
    return kib


def _grow_when_reshaped(pool: dict) -> None:
    """md only exposes new capacity after the reshape completes (hours on big drives), so a
    background systemd job waits for it, then grows PV -> LV -> filesystem."""
    mds = " ".join(a["md"] for a in pool["arrays"])
    fs_grow = (f"btrfs filesystem resize max {pool['mount']}" if pool.get("fs", "btrfs") == "btrfs"
               else f"resize2fs {pool['lv']}")
    vg, c = pool.get("vg"), pool.get("cache")
    # a cached volume is detached from its SSD cache while it grows, then re-attached
    uncache = f"lvconvert -y --splitcache {vg}/data; " if c else ""
    recache = (f"; lvconvert -y --type cache --cachevol {vg}/cache --cachemode {c['mode']} "
               f"--chunksize {c.get('chunk_kib') or cache_chunk_kib(int(c.get('size') or 0))}k {vg}/data") if c else ""
    script = (f"for md in {mds}; do mdadm --wait $md; done; "
              f"for md in {mds}; do pvresize $md; done; {uncache}"
              f"lvextend -l +100%FREE {pool['lv']} {' '.join(a['md'] for a in pool['arrays'])} || true; {fs_grow}{recache}")
    run(["systemd-run", f"--unit=cyn-grow-pool{pool['id']}-{int(time.time())}", "--collect",
         "--description", f"Cairnstone: grow {pool['label']} after reshape", "sh", "-c", script])


def _refuse_if_in_use(dev: str) -> None:
    """Last line of defence before wiping: the drive and its partitions must not be held by an
    active md array, LVM or dm device, and nothing on it may be mounted. (Drive names change
    between boots, so a stale name must never be able to wipe a working pool member.)"""
    name = os.path.basename(os.path.realpath(dev))
    parts = [name] + [p for p in os.listdir(f"/sys/class/block/{name}") if p.startswith(name)] if os.path.isdir(f"/sys/class/block/{name}") else [name]
    for p in parts:
        holders = os.listdir(f"/sys/class/block/{p}/holders") if os.path.isdir(f"/sys/class/block/{p}/holders") else []
        if holders:
            raise HTTPException(409, f"refusing to erase {name}: {p} is in use by {', '.join(holders)}")
    mounted = read_only(["lsblk", "-ln", "-o", "MOUNTPOINT", dev]).split()
    if mounted:
        raise HTTPException(409, f"refusing to erase {name}: mounted at {mounted[0]}")


def _scrub_disk(dev: str) -> None:
    """Erase RAID/filesystem signatures on every partition, then the partition table.
    Order matters: if only the table is wiped, re-creating partitions at the same offsets
    brings the old md superblocks back and udev re-adds them to arrays on its own."""
    if not DEV:
        _refuse_if_in_use(dev)
    out = subprocess.run(["lsblk", "-ln", "-o", "PATH,TYPE", dev], capture_output=True, text=True).stdout if not DEV else ""
    for line in out.splitlines():
        path, typ = (line.split() + [""])[:2]
        if typ == "part":
            run(["mdadm", "--zero-superblock", "--force", path], check=False)
            run(["wipefs", "-a", path], check=False)
    run(["wipefs", "-a", dev])
    run(["sgdisk", "--zap-all", dev])
    run(["partprobe", dev], check=False)
    run(["udevadm", "settle"], check=False)


def pick_layout(new_sectors: int, members: list[tuple[str, dict]], need: set[int]) -> tuple[str, set[int]] | None:
    """Which pool drive's partition layout to copy onto a new drive, and which of its partitions
    to keep (pure). members: (name, {part: (start, size)}) in sectors, largest drive first.
    Partitions that don't fit (with the GPT backup) are left out; every partition in `need` has
    to fit. The layout that keeps the most partitions wins, so the drive joins all tiers it can."""
    best = None
    for name, parts in members:
        keep = {n for n, (s, z) in parts.items() if s + z + 34 <= new_sectors}
        if need <= keep and (best is None or len(keep) > len(best[1])):
            best = (name, keep)
    return best


def _md_degraded(md: str) -> bool:
    if DEV or not md:
        return False
    try:
        with open(f"/sys/block/{os.path.basename(os.path.realpath(md))}/md/degraded") as f:
            return int(f.read().strip() or 0) > 0
    except (OSError, ValueError):
        return False


def _clone_layout(pool: dict, disk: str, need: set[int] | None = None) -> tuple[str, set[int]]:
    """Partition a free disk like a working member of the pool. Returns (/dev/<disk>, the
    partition numbers it got). `need`: partitions it must have (default: one for every tier).
    Like Synology, a drive only has to be big enough for the tiers it has to join - e.g. a 4 TB
    drive can take a failed 3 TB drive's place in a pool whose largest drive is 8 TB."""
    new = _free_disks([disk])[disk]
    sizes = {d["name"]: d["size"] for d in list_disks()}
    members = sorted(pool_disks(pool), key=lambda d: -sizes.get(d, 0))
    if not members:
        raise HTTPException(400, "can't find any working drive of this pool")
    if need is None:
        need = {a["part"] for a in pool["arrays"]}
    if DEV:
        layouts = [(m, {a["part"]: (2048, 1) for a in pool["arrays"]}) for m in members]
    else:
        layouts = [(m, disk_layout(m)["parts"]) for m in members]
    pick = pick_layout(new["size"] // 512, layouts, need)
    if not pick:
        raise HTTPException(400, f"{disk} ({new['size'] / 1e12:.2f} TB) is too small for the parts of the pool it has to hold")
    ref_name, keep = pick
    dev, ref = f"/dev/{disk}", f"/dev/{ref_name}"
    _scrub_disk(dev)
    # (partitions that don't fit are dropped in the same sgdisk call - sgdisk won't write them out)
    drop = "".join(f" -d {n}" for n in sorted(set(dict(layouts)[ref_name]) - keep))
    run(["sh", "-c", f"sgdisk --backup=/run/cyn-pt {ref} && sgdisk --load-backup=/run/cyn-pt{drop} -e {dev} && sgdisk -G {dev}"])
    run(["partprobe", dev], check=False)
    run(["udevadm", "settle"], check=False)
    return dev, keep


class AddDisk(BaseModel):
    disk: str


@router.post("/pools/{pool_id}/add-disk")
def add_disk(pool_id: int, body: AddDisk, _=Depends(require_admin)):
    """Repair a degraded pool or expand it with a new disk.

    Degraded array  -> the new disk's partitions are added and md rebuilds onto them.
    Healthy array   -> the arrays are grown onto the new disk (RAID1->RAID5 for SHR
                       when the third disk arrives), then LVM and the filesystem are grown.
    """
    _native_only(next((x for x in load_pools() if x["id"] == pool_id), {}))
    pools = load_pools()
    pool = next((x for x in pools if x["id"] == pool_id), None)
    if not pool:
        raise HTTPException(404, "no such pool")
    if pool["raid"] in ("raid0", "raid10", "basic"):
        raise HTTPException(400, f"{pool['raid']} pools cannot be expanded in place")
    for a in pool["arrays"]:
        a["members"] = array_members(a["md"]) or a["members"]
    degraded = {a["part"] for a in pool["arrays"] if _md_degraded(a["md"])}
    if degraded:
        need = degraded                                       # (repair: only the tiers missing a drive)
    elif pool["raid"] in ("shr", "shr2"):
        need = {min(a["part"] for a in pool["arrays"])}       # (SHR grows: a smaller drive joins the lower tiers)
    else:
        need = None
    dev, got = _clone_layout(pool, body.disk, need)

    for a in pool["arrays"]:
        if a["part"] not in got:
            continue                                          # (tier beyond this drive's size)
        part = _part(dev, a["part"])
        detail = read_only(["mdadm", "--detail", a["md"]]) if not DEV else ""
        run(["mdadm", "--add", a["md"], part])
        md_tune_soon()
        if "degraded" in detail:
            continue  # rebuild starts automatically
        count = len(a["members"]) + 1
        if pool["raid"] == "shr" and a["level"] == "1" and count >= 3:
            # mdadm converts level and grows in two steps: 2-disk RAID1 -> 2-disk RAID5 -> N disks
            run(["mdadm", "--grow", a["md"], "--level=5"])
            run(["mdadm", "--grow", a["md"], f"--raid-devices={count}"])
            a["level"] = "5"
        elif pool["raid"] == "shr2" and a["level"] == "1" and count >= 4:
            run(["mdadm", "--grow", a["md"], "--level=6"])
            run(["mdadm", "--grow", a["md"], f"--raid-devices={count}"])
            a["level"] = "6"
        elif a["level"] == "1" and pool["raid"] in ("shr", "shr2"):
            run(["mdadm", "--grow", a["md"], f"--raid-devices={count}"])
        elif a["level"] in ("5", "6"):
            run(["mdadm", "--grow", a["md"], f"--raid-devices={count}"])
        a["members"].append(body.disk)

    _grow_when_reshaped(pool)
    pool["disks"] = pool_disks(pool) if not DEV else pool["disks"] + [body.disk]
    _save_mdadm_conf()
    save_pools(pools)
    return {"ok": True, "note": "Reshape runs in the background; the volume stays usable meanwhile."}


@router.post("/pools/{pool_id}/spare")
def add_spare(pool_id: int, body: AddDisk, _=Depends(require_admin)):
    """Hot spare: the drive waits in every tier's array as an md spare. If a drive fails, the kernel
    starts rebuilding onto it immediately - no user action, nothing in Cairnstone has to be running.
    If the pool is already degraded, the rebuild starts right away (same as Repair)."""
    _native_only(next((x for x in load_pools() if x["id"] == pool_id), {}))
    pools_ = load_pools()
    pool = next((x for x in pools_ if x["id"] == pool_id), None)
    if not pool:
        raise HTTPException(404, "no such pool")
    if pool["raid"] in ("raid0", "basic"):
        raise HTTPException(400, "a hot spare needs a pool with redundancy (not Basic or RAID 0)")
    dev, _ = _clone_layout(pool, body.disk)
    for a in pool["arrays"]:
        run(["mdadm", "--add", a["md"], _part(dev, a["part"])])
        md_tune_soon()
    if DEV:
        pool.setdefault("dev_spares", []).append(body.disk)
    _save_mdadm_conf()
    save_pools(pools_)
    return {"ok": True}


class RemoveDisk(BaseModel):
    disk: str


@router.post("/pools/{pool_id}/spare/remove")
def remove_spare(pool_id: int, body: RemoveDisk, _=Depends(require_admin)):
    """Take an idle hot spare out of the pool (only allowed while it is not rebuilding)."""
    pools_ = load_pools()
    pool = next((x for x in pools_ if x["id"] == pool_id), None)
    if not pool:
        raise HTTPException(404, "no such pool")
    if DEV:
        pool["dev_spares"] = [d for d in pool.get("dev_spares", []) if d != body.disk]
        save_pools(pools_)
        return {"ok": True}
    removed = 0
    for a in pool["arrays"]:
        for disk, part, role in member_states(a["md"]):
            if disk != body.disk:
                continue
            if role != "spare":
                raise HTTPException(409, f"{disk} is no longer an idle spare (it is {role}) and can't be removed")
            run(["mdadm", a["md"], "--remove", f"/dev/{part}"])
            removed += 1
    if not removed:
        raise HTTPException(404, f"{body.disk} is not a hot spare of this pool")
    _scrub_disk(f"/dev/{body.disk}")
    _save_mdadm_conf()
    return {"ok": True}


@router.post("/pools/{pool_id}/remove-failed")
def remove_failed(pool_id: int, _=Depends(require_admin)):
    """Detach drives md has marked failed, so they can be pulled and the slot reused."""
    pool = next((x for x in load_pools() if x["id"] == pool_id), None)
    if not pool:
        raise HTTPException(404, "no such pool")
    for a in pool["arrays"]:
        run(["mdadm", a["md"], "--remove", "failed"], check=False)
    _save_mdadm_conf()
    return {"ok": True}


def scrub_status(pool: dict) -> dict:
    """Parsed `btrfs scrub status` (Btrfs pools only)."""
    if pool.get("fs", "btrfs") != "btrfs":
        return {"supported": False}
    if DEV:
        return {"supported": True, "state": "never"}
    out = read_only(["btrfs", "scrub", "status", pool["mount"]])
    info = {"supported": True, "state": "never"}
    for line in out.splitlines():
        k, _, v = line.partition(":")
        k, v = k.strip().lower(), v.strip()
        if k == "status":
            info["state"] = {"finished": "finished", "running": "running", "aborted": "aborted", "interrupted": "aborted"}.get(v, v)
        elif k == "scrub started":
            info["started"] = v
        elif k == "duration":
            info["duration"] = v
        elif k == "error summary":
            info["errors"] = v
        elif k in ("corrected", "uncorrectable") and v.split()[:1] and v.split()[0].isdigit():
            info[k] = int(v.split()[0])
        elif k == "total to scrub":
            info["total"] = v
        elif k == "rate":
            info["rate"] = v
    if "no stats available" in out:
        info["state"] = "never"
    return info


@router.get("/pools/{pool_id}/scrub")
def get_scrub(pool_id: int, _=Depends(current_user)):
    pool = next((p for p in load_pools() if p["id"] == pool_id), None)
    if not pool:
        raise HTTPException(404, "no such pool")
    return {**scrub_status(pool), "schedule": scrub_schedule()}


class ScrubSchedule(BaseModel):
    schedule: str      # off | monthly | quarterly


@router.put("/scrub-schedule")
def put_scrub_schedule(body: ScrubSchedule, _=Depends(require_admin)):
    if body.schedule not in ("off", "monthly", "quarterly"):
        raise HTTPException(400, "schedule must be off, monthly or quarterly")
    from . import settings
    settings.update(scrub_schedule=body.schedule)
    return {"ok": True}


# ---------- routine maintenance: data scrubbing and drive self-tests, on unless switched off ----------
# Neither starts right after an update or a fresh install: the first scrub comes a month after the NAS first ran
# this check, the first long self-test a week after (busy first weeks: copying data in). An explicit "off" stays off.

MAINT = os.path.join(STATE_DIR, "maintenance.json")
DEFAULT_SCRUB = "monthly"
SHORT_EVERY, LONG_EVERY, LONG_FIRST = 7 * 86400, 30 * 86400, 7 * 86400


def scrub_schedule() -> str:
    from . import settings
    return settings.get("scrub_schedule") or DEFAULT_SCRUB


def smart_tests_on() -> bool:
    from . import settings
    return settings.get("smart_tests") != "off"


def _maint() -> dict:
    try:
        with open(MAINT) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def scrub_due(now: float | None = None) -> list[int]:
    """Start scrubs that are due (cairnstone-scrub.timer, daily). At idle disk priority; never on a pool that is
    degraded or rebuilding (it needs all its strength for that)."""
    now = now or time.time()
    days = {"monthly": 30, "quarterly": 91}.get(scrub_schedule())
    started = []
    if not days:
        return started
    m = _maint()
    since = m.setdefault("scrub_since", now)
    write_json(MAINT, m)
    for p in pools():
        if p.get("status") != "healthy":
            continue
        st = scrub_status(p)
        if not st.get("supported") or st.get("state") == "running":
            continue
        last = 0.0
        if st.get("started"):
            import datetime
            try:
                last = datetime.datetime.strptime(" ".join(st["started"].split()), "%a %b %d %H:%M:%S %Y").timestamp()
            except ValueError:
                pass
        if now - max(last, since) > days * 86400:
            run(["btrfs", "scrub", "start", "-c", "3", p["mount"]], check=False)     # (-c 3: idle I/O class)
            started.append(p["id"])
    return started


def smart_due(now: float | None = None, start=None) -> list[str]:
    """Drive self-tests that are due: a short test every week, a long one every month (not both the same day).
    The test runs inside the drive; a failed one is an alert (health.py reads the drive's self-test log)."""
    now = now or time.time()
    if not smart_tests_on():
        return []
    m = _maint()
    recs = m.setdefault("smart", {})
    out = []
    for d in list_disks():
        if not d.get("serial") or not (d.get("in_use") or d.get("system")):
            continue
        r = recs.setdefault(d["serial"], {"since": now})
        kind = None
        if now - max(r.get("long", 0), r["since"] - LONG_EVERY + LONG_FIRST) >= LONG_EVERY - 3600:
            kind = "long"
        elif now - r.get("short", 0) > SHORT_EVERY - 3600:
            kind = "short"
        if kind and (start or _smart_start)(d, kind):
            r[kind] = now
            if kind == "long":
                r["short"] = now                 # (a long test covers the week's short one)
            out.append(f"{d['name']}: {kind}")
    write_json(MAINT, m)
    return out


def upcoming(now: float | None = None) -> dict:
    """When the routine maintenance runs next (the same sums scrub_due and smart_due do; their timer is daily)."""
    import datetime
    now = now or time.time()
    m = _maint()
    out: dict = {"scrub": [], "scrub_schedule": scrub_schedule(), "smart_on": smart_tests_on(), "short": None, "long": None}
    days = {"monthly": 30, "quarterly": 91}.get(scrub_schedule())
    if days:
        since = m.get("scrub_since", now)
        for p in pools():
            st = scrub_status(p) if not DEV else {"supported": True}
            if not st.get("supported"):
                continue
            last = 0.0
            if st.get("started"):
                try:
                    last = datetime.datetime.strptime(" ".join(st["started"].split()), "%a %b %d %H:%M:%S %Y").timestamp()
                except ValueError:
                    pass
            out["scrub"].append({"pool": p["id"], "label": p.get("label"), "running": st.get("state") == "running",
                                 "next": max(now, max(last, since) + days * 86400)})
    if out["smart_on"]:
        recs = m.get("smart", {})
        if recs:
            out["long"] = max(now, min(max(r.get("long", 0), r.get("since", now) - LONG_EVERY + LONG_FIRST) + LONG_EVERY
                                       for r in recs.values()))
            out["short"] = max(now, min(r.get("short", 0) + SHORT_EVERY for r in recs.values()))
        else:
            out["short"], out["long"] = now + 86400, now + LONG_FIRST
    return out


@router.get("/upcoming")
def get_upcoming(_=Depends(current_user)):
    return upcoming()


# ---------- drive speed test: reads only (never writes), a few seconds at the start, middle and end ----------

SPEED: dict[str, dict] = {}
SPEED_SECONDS = 4


def measure_read(path: str, offset: int, seconds: float, block: int = 4 << 20, limit: int | None = None) -> float:
    """MB/s reading straight through from offset (pure enough to test on a file). Direct I/O when the device
    allows it, so the page cache doesn't flatter the number."""
    import mmap
    try:
        fd, direct = os.open(path, os.O_RDONLY | os.O_DIRECT), True
    except OSError:
        fd, direct = os.open(path, os.O_RDONLY), False
    buf = mmap.mmap(-1, block)
    done, t0 = 0, time.monotonic()
    try:
        os.lseek(fd, offset - offset % 4096, os.SEEK_SET)
        while time.monotonic() - t0 < seconds and (limit is None or done < limit):
            if not direct:
                os.posix_fadvise(fd, os.lseek(fd, 0, os.SEEK_CUR), block, os.POSIX_FADV_DONTNEED)
            try:
                n = os.readv(fd, [buf])
            except OSError:
                if not direct:
                    raise
                os.close(fd)
                fd, direct = os.open(path, os.O_RDONLY), False
                os.lseek(fd, offset - offset % 4096 + done, os.SEEK_SET)
                continue
            if n <= 0:
                break
            done += n
    finally:
        os.close(fd)
        buf.close()
    took = max(time.monotonic() - t0, 1e-6)
    return round(done / took / 1e6, 1)


def measure_random(path: str, seconds: float, size: int) -> int:
    """Random 4 KiB reads per second (what databases and many small files feel like)."""
    import random, mmap
    try:
        fd = os.open(path, os.O_RDONLY | os.O_DIRECT)
    except OSError:
        fd = os.open(path, os.O_RDONLY)
    buf = mmap.mmap(-1, 4096)
    blocks, n, t0 = max(1, size // 4096 - 1), 0, time.monotonic()
    try:
        while time.monotonic() - t0 < seconds:
            os.lseek(fd, random.randrange(blocks) * 4096, os.SEEK_SET)
            try:
                os.readv(fd, [buf])
            except OSError:
                break
            n += 1
    finally:
        os.close(fd)
        buf.close()
    return int(n / max(time.monotonic() - t0, 1e-6))


def _speed_run(name: str, path: str, size: int) -> None:
    st = SPEED[name]
    try:
        for key, frac in (("start", 0.0), ("middle", 0.5), ("end", 0.97)):
            st[key] = measure_read(path, int(size * frac), SPEED_SECONDS)
        st["random"] = measure_random(path, SPEED_SECONDS, size)
        st["state"] = "done"
    except OSError as e:
        st.update(state="failed", error=str(e))
    st["finished"] = time.time()


@router.post("/disks/{name}/speedtest")
def speedtest(name: str, _=Depends(require_admin)):
    """Read speed of a drive. Reads only, so it is safe on a drive in use - but the pool is slower meanwhile."""
    import threading
    d = next((x for x in list_disks() if x["name"] == name), None) if re.fullmatch(r"[a-z0-9]+", name) else None
    if not d:
        raise HTTPException(404, "no such drive")
    if SPEED.get(name, {}).get("state") == "running":
        return SPEED[name]
    if not DEV and _rebuilding(name):
        raise HTTPException(409, "This drive's array is rebuilding or being checked - try again when that is done.")
    SPEED[name] = {"state": "running", "started": time.time(), "seconds": SPEED_SECONDS * 4}
    if DEV:
        SPEED[name].update(state="done", start=245.3 if d.get("rota") else 3400.0, middle=201.8 if d.get("rota") else 3390.0,
                           end=118.4 if d.get("rota") else 3380.0, random=140 if d.get("rota") else 14200, finished=time.time())
    else:
        threading.Thread(target=_speed_run, args=(name, d["path"], d["size"]), daemon=True).start()
    return SPEED[name]


@router.get("/disks/{name}/speedtest")
def speedtest_state(name: str, _=Depends(require_admin)):
    return SPEED.get(name) or {"state": "none"}


def _smart_start(d: dict, kind: str) -> bool:
    if DEV:
        return True
    try:
        r = subprocess.run(["smartctl", "-t", kind, d["path"]], capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return "Testing has begun" in r.stdout or "Self-test has begun" in r.stdout or "Please wait" in r.stdout


class SmartSchedule(BaseModel):
    enabled: bool


@router.get("/smart-schedule")
def get_smart_schedule(_=Depends(current_user)):
    return {"enabled": smart_tests_on(), "drives": _maint().get("smart", {})}


@router.put("/smart-schedule")
def put_smart_schedule(body: SmartSchedule, _=Depends(require_admin)):
    from . import settings
    settings.update(smart_tests="on" if body.enabled else "off")
    return {"ok": True}


# ---------- RAID consistency (parity) check: md's own "check", which Debian also runs monthly ----------

def _md_sys(md: str) -> str:
    return f"/sys/block/{os.path.basename(os.path.realpath(md))}/md"


def _rd(path: str) -> str:
    try:
        return open(path).read().strip()
    except OSError:
        return ""


def parse_sync_completed(text: str) -> float | None:
    """'1234 / 5678' -> 0.217 (pure; unit tested)."""
    m = re.fullmatch(r"(\d+)\s*/\s*(\d+)", text.strip())
    return int(m.group(1)) / int(m.group(2)) if m and int(m.group(2)) else None


def last_parity_checks() -> dict[str, str]:
    """md device name -> when its last check finished (from the kernel log)."""
    if DEV:
        return {}
    out = subprocess.run(["journalctl", "-k", "--no-pager", "-o", "short-iso", "-g", r"md: md\d+: (data-)?check done"],
                         capture_output=True, text=True, timeout=30).stdout
    last = {}
    for ln in out.splitlines():
        m = re.search(r"md: (md\d+): (?:data-)?check done", ln)
        if m:
            last[m.group(1)] = ln.split(" ", 1)[0]
    return last


def parity_status(pool: dict) -> dict:
    arrays = []
    if DEV:
        return {"supported": True, "arrays": [{"md": "md126", "level": "raid5", "action": "idle", "progress": None,
                                               "mismatch": 0, "last": "2026-12-06T01:12:40-06:00"}]}
    last = last_parity_checks()
    for a in pool.get("arrays", []):
        sysd = _md_sys(a["md"])
        level = _rd(f"{sysd}/level")
        if not level or level in ("raid0", "linear"):
            continue                                     # (nothing to compare: no redundancy)
        name = os.path.basename(os.path.dirname(sysd))
        arrays.append({"md": name, "level": level, "action": _rd(f"{sysd}/sync_action") or "idle",
                       "progress": parse_sync_completed(_rd(f"{sysd}/sync_completed")),
                       "mismatch": int(_rd(f"{sysd}/mismatch_cnt") or 0), "last": last.get(name)})
    return {"supported": bool(arrays), "arrays": arrays}


class RaidSpeed(BaseModel):
    speed: str          # low | fast


@router.get("/raid-sync-speed")
def get_raid_speed(_=Depends(current_user)):
    return {"speed": raid_sync_speed()}


@router.put("/raid-sync-speed")
def put_raid_speed(body: RaidSpeed, _=Depends(require_admin)):
    if body.speed not in ("low", "fast"):
        raise HTTPException(400, "speed must be low or fast")
    if not DEV:
        os.makedirs(os.path.dirname(RAID_SPEED_FILE), exist_ok=True)
        write_atomic(RAID_SPEED_FILE, body.speed + "\n")
        for m in os.listdir("/sys/block"):
            if m.startswith("md"):
                subprocess.run(["/usr/lib/cairnstone/md-tune", m], capture_output=True)
    return {"ok": True}


@router.get("/pools/{pool_id}/parity")
def get_parity(pool_id: int, _=Depends(current_user)):
    return parity_status(_pool(pool_id))


@router.post("/pools/{pool_id}/parity")
def start_parity(pool_id: int, _=Depends(require_admin)):
    """Read every stripe and compare it with its parity / mirror copy (nothing is changed)."""
    st = parity_status(_pool(pool_id))
    if not st["supported"]:
        raise HTTPException(400, "this pool has no RAID redundancy to check")
    busy = [f"{a['md']} ({a['action']})" for a in st["arrays"] if a["action"] != "idle"]
    if busy:
        raise HTTPException(409, f"busy: {', '.join(busy)} - try again when it has finished")
    if not DEV:
        for a in st["arrays"]:
            with open(f"/sys/block/{a['md']}/md/sync_action", "w") as f:
                f.write("check")
        md_tune_soon()
    return {"ok": True}


@router.delete("/pools/{pool_id}/parity")
def stop_parity(pool_id: int, _=Depends(require_admin)):
    if not DEV:
        for a in parity_status(_pool(pool_id))["arrays"]:
            if a["action"] == "check":
                with open(f"/sys/block/{a['md']}/md/sync_action", "w") as f:
                    f.write("idle")
    return {"ok": True}


@router.post("/pools/{pool_id}/scrub")
def scrub(pool_id: int, _=Depends(require_admin)):
    pool = next((p for p in load_pools() if p["id"] == pool_id), None)
    if not pool:
        raise HTTPException(404, "no such pool")
    run(["btrfs", "scrub", "start", pool["mount"]])
    return {"ok": True}


# ---------- pools and drives from an earlier installation ----------
# A reinstall (or moving the drives to a new box) leaves the md arrays, LVM and file system on the
# drives intact; Linux even assembles the arrays at boot. Such a pool can be imported (DSM calls it
# "Online Assemble"); any drive with data that isn't part of a pool here can be erased instead.

POOL_META = ".cynthology-pool.json"      # on the volume itself, so an import restores name and RAID type
VG_RE = re.compile(r"^vg_cyn(\d+)\Z")
_scanned: list = []
MOCK_FOREIGN = [{"vg": "vg_cyn1", "label": "Volume 1", "raid": "shr", "fs": "btrfs", "size": 17_100_000_000,
                 "disks": ["sda", "sdb", "sdc", "sdd"], "status": "healthy", "tolerance": 1, "importable": True, "why_not": None,
                 "arrays": []}]


def write_pool_meta(pool: dict) -> None:
    if DEV or not os.path.ismount(pool["mount"]):
        return
    try:
        write_json(os.path.join(pool["mount"], POOL_META), {k: pool.get(k) for k in ("label", "raid", "fs", "tolerance")})
    except OSError:
        pass


def _slaves(md: str) -> list[str]:
    d = f"/sys/block/{os.path.basename(os.path.realpath(md))}/slaves"
    return sorted(os.listdir(d)) if os.path.isdir(d) else []


def _part_info(part: str) -> dict:
    disk = os.path.basename(os.path.dirname(os.path.realpath(f"/sys/class/block/{part}")))
    try:
        num = int(open(f"/sys/class/block/{part}/partition").read())
    except (OSError, ValueError):
        num = 0
    return {"part": part, "path": f"/dev/{part}", "disk": disk, "num": num}


def _md_info(md: str) -> dict:
    detail = read_only(["mdadm", "--detail", md])
    field = lambda k: next((ln.split(":", 1)[1].strip() for ln in detail.splitlines() if ln.strip().startswith(k + " :")), "")
    level = field("Raid Level").replace("raid", "")
    parts = [_part_info(p) for p in _slaves(md)]
    name = field("Name").split()[0] if field("Name") else ""
    return {"dev": md, "level": level, "state": field("State"), "devices": int(field("Raid Devices") or 0),
            "name": name, "parts": parts, "tier": parts[0]["num"] if parts else 0,
            "cache": bool(re.search(r"cyn\d+c$", name))}


def _tolerance(a: dict) -> int:
    return {"0": 0, "1": max(a["devices"] - 1, 0), "4": 1, "5": 1, "6": 2, "10": 1}.get(a["level"], 0)


def _guess_raid(arrays: list[dict]) -> str:
    if len(arrays) > 1:
        return "shr2" if any(a["level"] == "6" for a in arrays) else "shr"
    a = arrays[0] if arrays else {"level": "", "devices": 0}
    if a["level"] == "1" and a["devices"] == 1:
        return "basic"
    return f"raid{a['level']}" if a["level"] else "unknown"


def _fstab_set(uuid: str, mount: str, line: str) -> None:
    lines = open("/etc/fstab").read().splitlines()
    keep = [ln for ln in lines if not (ln.split() and (ln.split()[0] == f"UUID={uuid}" or (len(ln.split()) > 1 and ln.split()[1] == mount)))]
    write_atomic("/etc/fstab.new", "\n".join(keep + [line]) + "\n")
    os.replace("/etc/fstab.new", "/etc/fstab")


def _conf_uuids() -> dict[str, str]:
    """/dev/md/<name> -> array UUID, from mdadm.conf."""
    out = {}
    try:
        for ln in open("/etc/mdadm/mdadm.conf"):
            m = re.match(r"ARRAY (/dev/md/\S+) .*UUID=(\S+)", ln)
            if m:
                out[m.group(1)] = m.group(2)
    except OSError:
        pass
    return out


def _md_uuid(dev: str) -> str:
    """UUID of an md device, also when it's inactive (then from a member's superblock)."""
    out = read_only(["mdadm", "--detail", "--export", dev])
    m = re.search(r"^MD_UUID=(\S+)", out, re.M)
    if m:
        return m.group(1)
    for slave in glob.glob(f"/sys/block/{os.path.basename(dev)}/slaves/*"):
        out = read_only(["mdadm", "--examine", "--export", "/dev/" + os.path.basename(slave)])
        m = re.search(r"^MD_UUID=(\S+)", out, re.M)
        if m:
            return m.group(1)
    return ""


def _array_ok(md: str) -> bool:
    real = os.path.realpath(md)
    try:
        state = open(f"/sys/block/{os.path.basename(real)}/md/array_state").read().strip()
    except OSError:
        return False
    return state not in ("inactive", "clear", "")


def assemble_at_boot() -> list[str]:
    """Before the volumes are used at boot (cairnstone-unlock.service): every array of every pool must be
    running. At boot, arrays are put together from whatever drives show up - and a drive that was pulled
    earlier and is back (or an old drive put in again) still carries the array's old metadata. It can grab
    the array first, which then stays "inactive" and the volume isn't mounted. Such an array is stopped and
    assembled again explicitly by its UUID: mdadm then only takes the members that are up to date (the stale
    ones are left out - they show up as free drives) and starts it, degraded if a drive is really missing."""
    if DEV:
        return []
    uuids = _conf_uuids()
    fixed = []
    pools_ = load_pools()
    logf = open(os.path.join(STATE_DIR, "assemble.log"), "a")

    def log(msg: str) -> None:
        line = time.strftime("%Y-%m-%d %H:%M:%S ") + msg
        print(line)
        logf.write(line + "\n")
        logf.flush()
    run(["udevadm", "settle", "--timeout=60"], check=False)
    want = [a["md"] for p in pools_ for a in p.get("arrays", [])]
    deadline = time.time() + 45                   # (drives can still be arriving: give normal assembly a chance)
    while time.time() < deadline and not all(_array_ok(md) for md in want):
        time.sleep(3)
    for p in pools_:
        arrays = [a["md"] for a in p.get("arrays", [])] + ([p["cache"]["md"]] if p.get("cache") else [])
        for md in arrays:
            if _array_ok(md):
                continue
            uuid = uuids.get(md)
            if not uuid:
                log(f"{md}: not in mdadm.conf, can't repair")
                continue
            fixed.append(_reassemble(md, uuid, log))
        if p.get("vg"):
            run(["vgchange", "-ay", p["vg"]], check=False)
        if not os.path.ismount(p["mount"]):
            r = subprocess.run(["mount", p["mount"]], capture_output=True, text=True)
            # (fstab says nofail: mount can answer 0 without mounting anything - only the mount table tells)
            ok = os.path.ismount(p["mount"])
            log(f"{p['mount']}: " + ("mounted" if ok else "NOT mounted" + (f": {(r.stderr or r.stdout).strip()}" if (r.stderr or r.stdout).strip()
                                                                            else " - an array of this pool didn't start (see above)")))
    logf.close()
    return [f for f in fixed if f]


def _examine_all() -> list[dict]:
    """Every partition/disk with md metadata: {dev, uuid, events, devices, state}."""
    out = []
    for line in open("/proc/partitions").read().splitlines()[2:]:
        name = line.split()[-1]
        if name.startswith(("md", "loop", "ram", "dm-", "zram", "sr")):
            continue
        ex = read_only(["mdadm", "--examine", "--export", "/dev/" + name])
        kv = dict(ln.split("=", 1) for ln in ex.splitlines() if "=" in ln)
        if kv.get("MD_UUID"):
            out.append({"dev": "/dev/" + name, "uuid": kv["MD_UUID"].replace(".", ":"),
                        "events": int(kv.get("MD_EVENTS", "0") or 0), "devices": kv.get("MD_DEVICES", ""),
                        "level": kv.get("MD_LEVEL", ""),
                        "updated": update_time(read_only(["mdadm", "--examine", "/dev/" + name]))})
    return out


def update_time(examine: str) -> float | None:
    """When this part's md superblock was last written, from `mdadm --examine` ("Update Time : Tue Dec 22
    17:42:16 2026") as a Unix time (pure; unit tested). None when it can't be read."""
    m = re.search(r"Update Time : (.+)", examine)
    if not m:
        return None
    try:
        return time.mktime(time.strptime(m.group(1).strip(), "%a %b %d %H:%M:%S %Y"))
    except ValueError:
        return None


MAX_BEHIND = 50     # (md event counts: a part this close behind the others was out for minutes of bookkeeping, not days of writes)
MAX_BEHIND_SECS = 15 * 60   # (...and it was last written at most this long before the others: a few events can also mean
                            #  hours of writes on an idle-ish array - a 4 TB drive 5 events but 6 hours behind must stay out)


def start_plan(parts: list[dict]) -> dict:
    """Can an array that didn't start be started, and how (pure; unit tested).

    parts: what `mdadm --examine` found for this array: [{"dev", "events", "devices", "level", "updated"}].
    Returns {"total", "need", "current": [dev], "behind": [{"dev", "events", "gap", "secs", "close"}], "missing",
             "how": "start" | "force" | "no"}:
      start - enough parts are fully up to date: start it without them (it runs degraded)
      force - only with parts that are a little behind - few events AND last written within minutes of the
              others (a drive that dropped out for a moment as the array stopped): mdadm --force brings them back in.
              A part whose time can't be read is never taken back in.
      no    - too many parts are missing (drives not detected) or far behind"""
    total = max((int(p["devices"] or 0) for p in parts), default=0)
    level = next((p["level"] for p in parts if p.get("level")), "")
    lvl = level.replace("raid", "")
    need = {"1": 1, "5": total - 1, "4": total - 1, "6": total - 2, "10": total - total // 2}.get(lvl, total)
    newest = max((p["events"] for p in parts), default=0)
    current = sorted(p["dev"] for p in parts if p["events"] == newest)
    latest = max((p["updated"] for p in parts if p.get("updated") is not None and p["events"] == newest), default=None)

    def lag(p):
        return None if latest is None or p.get("updated") is None else max(0, int(latest - p["updated"]))
    behind = sorted(({"dev": p["dev"], "events": p["events"], "gap": newest - p["events"], "secs": lag(p),
                      "close": newest - p["events"] <= MAX_BEHIND and lag(p) is not None and lag(p) <= MAX_BEHIND_SECS}
                     for p in parts if p["events"] != newest), key=lambda b: b["gap"])
    close = [b for b in behind if b["close"]]
    how = "start" if parts and len(current) >= need else "force" if parts and len(current) + len(close) >= need else "no"
    return {"total": total, "need": max(need, 1), "current": current, "behind": behind,
            "missing": max(total - len(parts), 0), "how": how}


def _reassemble(md: str, uuid: str, log) -> str | None:
    """Assemble one array from exactly its up-to-date members (the newest event count); never leave
    things worse: if that fails, let mdadm put back what it can by itself."""
    mine = [m for m in _examine_all() if m["uuid"] == uuid]
    if not mine:
        log(f"{md}: no drive with this array's metadata (UUID {uuid}) - drives missing?")
        return None
    newest = max(m["events"] for m in mine)
    good = [m["dev"] for m in mine if m["events"] == newest]
    stale = [f"{m['dev']}({m['events']})" for m in mine if m["events"] != newest]
    plan = start_plan(mine)
    log(f"{md}: not running; found {len(mine)} of its {plan['total']} parts, needs {plan['need']}; up to date (events {newest}): {' '.join(good)}"
        + (f"; left out as out of date: {' '.join(stale)}" if stale else "")
        + (f"; {plan['missing']} part(s) not found - a drive that was taken out, or one that isn't detected (check its cable and power)"
           if plan["missing"] else ""))
    for dev in glob.glob("/dev/md[0-9]*"):          # (whatever holds pieces of this array: stop it)
        if re.fullmatch(r"/dev/md\d+", dev) and _md_uuid(dev).replace(".", ":") == uuid and not _array_ok(dev):
            r = subprocess.run(["mdadm", "--stop", dev], capture_output=True, text=True)
            log(f"{md}: stopped {dev}: {(r.stderr or r.stdout).strip()}")
    r = subprocess.run(["mdadm", "--assemble", md, "--run", "--uuid", uuid, *good], capture_output=True, text=True)
    log(f"{md}: assemble from {len(good)} member(s): rc {r.returncode} {(r.stderr or r.stdout).strip()[-400:]}")
    if r.returncode == 0 and _array_ok(md):
        return md
    r = subprocess.run(["mdadm", "--assemble", "--scan"], capture_output=True, text=True)
    log(f"{md}: didn't work - mdadm --assemble --scan: rc {r.returncode} {(r.stderr or r.stdout).strip()[-400:]}")
    return None


def _start_check(pool: dict) -> list[dict]:
    """Every array of the pool that isn't running, with what start_plan says about it."""
    uuids, found = _conf_uuids(), None
    out = []
    for a in pool.get("arrays", []) + ([pool["cache"]] if pool.get("cache") else []):
        if _array_ok(a["md"]):
            continue
        found = found if found is not None else _examine_all()
        uuid = uuids.get(a["md"], "")
        out.append({"md": a["md"], "uuid": uuid, **start_plan([m for m in found if uuid and m["uuid"] == uuid])})
    return out


@router.get("/pools/{pool_id}/start-check")
def start_check(pool_id: int, _=Depends(require_admin)):
    """Why a pool isn't available, and whether Bring back online can start it."""
    pool = _pool(pool_id)
    if DEV:
        return {"arrays": [], "how": "start"}
    arrays = _start_check(pool)
    how = "no" if any(a["how"] == "no" for a in arrays) else "force" if any(a["how"] == "force" for a in arrays) else "start"
    return {"arrays": arrays, "how": how, "mounted": os.path.ismount(pool["mount"])}


class StartBody(BaseModel):
    force: bool = False


@router.post("/pools/{pool_id}/start")
def start_pool(pool_id: int, body: StartBody, _=Depends(require_admin)):
    """Bring back online: start the pool's arrays that didn't start at boot, then its volume.
    With force (only offered when parts are just a little behind - see start_plan) mdadm takes those parts
    back in. Never with parts that are far behind, and never when too many are missing."""
    _native_only(next((x for x in load_pools() if x["id"] == pool_id), {}))
    pool = _pool(pool_id)
    log = lambda msg: open(os.path.join(STATE_DIR, "assemble.log"), "a").write(time.strftime("%Y-%m-%d %H:%M:%S ") + "[Bring back online] " + msg + "\n")
    for a in _start_check(pool):
        if a["how"] == "no" or not a["uuid"]:
            raise HTTPException(409, f"{a['md']}: only {len(a['current']) + len(a['behind'])} of its {a['total']} parts were found "
                                     f"(needs {a['need']}) - a drive isn't detected. Check its cable and power, then restart the NAS.")
        if a["how"] == "force" and not body.force:
            raise HTTPException(409, "some drives are a little behind the others - confirm to take them back in")
        use = a["current"] + [b["dev"] for b in a["behind"] if b["close"]]
        for dev in glob.glob("/dev/md[0-9]*"):          # (a half-assembled copy holds the parts: stop it)
            if re.fullmatch(r"/dev/md\d+", dev) and _md_uuid(dev).replace(".", ":") == a["uuid"] and not _array_ok(dev):
                run(["mdadm", "--stop", dev], check=False)
        r = subprocess.run(["mdadm", "--assemble", a["md"], "--run", *(["--force"] if a["how"] == "force" else []),
                            "--uuid", a["uuid"], *use], capture_output=True, text=True)
        log(f"{a['md']}: {'forced ' if a['how'] == 'force' else ''}start from {' '.join(use)}: rc {r.returncode} {(r.stderr or r.stdout).strip()[-400:]}")
        if not _array_ok(a["md"]):
            raise HTTPException(500, f"{a['md']} didn't start: {(r.stderr or r.stdout).strip()[-300:]}")
    if pool.get("vg"):
        run(["vgchange", "-ay", pool["vg"]], check=False)
    if not os.path.ismount(pool["mount"]):
        r = subprocess.run(["mount", pool["mount"]], capture_output=True, text=True)
        if not os.path.ismount(pool["mount"]):
            raise HTTPException(500, f"the drives are running again, but the volume didn't mount: {(r.stderr or r.stdout).strip()[-300:]}")
    log(f"{pool['mount']}: mounted")
    _save_mdadm_conf()
    return {"ok": True}


def foreign_pools() -> list[dict]:
    """Cairnstone pools on the drives that this installation doesn't know (yet)."""
    if DEV:
        return [p for p in MOCK_FOREIGN if not any(x.get("vg") == p["vg"] for x in load_pools())] if os.environ.get("CYN_MOCK_FOREIGN") else []
    if not _scanned:   # arrays may not have been assembled (e.g. no mdadm.conf yet)
        run(["mdadm", "--assemble", "--scan"], check=False)
        _scanned.append(True)
    known = {p.get("vg") for p in load_pools()}
    out = read_only(["pvs", "--reportformat", "json", "--units", "b", "--nosuffix", "-o", "pv_name,vg_name,vg_size"])
    try:
        rows = json.loads(out)["report"][0]["pv"] if out else []
    except (ValueError, KeyError, IndexError):
        rows = []
    vgs: dict[str, dict] = {}
    for r in rows:
        if VG_RE.match(r.get("vg_name", "")) and r["vg_name"] not in known:
            v = vgs.setdefault(r["vg_name"], {"size": int(float(r.get("vg_size") or 0)), "pvs": []})
            v["pvs"].append(r["pv_name"])
    result = []
    for vg, info in sorted(vgs.items()):
        everything = [_md_info(pv) for pv in info["pvs"]]
        arrays = [a for a in everything if not a["cache"]]
        cache = next((a for a in everything if a["cache"]), None)
        lv = f"/dev/{vg}/data"
        run(["vgchange", "-ay", vg], check=False)
        fs = read_only(["blkid", "-s", "TYPE", "-o", "value", lv]).strip()
        label = read_only(["blkid", "-s", "LABEL", "-o", "value", lv]).strip()
        mounted = read_only(["findmnt", "-n", "-o", "TARGET", "--source", lv]).strip()
        states = " ".join(a["state"] for a in arrays)
        status = "degraded" if any(w in states for w in ("degraded", "FAILED", "inactive")) else "healthy"
        why = None
        if not all(a["dev"].startswith("/dev/md") for a in arrays):
            why = "not on RAID arrays this version understands"
        elif fs not in ("btrfs", "ext4"):
            why = "the file system can't be read (the pool may be missing too many drives)"
        elif mounted:
            why = f"already mounted at {mounted}"
        cache_info = None
        if cache:
            mode = read_only(["lvs", "--noheadings", "-o", "cache_mode", f"{vg}/data"]).strip() or "writethrough"
            cache_info = {"dev": cache["dev"], "parts": cache["parts"], "level": cache["level"], "mode": mode,
                          "disks": sorted({p["disk"] for p in cache["parts"]})}
        result.append({"vg": vg, "label": label or vg, "raid": _guess_raid(arrays), "fs": fs, "size": info["size"],
                       "disks": sorted({p["disk"] for a in everything for p in a["parts"]}), "status": status,
                       "tolerance": min((_tolerance(a) for a in arrays), default=0), "importable": why is None, "why_not": why,
                       "arrays": arrays, "cache": cache_info})
    return result


@router.get("/foreign")
def get_foreign(_=Depends(require_admin)):
    return foreign_pools()


# ---------- volumes from a Synology (or another Linux NAS) ----------
# DSM puts on every drive: partition 1 = the system (RAID 1 over all drives, ext4), partition 2 = swap (RAID 1),
# then the data partition(s) - RAID arrays (SHR: one per size tier), usually joined by LVM (vg1000 / vg1, logical
# volumes "lv" / "volume_1", plus a small "syno_vg_reserved_area"), sometimes the file system right on the array.
# Linux reads all of it. First a read-only look (nothing changes), then - if wanted - the volume is taken over:
# its arrays and volume group get this NAS's names, it's mounted as /volumeN and chosen folders become shared
# folders. That's one-way: the drives won't work in the Synology as they were afterwards.
OTHER_MNT = os.path.join(STATE_DIR, "run-foreign") if DEV else "/run/cairnstone/foreign"
SYNO_SKIP = ("@", "#", ".")                 # (@eaDir, @appstore, @database, #recycle, #snapshot ...)
MOCK_OTHER = [{"id": "vg1-volume_1", "kind": "synology", "label": "volume_1 (Synology)", "dev": "/dev/vg1/volume_1", "vg": "vg1",
               "lv": "volume_1", "fs": "btrfs", "raid": "shr", "size": 7_900_000_000_000, "disks": ["sdb", "sdc", "sdd"],
               "arrays": [], "system_arrays": ["/dev/md0", "/dev/md1"], "status": "healthy", "tolerance": 1,
               "importable": True, "why_not": None, "ssd_cache": False}]


def _blk(dev: str, key: str) -> str:
    return read_only(["blkid", "-s", key, "-o", "value", dev]).strip()


def _system_array(a: dict) -> bool:
    """DSM's own system / swap arrays: RAID 1 over partition 1 or 2 of the drives."""
    return a["level"] == "1" and bool(a["parts"]) and all(p["num"] in (1, 2) for p in a["parts"])


def _rotational(disk: str) -> bool:
    try:
        return open(f"/sys/block/{disk}/queue/rotational").read().strip() == "1"
    except OSError:
        return True


def _assemble_strays() -> int:
    """RAID members no running array uses (another NAS's drives - mdadm.conf here only lists this NAS's arrays):
    grouped by array and assembled read-only (nothing written until a take-over). DSM's system and swap arrays
    (partitions 1 and 2) are left alone; arrays this NAS knows (mdadm.conf) are never touched here."""
    known = {u.replace(".", ":") for u in _conf_uuids().values()}
    running = set()
    for dev in glob.glob("/dev/md[0-9]*"):
        u = _md_uuid(dev).replace(".", ":")
        if u and _array_ok(dev):
            running.add(u)
    groups: dict[str, list[str]] = {}
    for m in _examine_all():
        name = os.path.basename(m["dev"])
        if glob.glob(f"/sys/class/block/{name}/holders/*") or m["uuid"] in known or m["uuid"] in running:
            continue
        groups.setdefault(m["uuid"], []).append(m["dev"])
    n = 0
    for uuid, devs in groups.items():
        if all(_part_info(os.path.basename(d))["num"] in (1, 2) for d in devs):
            continue                                       # (DSM's system / swap)
        r = subprocess.run(["mdadm", "--assemble", f"/dev/md/other-{uuid.replace(':', '')[:8]}", "--readonly", "--run",
                            "--uuid", uuid, *devs], capture_output=True, text=True)
        n += r.returncode == 0
    if n:
        run(["udevadm", "settle"], check=False)
    return n


def other_volumes() -> list[dict]:
    """Volumes on RAID arrays this NAS didn't make (Synology and the like) - not Cairnstone pools (see foreign_pools)."""
    if DEV:
        return [v for v in MOCK_OTHER if not any(p.get("origin_id") == v["id"] for p in load_pools())] \
            if os.environ.get("CYN_MOCK_FOREIGN") else []
    if not _scanned:
        md_start_read_only(True)                 # (only while looking for another NAS's arrays)
        try:
            run(["mdadm", "--assemble", "--scan"], check=False)
        finally:
            md_start_read_only(False)
        _scanned.append(True)
    _assemble_strays()
    own = {os.path.realpath(a["md"]) for p in load_pools() for a in p.get("arrays", [])} | \
          {os.path.realpath(p["cache"]["md"]) for p in load_pools() if p.get("cache")}
    arrays = []
    for dev in sorted(glob.glob("/dev/md[0-9]*")):
        if not re.fullmatch(r"/dev/md\d+", dev) or os.path.realpath(dev) in own:
            continue
        a = _md_info(dev)
        if OWN_ARRAY.search(a["name"] or ""):
            continue                                        # (a Cairnstone pool: foreign_pools() handles those)
        arrays.append(a)
    system = [a for a in arrays if _system_array(a)]
    loose_system = sorted({m["dev"] for m in _examine_all() if _part_info(os.path.basename(m["dev"]))["num"] in (1, 2)
                           and not glob.glob(f"/sys/class/block/{os.path.basename(m['dev'])}/holders/*")})
    data = [a for a in arrays if not _system_array(a)]
    known_vgs = {p.get("vg") for p in load_pools()}
    by_vg: dict[str, list[dict]] = {}
    out = []

    def entry(vid, dev, label, vg, lv, members):
        fs = _blk(dev, "TYPE")
        disks = sorted({p["disk"] for a in members for p in a["parts"]})
        states = " ".join(a["state"] for a in members)
        why = None
        if fs == "crypto_LUKS":
            why = "the volume is encrypted (DSM volume encryption) - not supported yet"
        elif fs not in ("btrfs", "ext4"):
            why = "the file system can't be read" + (" (the pool may be missing drives)" if "degraded" in states or "inactive" in states else "")
        elif read_only(["findmnt", "-n", "-o", "TARGET", "--source", dev]).strip():
            why = "it's mounted already"
        ssd = bool(members) and all(not _rotational(d) for d in disks)
        out.append({"id": vid, "kind": "synology" if (system or loose_system or (vg or "").startswith("vg")) else "other",
                    "label": label, "dev": dev, "vg": vg, "lv": lv, "fs": fs, "raid": _guess_raid(members),
                    "size": int(read_only(["blockdev", "--getsize64", dev]).strip() or 0), "disks": disks,
                    "arrays": members, "system_arrays": [a["dev"] for a in system] + loose_system,
                    "status": "degraded" if any(w in states for w in ("degraded", "FAILED", "inactive")) else "healthy",
                    "tolerance": min((_tolerance(a) for a in members), default=0), "importable": why is None,
                    "why_not": why, "ssd_cache": ssd, "fs_label": _blk(dev, "LABEL")})
    for a in data:
        t = _blk(a["dev"], "TYPE")
        if t == "LVM2_member":
            vg = read_only(["pvs", "--noheadings", "-o", "vg_name", a["dev"]]).strip()
            if vg and not VG_RE.match(vg) and vg not in known_vgs:
                by_vg.setdefault(vg, []).append(a)
        elif t:
            entry(os.path.basename(a["dev"]), a["dev"], f"{os.path.basename(a['dev'])} ({a['name'] or 'RAID'})", None, None, [a])
    for vg, members in sorted(by_vg.items()):
        activate_foreign_vg(vg)
        lvs = [[x.strip() for x in ln.split("|")] for ln in
               read_only(["lvs", "--noheadings", "--separator", "|", "-o", "lv_name,lv_path,lv_attr", vg]).splitlines()]
        qnap = is_qnap_vg([x[0] for x in lvs if x])
        for parts in lvs:
            if len(parts) != 3 or parts[0].startswith("syno_") or not re.fullmatch(r"[A-Za-z0-9_.+-]{1,64}", parts[0]):
                continue                                    # (syno_vg_reserved_area: DSM's own)
            if parts[2][:1] == "t" or (qnap and re.fullmatch(r"lv5\d\d", parts[0])):
                continue                                    # (a thin pool holds volumes, it isn't one; lv544: QNAP's reserve)
            entry(f"{vg}-{parts[0]}", parts[1], f"{parts[0]} ({vg})", vg, parts[0], members)
            if qnap:
                out[-1]["kind"] = "qnap"
    return out


def is_qnap_vg(lv_names: list[str]) -> bool:
    """QNAP QTS: a thin pool tp1 and a reserved lv544 (or lv5xx) next to the volumes lv1, lv2... (pure; tested)."""
    return any(re.fullmatch(r"tp\d+", n) for n in lv_names) and any(re.fullmatch(r"lv\d+", n) for n in lv_names)


def md_start_read_only(on: bool) -> None:
    """While on, arrays that start begin "auto-read-only": nothing is written to their drives (not the in-use mark, not a
    resync after an unclean shutdown) until something writes to the array - so another NAS's drives that are only looked
    at go back into it as they were. Only for the scan for such arrays; never left on (start-up is left as Linux has it)."""
    if DEV:
        return
    try:
        with open("/sys/module/md_mod/parameters/start_ro", "w") as f:
            f.write("1" if on else "0")
    except OSError:
        pass


def lvm_read_only_args(vg: str, check: bool = True) -> list[str]:
    """LVM settings for another NAS's volume group: its records are never rewritten (LVM otherwise "repairs" metadata it
    finds out of step), and its volumes - thin pools too - are opened read-only (pure; tested)."""
    cfg = f'global {{ metadata_read_only = 1 }} activation {{ read_only_volume_list = [ "{vg}" ] }}'
    if not check:
        cfg += ' global { thin_check_executable = "" }'
    return ["--config", cfg]


def activate_foreign_vg(vg: str) -> None:
    if DEV or not re.fullmatch(r"[A-Za-z0-9_.+-]{1,128}", vg):
        return
    r = subprocess.run(["vgchange", "-ay", *lvm_read_only_args(vg), vg], capture_output=True, text=True)
    if r.returncode != 0 and "thin" in (r.stderr + r.stdout).lower():
        # QNAP's thin pools carry extras the standard checker rejects; read-only, nothing can be harmed by skipping it
        subprocess.run(["vgchange", "-ay", *lvm_read_only_args(vg, check=False), vg], capture_output=True, text=True)


def _other(vid: str) -> dict:
    if not re.fullmatch(r"[A-Za-z0-9_.+-]{1,80}", vid):
        raise HTTPException(400, "bad volume")
    v = next((x for x in other_volumes() if x["id"] == vid), None)
    if v is None:
        raise HTTPException(404, "no such volume on the drives")
    return v


@router.get("/other")
def get_other(_=Depends(require_admin)):
    return other_volumes()


def _ro_mount(v: dict, where: str) -> str:
    os.makedirs(where, mode=0o700, exist_ok=True)
    if DEV:
        return
    # read-only and without replaying journals: nothing is written to the drives
    # (last two btrfs tries: an older copy of the tree root, then "rescue=all" - still read-only; a volume that only
    #  opens that way can be looked into and copied from, but isn't taken over)
    tries = ((["ro,rescue=nologreplay"], ""), (["ro,nologreplay"], ""), (["ro,rescue=usebackuproot,nologreplay"], "backup root"),
             (["ro,rescue=all"], "rescue")) if v["fs"] == "btrfs" else ((["ro,noload"], ""),)
    err = ""
    since = time.time()
    run(["blockdev", "--setro", v["dev"]], check=False)      # (and the device itself read-only meanwhile)
    for (opts,), how in tries:
        r = subprocess.run(["mount", "-t", v["fs"], "-o", opts + ",nodev,nosuid,noexec", v["dev"], where], capture_output=True, text=True)
        if r.returncode == 0:
            return how
        err = (r.stderr or r.stdout).strip()
    run(["blockdev", "--setrw", v["dev"]], check=False)
    why = _mount_why(v, since)
    if "invalid root flags" in why:
        # (DSM marks its Btrfs subvolumes with a flag of its own; Linux 5.x and later reject it as corruption - the data is
        #  fine, the arrays are fine, but this kernel won't open the file system as it is)
        raise HTTPException(409, "This is a Synology Btrfs volume with DSM's own extensions (a subvolume flag Linux doesn't "
                                 "know), which this NAS's Linux refuses to open - nothing was changed, and the data isn't damaged. "
                                 "Bring the data over with the Migration Assistant (drives back in the Synology), or copy it to "
                                 "new drives here. Synology ext4 volumes can be used as they are.")
    raise HTTPException(409, f"the volume doesn't mount even read-only - nothing was changed. {why or err[-300:]}")


def _mount_why(v: dict, since: float) -> str:
    """What the kernel said about it, and the state of its RAID arrays - for the page (the reason is never in mount's
    own message)."""
    k = subprocess.run(["journalctl", "-k", "--no-pager", "-o", "cat", "--since", f"@{int(since) - 2}"], capture_output=True, text=True).stdout
    lines = [ln.strip() for ln in k.splitlines() if re.search(r"btrfs|ext4|md/|md\d|device-mapper|raid|I/O error|superblock", ln, re.I)]
    arrays = []
    for a in v.get("arrays", []):
        try:
            st = _md_info(a["dev"])
            arrays.append(f"{os.path.basename(a['dev'])}: RAID {st['level']}, {len(st['parts'])} of {st['devices']} drives, {st['state'] or '?'}")
        except Exception:  # noqa: BLE001
            pass
    out = ""
    if lines:
        out += "Kernel: " + " | ".join(dict.fromkeys(lines[-6:]))[:700]
    if arrays:
        out += (" - " if out else "") + "Arrays: " + "; ".join(arrays)
    return out


@router.post("/other/{vid}/look")
def look_other(vid: str, _=Depends(require_admin)):
    """Mount read-only, list what's at the top, unmount again."""
    v = _other(vid)
    if not v["importable"]:
        raise HTTPException(400, f"can't open it: {v['why_not']}")
    where = os.path.join(OTHER_MNT, vid)
    how = _ro_mount(v, where)
    try:
        base = where if not DEV else os.path.join(STATE_DIR, "root", "mock-synology")
        folders, system = [], []
        for name in sorted(os.listdir(base))[:2000] if os.path.isdir(base) else []:
            full = os.path.join(base, name)
            if not os.path.isdir(full) or os.path.islink(full):
                continue
            (system if name.startswith(SYNO_SKIP) or name == "lost+found" else folders).append(name)
        used = 0
        if not DEV:
            st = os.statvfs(where)
            used = (st.f_blocks - st.f_bfree) * st.f_frsize
        shares_now = {x["name"].lower() for x in __import__("cairnstone.shares", fromlist=["load"]).load()}
        from .shares import valid_name

        def ok(n):
            try:
                valid_name(n, "share name")
                return n.lower() not in ("home", "homes")
            except HTTPException:
                return False
        return {"folders": [{"name": n, "valid": ok(n),
                             "exists": n.lower() in shares_now} for n in folders],
                "system": system, "used": used, "size": v["size"], "fs": v["fs"], "fs_label": v.get("fs_label", ""),
                "rescue": how == "rescue", "how": how}
    finally:
        if not DEV:
            subprocess.run(["umount", where], capture_output=True)
            subprocess.run(["blockdev", "--setrw", v["dev"]], capture_output=True)


class TakeOver(BaseModel):
    shares: list[str] = []
    confirm: str = ""


@router.post("/other/{vid}/import")
def import_other(vid: str, body: TakeOver, _=Depends(require_admin)):
    """Take the volume over: this NAS's names for its arrays and volume group, mounted as /volumeN, the chosen
    folders as shared folders. The drives' data stays where it is."""
    v = _other(vid)
    if not v["importable"]:
        raise HTTPException(400, f"can't import: {v['why_not']}")
    if body.confirm.strip().upper() != "TAKE OVER":
        raise HTTPException(400, "type TAKE OVER to confirm")
    if not DEV:                     # (before anything is renamed: it must open normally - else nothing is touched)
        where = os.path.join(OTHER_MNT, vid)
        how = _ro_mount(v, where)
        subprocess.run(["umount", where], capture_output=True)
        subprocess.run(["blockdev", "--setrw", v["dev"]], capture_output=True)
        if how:
            raise HTTPException(409, "this volume only opens in a recovery mode - it isn't taken over (nothing was changed). "
                                     "Copy what you need from the Synology itself, e.g. with the Migration Assistant.")
    pools = load_pools()
    n = max([p["id"] for p in pools] + [0]) + 1
    while not DEV and os.path.ismount(f"/volume{n}"):
        n += 1
    new_vg, mount = f"vg_cyn{n}", f"/volume{n}"
    arrays = []
    lv = v["dev"]
    if not DEV:
        if v["vg"]:
            run(["vgchange", "-an", v["vg"]])
        try:
            for i, a in enumerate(v["arrays"], 1):
                name = f"cyn{n}t{i}"
                run(["mdadm", "--stop", a["dev"]])
                run(["mdadm", "--assemble", f"/dev/md/{name}", "--run", "--update=name", f"--name={name}",
                     *[p["path"] for p in a["parts"]]])
                arrays.append({"md": f"/dev/md/{name}", "level": a["level"], "part": i,
                               "members": sorted({p["disk"] for p in a["parts"]})})
        except HTTPException:
            run(["mdadm", "--assemble", "--scan"], check=False)
            if v["vg"]:
                run(["vgchange", "-ay", v["vg"]], check=False)
            raise
        run(["udevadm", "settle"], check=False)
        if v["vg"]:
            run(["vgrename", v["vg"], new_vg])
            if v["lv"] != "data":
                run(["lvrename", new_vg, v["lv"], "data"])
            run(["vgchange", "-ay", new_vg])
            lv = f"/dev/{new_vg}/data"
        else:
            lv = arrays[0]["md"]
        uuid = run(["blkid", "-s", "UUID", "-o", "value", lv]).strip()
        # (from another machine: no setuid programs, no device files)
        opts = "defaults,noatime,nosuid,nodev,space_cache=v2" if v["fs"] == "btrfs" else "defaults,noatime,nosuid,nodev"
        run(["mkdir", "-p", mount])
        guard_mountpoint(mount)
        _fstab_set(uuid, mount, f"UUID={uuid} {mount} {v['fs']} {opts},nofail 0 0")
        run(["systemctl", "daemon-reload"], check=False)
        run(["mount", mount])
    else:
        uuid = "mock"
        os.makedirs(os.path.join(STATE_DIR, "root", mount.lstrip("/")), exist_ok=True)
    pool = {"id": n, "label": f"Volume {n}", "raid": v["raid"], "fs": v["fs"], "disks": v["disks"], "arrays": arrays,
            "vg": new_vg if v["vg"] else None, "lv": lv, "mount": mount, "uuid": uuid, "tolerance": v["tolerance"],
            "mock_total": v["size"], "imported": True, "origin": v["kind"], "origin_id": v["id"]}
    pools = load_pools()
    pools.append(pool)
    save_pools(pools)
    if not DEV:
        _save_mdadm_conf(initramfs=True)
    write_pool_meta(pool)
    from . import shares as shares_mod
    added = shares_mod.adopt_pool_shares(pool, only=body.shares)
    from . import adoptperms
    adoptperms.start(added)                   # (DSM's permissions don't carry over: this NAS's are set, in the background)
    return {"ok": True, "pool": pool, "shares": added}


@router.get("/other-permissions")
def other_permissions(_=Depends(require_admin)):
    from . import adoptperms
    try:
        return json.load(open(adoptperms.STATUS))
    except (OSError, ValueError):
        return {}


def _native_only(pool: dict) -> None:
    """Growing / reshaping a pool taken over from a Synology isn't supported (its drives are laid out the DSM way)."""
    if pool.get("zoned"):
        raise HTTPException(409, "this is an archive pool on a host-managed SMR drive: it stays one drive - adding drives, "
                                 "hot spares, an SSD cache or another RAID type isn't possible on such a drive")
    if pool.get("origin") in ("synology", "other"):
        raise HTTPException(409, "this storage pool came from a Synology - adding, replacing or reshaping drives isn't "
                                 "supported for it yet (repairs happen by the RAID itself; scrubs and snapshots work)")


@router.post("/foreign/{vg}/import")
def import_pool(vg: str, _=Depends(require_admin)):
    f = next((x for x in foreign_pools() if x["vg"] == vg), None)
    if not f:
        raise HTTPException(404, "no such storage pool on the drives")
    if not f["importable"]:
        raise HTTPException(400, f"can't import: {f['why_not']}")
    pools = load_pools()
    ids = {p["id"] for p in pools}
    n = int(VG_RE.match(vg).group(1))
    if n in ids or (not DEV and os.path.ismount(f"/volume{n}")):
        n = max(ids | {n}) + 1
    new_vg, mount = f"vg_cyn{n}", f"/volume{n}"
    arrays = []
    if not DEV:
        # Re-assemble each array under this installation's naming (cyn<n>t<tier>, local host name)
        run(["vgchange", "-an", vg])
        try:
            for a in f["arrays"]:
                name = f"cyn{n}t{a['tier']}"
                run(["mdadm", "--stop", a["dev"]])
                run(["mdadm", "--assemble", f"/dev/md/{name}", "--run", "--update=name", f"--name={name}",
                     *[p["path"] for p in a["parts"]]])
                arrays.append({"md": f"/dev/md/{name}", "level": a["level"], "part": a["tier"],
                               "members": sorted({p["disk"] for p in a["parts"]})})
            if f.get("cache"):
                c = f["cache"]
                run(["mdadm", "--stop", c["dev"]])
                run(["mdadm", "--assemble", f"/dev/md/cyn{n}c", "--run", "--update=name", f"--name=cyn{n}c", *[p["path"] for p in c["parts"]]])
        except HTTPException:
            run(["mdadm", "--assemble", "--scan"], check=False)    # put back whatever we stopped
            run(["vgchange", "-ay", vg], check=False)
            raise
        run(["udevadm", "settle"], check=False)
        if new_vg != vg:
            run(["vgrename", vg, new_vg])
        run(["vgchange", "-ay", new_vg])
        lv = f"/dev/{new_vg}/data"
        uuid = run(["blkid", "-s", "UUID", "-o", "value", lv]).strip()
        opts = "defaults,noatime,compress=zstd:3,space_cache=v2" if f["fs"] == "btrfs" else "defaults,noatime"
        run(["mkdir", "-p", mount])
        guard_mountpoint(mount)
        _fstab_set(uuid, mount, f"UUID={uuid} {mount} {f['fs']} {opts},nofail 0 0")
        run(["systemctl", "daemon-reload"], check=False)
        run(["mount", mount])
    else:
        lv, uuid = f"/dev/{new_vg}/data", "mock"
    meta = {}
    try:
        meta = json.load(open(os.path.join(mount, POOL_META)))
    except (OSError, ValueError):
        pass
    cache_disks = set(f["cache"]["disks"]) if f.get("cache") else set()
    pool = {"id": n, "label": meta.get("label") or (f["label"] if f["label"] != vg else f"Volume {n}"),
            "raid": meta.get("raid") or f["raid"], "fs": f["fs"], "disks": [d for d in f["disks"] if d not in cache_disks], "arrays": arrays,
            "vg": new_vg, "lv": lv, "mount": mount, "uuid": uuid, "tolerance": f["tolerance"],
            "mock_total": f["size"], "imported": True}
    if f.get("cache"):
        c = f["cache"]
        pool["cache"] = {"md": f"/dev/md/cyn{n}c", "disks": c["disks"], "mode": c["mode"], "level": c["level"],
                         "size": int(read_only(["blockdev", "--getsize64", f"/dev/md/cyn{n}c"]).strip() or 0) if not DEV else 0}
    pools = load_pools()
    pools.append(pool)
    save_pools(pools)
    if not DEV:
        _save_mdadm_conf(initramfs=True)
    write_pool_meta(pool)
    from . import shares as shares_mod
    restored = shares_mod.adopt_pool_shares(pool)
    return {"ok": True, "pool": pool, "shares": restored}


class Erase(BaseModel):
    disks: list[str]
    confirm: str


def _pooled_disks() -> dict[str, str]:
    """Every drive that belongs to a pool of this installation (members, spares, failed)."""
    out = {}
    for p in load_pools():
        names = set(p["disks"]) if DEV else {_part_info(s)["disk"] for a in p.get("arrays", []) for s in _slaves(a["md"])} | set(pool_disks(p))
        if p.get("cache"):
            names |= set(cache_disks(p["cache"]))
        for d in names:
            out[d] = p["label"]
    return out


OWN_ARRAY = re.compile(r"(?:^|:)cyn(\d+)(?:t\d+|c)$")


def _guard_own_pools(dev: str, mounts: list[str], lvs: list[str]) -> None:
    """Before anything is stopped: nothing on this drive may belong to a storage pool of this NAS - judged by what's
    on the drive itself (its RAID markers, volume groups, mount points), not by drive names, which change between
    boots."""
    if DEV:
        return
    pools = load_pools()
    ids = {str(p["id"]) for p in pools}
    labels = {str(p["id"]): p["label"] for p in pools}
    own_mounts = {p.get("mount") for p in pools if p.get("mount")}
    own_vgs = {p.get("vg") for p in pools if p.get("vg")}
    for m in mounts:
        if m in own_mounts:
            raise HTTPException(409, f"refusing to erase {dev}: it holds {m}, a storage pool of this NAS")
    for lv in lvs:
        vg = read_only(["lvs", "--noheadings", "-o", "vg_name", lv]).strip()
        if vg in own_vgs:
            raise HTTPException(409, f"refusing to erase {dev}: it holds volume group {vg} of a storage pool of this NAS")
    out = read_only(["lsblk", "-ln", "-o", "PATH,TYPE", dev])
    for line in out.splitlines():
        path, typ = (line.split() + [""])[:2]
        if typ != "part":
            continue
        ex = subprocess.run(["mdadm", "--examine", "--export", path], capture_output=True, text=True).stdout
        name = next((x.split("=", 1)[1] for x in ex.splitlines() if x.startswith("MD_NAME=")), "")
        m = OWN_ARRAY.search(name)
        if m and m.group(1) in ids:
            raise HTTPException(409, f"refusing to erase {dev}: {path} is a member of an array of storage pool "
                                     f"'{labels[m.group(1)]}' ({name}). If these drives come from another Cairnstone NAS, "
                                     "import their pool instead, or erase them on that NAS")


def _dismantle(dev: str) -> None:
    """Unmount and stop everything stacked on a drive (LVM, md arrays), then wipe it."""
    tree = json.loads(read_only(["lsblk", "-J", "-o", "PATH,TYPE,MOUNTPOINT", dev]) or '{"blockdevices":[]}')["blockdevices"]
    mounts, lvs, mds = [], [], []

    def walk(n):
        for c in n.get("children") or []:
            walk(c)
        if n.get("mountpoint"):
            mounts.append(n["mountpoint"])
        if n.get("type") == "lvm":
            lvs.append(n["path"])
        elif (n.get("type") or "").startswith("raid") or n.get("type") in ("linear", "md"):     # ("md": inactive - e.g. half of another system's array)
            mds.append(n["path"])
    for n in tree:
        walk(n)
    _guard_own_pools(dev, mounts, lvs)
    # (and whatever the kernel says holds its partitions - an array lsblk doesn't show is stopped too)
    name = os.path.basename(os.path.realpath(dev))
    if os.path.isdir(f"/sys/class/block/{name}"):
        for p in [name] + [x for x in os.listdir(f"/sys/class/block/{name}") if x.startswith(name)]:
            hd = f"/sys/class/block/{p}/holders"
            for h in (os.listdir(hd) if os.path.isdir(hd) else []):
                if h.startswith("md"):
                    mds.append(f"/dev/{h}")
    for m in mounts:
        if m in ("/", "/boot", "/boot/efi") or m.startswith("[SWAP]"):
            raise HTTPException(400, f"{dev} is used by the system ({m})")
        run(["umount", m])
    for lv in lvs:
        vg = read_only(["lvs", "--noheadings", "-o", "vg_name", lv]).strip()
        if vg:
            run(["vgchange", "-an", vg], check=False)
        run(["dmsetup", "remove", "--retry", lv], check=False)
    failed = []
    for md in dict.fromkeys(mds):
        r = subprocess.run(["mdadm", "--stop", md], capture_output=True, text=True)
        if r.returncode != 0 and os.path.exists(md):
            failed.append(f"{md}: {(r.stderr or r.stdout).strip()[-200:]}")
    # (at once, before udev can put the array together again from this drive: its RAID markers go)
    parts = read_only(["lsblk", "-ln", "-o", "PATH,TYPE", dev]) if not DEV else ""
    for line in parts.splitlines():
        path, typ = (line.split() + [""])[:2]
        if typ == "part":
            subprocess.run(["mdadm", "--zero-superblock", "--force", path], capture_output=True)
    try:
        _scrub_disk(dev)
    except HTTPException as e:
        if failed:
            raise HTTPException(e.status_code, f"{e.detail} (stopping it failed: {'; '.join(failed)})")
        raise


@router.post("/disks/erase")
def erase_disks(body: Erase, _=Depends(require_admin)):
    if body.confirm != "ERASE":
        raise HTTPException(400, "type ERASE to confirm")
    known = {d["name"]: d for d in list_disks()}
    pooled = _pooled_disks()
    for name in body.disks:
        if name not in known:
            raise HTTPException(400, f"unknown drive {name}")
        if known[name]["system"]:
            raise HTTPException(400, f"{name} is the system drive")
        if name in pooled:
            raise HTTPException(400, f"{name} belongs to storage pool '{pooled[name]}'")
    for name in body.disks:
        _dismantle(f"/dev/{name}")
    _scanned.clear()
    return {"ok": True}


# ---------- SSD cache (LVM dm-cache) ----------
# Read-only = writethrough (every write also goes to the drives at once: losing the SSD loses
# nothing); with 2+ SSDs they are mirrored by default so the cache survives a failing SSD, or
# striped for more space. Read-write = writeback (needs two mirrored SSDs, like DSM). The SSDs form an md
# array (/dev/md/cyn<n>c) that joins the pool's volume group as a "cachevol" for vg/data.

class CacheCreate(BaseModel):
    disks: list[str]
    mode: str = "readonly"     # readonly | readwrite
    mirror: bool = True        # 2+ drives: mirror them (redundancy) or stripe them (more space); read-write is always mirrored


def _pool(pool_id: int) -> dict:
    p = next((x for x in load_pools() if x["id"] == pool_id), None)
    if not p:
        raise HTTPException(404, "no such storage pool")
    return p


def cache_disks(c: dict) -> list[str]:
    """Drives in the cache array right now (names change between boots; never trust saved ones)."""
    if DEV:
        return c["disks"]
    return sorted({_part_info(x)["disk"] for x in _slaves(c["md"])})


def cache_stats(pool: dict) -> dict | None:
    c = pool.get("cache")
    if not c:
        return None
    out = {**c, "size": c.get("size", 0), "disks": cache_disks(c)}
    if DEV:
        return {**out, "hit_rate": 87, "used_pct": 41, "dirty": 0}
    raw = read_only(["lvs", "--reportformat", "json", "--units", "b", "--nosuffix", "-o",
                     "lv_size,cache_read_hits,cache_read_misses,cache_write_hits,cache_write_misses,cache_used_blocks,cache_total_blocks,cache_dirty_blocks",
                     f"{pool['vg']}/data"])
    try:
        r = json.loads(raw)["report"][0]["lv"][0]
        num = lambda k: int(r.get(k) or 0)
        reads = num("cache_read_hits") + num("cache_read_misses")
        out.update(hit_rate=round(100 * num("cache_read_hits") / reads) if reads else None,
                   used_pct=round(100 * num("cache_used_blocks") / num("cache_total_blocks")) if num("cache_total_blocks") else 0,
                   dirty=num("cache_dirty_blocks"))
    except (ValueError, KeyError, IndexError):
        out["error"] = "cache statistics unavailable"
    return out


@router.get("/pools/{pool_id}/cache")
def get_cache(pool_id: int, _=Depends(current_user)):
    return cache_stats(_pool(pool_id))


@router.post("/pools/{pool_id}/cache")
def create_cache(pool_id: int, body: CacheCreate, _=Depends(require_admin)):
    _native_only(next((x for x in load_pools() if x["id"] == pool_id), {}))
    pool = _pool(pool_id)
    if pool.get("cache"):
        raise HTTPException(409, "this storage pool already has an SSD cache")
    if not DEV and not shutil.which("cache_check"):
        raise HTTPException(400, "SSD cache needs the thin-provisioning-tools package (without it the volume can't start at boot). "
                                 "Update Cairnstone (Control Panel > Update) to install it.")
    if body.mode not in ("readonly", "readwrite"):
        raise HTTPException(400, "mode must be readonly or readwrite")
    if not body.disks:
        raise HTTPException(400, "choose at least one drive")
    if body.mode == "readwrite" and len(body.disks) != 2:
        raise HTTPException(400, "a read-write cache needs exactly 2 drives (they are mirrored, so a failing SSD loses no data)")
    if len(body.disks) > 4:
        raise HTTPException(400, "at most 4 drives")
    disks = _free_disks(body.disks)
    n = pool["id"]
    md, vg = f"/dev/md/cyn{n}c", pool["vg"]
    # one drive or mirrored -> RAID 1 (every SSD holds the whole cache); striped read-only -> RAID 0
    level = "0" if body.mode == "readonly" and len(disks) > 1 and not body.mirror else "1"
    size = sum(d["size"] for d in disks.values()) if level == "0" else min(d["size"] for d in disks.values())
    mode = "writethrough" if body.mode == "readonly" else "writeback"
    chunk = cache_chunk_kib(size)
    if not DEV:
        parts = []
        for name in body.disks:
            dev = f"/dev/{name}"
            _scrub_disk(dev)
            run(["sgdisk", "-n", "1:1M:0", "-t", "1:FD00", "-c", f"1:cyn{n}-cache", dev])
            run(["partprobe", dev], check=False)
            parts.append(_part(dev, 1))
        run(["udevadm", "settle"], check=False)
        run(["mdadm", "--create", md, "--run", "--force", "--metadata=1.2", "--homehost=<none>", f"--level={level}",
             f"--raid-devices={len(parts)}", f"--name=cyn{n}c", *parts])
        try:
            _blank(md)
            run(["pvcreate", "-ff", "-y", md])
            run(["vgextend", vg, md])
            run(["lvcreate", "-y", "-n", "cache", "-l", "100%PVS", vg, md])
            run(["lvconvert", "-y", "--type", "cache", "--cachevol", f"{vg}/cache", "--cachemode", mode,
                 "--chunksize", f"{chunk}k", f"{vg}/data"])
        except HTTPException:   # undo: the pool must never be left half-converted
            run(["lvremove", "-y", f"{vg}/cache"], check=False)
            run(["vgreduce", vg, md], check=False)
            run(["pvremove", "-y", md], check=False)
            run(["mdadm", "--stop", md], check=False)
            for name in body.disks:
                _scrub_disk(f"/dev/{name}")
            raise
        _save_mdadm_conf(initramfs=True)
    pools = load_pools()
    for p in pools:
        if p["id"] == n:
            p["cache"] = {"md": md, "disks": body.disks, "mode": mode, "level": level, "size": size, "chunk_kib": chunk}
    save_pools(pools)
    return {"ok": True}


@router.delete("/pools/{pool_id}/cache")
def remove_cache(pool_id: int, _=Depends(require_admin)):
    """Detach the cache (a read-write cache first writes its data back to the drives) and free the SSDs."""
    pool = _pool(pool_id)
    c = pool.get("cache")
    if not c:
        raise HTTPException(404, "no SSD cache")
    if not DEV:
        vg = pool["vg"]
        members = cache_disks(c)            # read live, before the array is stopped
        cached = read_only(["lvs", "--noheadings", "-o", "segtype", f"{vg}/data"]).strip() == "cache"
        if cached:
            r = subprocess.run(["lvconvert", "-y", "--uncache", f"{vg}/data"], capture_output=True, text=True)   # may take a while (flush)
            if r.returncode != 0 and c["mode"] == "writethrough":
                # a dead read-only cache holds nothing that isn't on the drives: drop it without flushing
                r = subprocess.run(["lvconvert", "-y", "--uncache", "--force", f"{vg}/data"], capture_output=True, text=True)
            if r.returncode != 0:
                raise HTTPException(500, "could not detach the cache: " + (r.stderr.strip() or r.stdout.strip()))
        run(["lvremove", "-y", f"{vg}/cache"], check=False)
        run(["vgreduce", vg, c["md"]], check=False)   # (already gone if an earlier removal stopped half-way)
        run(["pvremove", "-y", c["md"]], check=False)
        run(["mdadm", "--stop", c["md"]], check=False)
    pools = load_pools()                    # the pool no longer uses the cache: record that first
    for p in pools:
        if p["id"] == pool_id:
            p.pop("cache", None)
    save_pools(pools)
    if not DEV:
        _save_mdadm_conf(initramfs=True)
        run(["udevadm", "settle"], check=False)
        failed = []
        for name in members:
            try:
                _scrub_disk(f"/dev/{name}")
            except HTTPException as e:
                failed.append(f"{name}: {e.detail}")
        if failed:
            return {"ok": True, "warning": "cache removed, but some SSDs could not be wiped (erase them under Drives): " + "; ".join(failed)}
    return {"ok": True}


# ---------- replacing drives, growing into new space, changing the RAID type ----------
#
# Replace: mdadm --replace copies a member onto the new drive while the old one stays in the
# array, so the pool never loses redundancy (unlike pulling the old drive and repairing).
# Expand: once drives are bigger than the pool uses, the space is put to work like Synology's
# SHR: a drive that lacks a tier joins it, and leftover space on two or more drives becomes a
# new tier; plain RAID pools grow their partitions when every member has room.

MIN_GROW = 1 << 21          # 1 GiB in 512-byte sectors: smaller leftovers aren't worth a tier
ALIGN = 2048                # 1 MiB partition alignment


def _sectors(path: str) -> int:
    with open(path) as f:
        return int(f.read().strip())


def disk_layout(disk: str) -> dict:
    """{'free_start', 'end', 'parts': {n: (start, size)}} in 512-byte sectors, from sysfs."""
    base = f"/sys/class/block/{disk}"
    parts = {}
    for p in os.listdir(base):
        if p.startswith(disk) and os.path.exists(f"{base}/{p}/partition"):
            n = _sectors(f"{base}/{p}/partition")
            parts[n] = (_sectors(f"{base}/{p}/start"), _sectors(f"{base}/{p}/size"))
    used_end = max((s + z for s, z in parts.values()), default=ALIGN)
    free_start = -(-used_end // ALIGN) * ALIGN
    end = (_sectors(f"{base}/size") - 34) // ALIGN * ALIGN        # (34 sectors: the GPT backup at the end)
    return {"free_start": free_start, "end": end, "parts": parts}


def plan_expand(raid: str, tiers: list[dict], layout: dict[str, dict], idle: dict[int, list[str]] | None = None) -> dict:
    """What growing a pool into unused drive space would do (pure; unit tested).

    tiers:  [{"part": n, "level": "1"|"5"|"6", "size": sectors, "members": [disk, ...]}]
    layout: disk -> {"free_start", "end", "parts": {n: (start, size)}}
    idle:   tier part -> pool drives whose partition already sits in that tier as an idle spare
            (left by an interrupted expansion): they are made active members
    Returns {"steps": [...], "gain": bytes}."""
    lay = {d: {"free_start": v["free_start"], "end": v["end"], "n": len(v["parts"])} for d, v in layout.items()}
    free = lambda d: lay[d]["end"] - lay[d]["free_start"]
    steps, gain = [], 0
    if raid in ("shr", "shr2"):
        for t in sorted(tiers, key=lambda x: x["part"]):
            for d in sorted((idle or {}).get(t["part"], [])):
                if d in lay and d not in t["members"]:
                    steps.append({"do": "activate", "disk": d, "part": t["part"], "size": t["size"]})
                    gain += t["size"] * 512
            for d in sorted(lay):
                if d in t["members"] or lay[d]["n"] != t["part"] - 1 or free(d) < t["size"]:
                    continue
                steps.append({"do": "join", "disk": d, "part": t["part"], "start": lay[d]["free_start"], "size": t["size"]})
                lay[d]["free_start"] += t["size"]
                lay[d]["n"] += 1
                gain += t["size"] * 512
        n_tiers = max((t["part"] for t in tiers), default=0)
        cand = sorted((d for d in lay if lay[d]["n"] == n_tiers and free(d) >= MIN_GROW), key=lambda d: -free(d))
        need = 2 if raid == "shr" else 3
        best = None
        for k in range(need, len(cand) + 1):
            size = free(cand[k - 1]) // ALIGN * ALIGN
            if raid == "shr":
                usable, level = (size, "1") if k == 2 else (size * (k - 1), "5")
            else:
                usable, level = (size, "1") if k == 3 else (size * (k - 2), "6")
            if best is None or usable > best[0]:
                best = (usable, k, size, level)
        if best and best[2] >= MIN_GROW:
            usable, k, size, level = best
            disks = sorted(cand[:k])
            steps.append({"do": "new_tier", "part": n_tiers + 1, "disks": disks, "size": size, "level": level,
                          "starts": {d: lay[d]["free_start"] for d in disks}})
            gain += usable * 512
    elif raid in ("raid1", "raid5", "raid6") and len(tiers) == 1:
        t = tiers[0]
        members = t["members"]
        if members and all(lay[d]["n"] == 1 for d in members):
            room = min(free(d) for d in members) // ALIGN * ALIGN
            if room >= MIN_GROW:
                steps.append({"do": "grow_part", "disks": sorted(members), "part": 1, "add": room})
                data = {"raid1": 1, "raid5": len(members) - 1, "raid6": len(members) - 2}[raid]
                gain += room * data * 512
    return {"steps": steps, "gain": gain}


def _tiers_of(pool: dict) -> list[dict]:
    out = []
    for a in pool["arrays"]:
        members = array_members(a["md"])
        size = 0
        for d in members:
            p = disk_layout(d)["parts"].get(a["part"])
            if p:
                size = p[1]
                break
        out.append({"part": a["part"], "level": a["level"], "size": size, "members": members, "md": a["md"]})
    return out


def expansion(pool: dict) -> dict:
    if DEV or pool["raid"] in ("raid0", "raid10", "basic"):
        return {"steps": [], "gain": 0}
    disks = pool_disks(pool)
    idle = {}
    for a in pool["arrays"]:
        idle[a["part"]] = [d for d, _p, role in member_states(a["md"]) if role == "spare" and d in disks]
    return plan_expand(pool["raid"], _tiers_of(pool), {d: disk_layout(d) for d in disks}, idle)


def _busy(pool: dict) -> str | None:
    for a in pool["arrays"]:
        st = _md_info(a["md"])["state"] if not DEV else ""
        if any(w in st for w in ("degraded", "recovering", "resyncing", "reshaping", "FAILED", "inactive")):
            return st.strip()
    return None


def _mkpart(disk: str, n: int, start: int, size: int) -> str:
    dev = f"/dev/{disk}"
    run(["sgdisk", "-n", f"{n}:{start}:{start + size - 1}", "-t", f"{n}:FD00", dev])
    run(["partx", "-a", dev], check=False)               # (the disk is in use: tell the kernel about the new partition only)
    run(["udevadm", "settle"], check=False)
    return _part(dev, n)


@router.get("/pools/{pool_id}/expansion")
def get_expansion(pool_id: int, _=Depends(require_admin)):
    pool = _pool(pool_id)
    plan = expansion(pool)
    return {"gain": plan["gain"], "steps": plan["steps"], "busy": _busy(pool)}


@router.post("/pools/{pool_id}/expand")
def expand(pool_id: int, _=Depends(require_admin)):
    _native_only(next((x for x in load_pools() if x["id"] == pool_id), {}))
    pools_ = load_pools()
    pool = next((x for x in pools_ if x["id"] == pool_id), None)
    if not pool:
        raise HTTPException(404, "no such pool")
    if _busy(pool):
        raise HTTPException(409, "wait until the pool is healthy and idle (no rebuild or reshape running)")
    plan = expansion(pool)
    if not plan["steps"]:
        raise HTTPException(400, "there is no unused space to grow into")
    by_part = {a["part"]: a for a in pool["arrays"]}
    try:
        _expand_steps(pool, plan["steps"], by_part)
    finally:                                   # (whatever got done is put to use, even after an error)
        _grow_when_reshaped(pool)
        _save_mdadm_conf()
        save_pools(pools_)
    return {"ok": True, "gain": plan["gain"]}


def _expand_steps(pool: dict, steps: list[dict], by_part: dict) -> None:
    # one reshape per tier: md can't start a second reshape while one runs, so every new member
    # of a tier is added first and the tier is grown once
    joining: dict[int, int] = {}
    for s in steps:
        if s["do"] == "join":
            run(["mdadm", "--add", by_part[s["part"]]["md"], _mkpart(s["disk"], s["part"], s["start"], s["size"])])
            md_tune_soon()
            joining[s["part"]] = joining.get(s["part"], 0) + 1
        elif s["do"] == "activate":                       # (already in the array as an idle spare)
            joining[s["part"]] = joining.get(s["part"], 0) + 1
    for part, extra in sorted(joining.items()):
        a = by_part[part]
        count = len(array_members(a["md"])) + extra
        if a["level"] == "1" and ((pool["raid"] == "shr" and count >= 3) or (pool["raid"] == "shr2" and count >= 4)):
            lvl = "5" if pool["raid"] == "shr" else "6"
            run(["mdadm", "--grow", a["md"], f"--level={lvl}"])
            a["level"] = lvl
        run(["mdadm", "--grow", a["md"], f"--raid-devices={count}"])
    for s in steps:
        if s["do"] == "new_tier":
            parts = [_mkpart(d, s["part"], s["starts"][d], s["size"]) for d in s["disks"]]
            md = f"/dev/md/cyn{pool['id']}t{s['part']}"
            for p in parts:
                run(["mdadm", "--zero-superblock", "--force", p], check=False)
            run(["mdadm", "--create", md, "--run", "--force", "--metadata=1.2", "--homehost=<none>", f"--level={s['level']}",
                 f"--raid-devices={len(parts)}", "--bitmap=internal", f"--name=cyn{pool['id']}t{s['part']}", *parts])
            _blank(md)
            run(["pvcreate", "-ff", "-y", md])
            run(["vgextend", pool["vg"], md])
            pool["arrays"].append({"md": md, "level": s["level"], "part": s["part"], "members": s["disks"]})
        elif s["do"] == "grow_part":
            a = by_part[s["part"]]
            for d in s["disks"]:
                start, size = disk_layout(d)["parts"][s["part"]]
                dev = f"/dev/{d}"
                # same start, later end: the md superblock and data stay where they are
                info = read_only(["sgdisk", "-i", str(s["part"]), dev])
                guid = re.search(r"Partition unique GUID: (\S+)", info)
                run(["sgdisk", "-d", str(s["part"]), "-n", f"{s['part']}:{start}:{start + size + s['add'] - 1}",
                     "-t", f"{s['part']}:FD00", *(["-u", f"{s['part']}:{guid.group(1)}"] if guid else []), dev])
                run(["partx", "-u", dev])                   # (resize the partition in the running kernel)
            run(["mdadm", "--grow", a["md"], "--size=max"])


class Replace(BaseModel):
    old: str
    new: str


@router.post("/pools/{pool_id}/replace")
def replace_disk(pool_id: int, body: Replace, _=Depends(require_admin)):
    """Swap a working drive for another (usually bigger) one without ever losing redundancy."""
    _native_only(next((x for x in load_pools() if x["id"] == pool_id), {}))
    pool = _pool(pool_id)
    if pool["raid"] in ("raid0", "basic"):
        raise HTTPException(400, "drives of a pool without redundancy can't be replaced in place")
    if _busy(pool):
        raise HTTPException(409, "wait until the pool is healthy and idle - or use Repair for a failed drive")
    if body.old not in pool_disks(pool):
        raise HTTPException(400, f"{body.old} is not an active drive of this pool")
    new = _free_disks([body.new])[body.new]
    sizes = {d["name"]: d["size"] for d in list_disks()}
    if new["size"] < sizes.get(body.old, 0):
        raise HTTPException(400, f"the new drive must be at least as large as {body.old}")
    dev, old = f"/dev/{body.new}", f"/dev/{body.old}"
    _scrub_disk(dev)
    run(["sh", "-c", f"sgdisk --backup=/run/cyn-pt {old} && sgdisk --load-backup=/run/cyn-pt {dev} && sgdisk -e -G {dev}"])
    run(["partprobe", dev], check=False)
    run(["udevadm", "settle"], check=False)
    old_parts = []
    for a in pool["arrays"]:
        mine = [p for d, p, role in member_states(a["md"]) if d == body.old and role == "active"]
        if not mine:
            continue
        newpart = _part(dev, a["part"])
        run(["mdadm", "--add", a["md"], newpart])
        md_tune_soon()
        run(["mdadm", a["md"], "--replace", f"/dev/{mine[0]}", "--with", newpart])
        old_parts.append((a["md"], f"/dev/{mine[0]}"))
    if not old_parts:
        raise HTTPException(400, f"{body.old} has no active part in this pool")
    # when the copy is done the old partitions are marked faulty: take them out and wipe their RAID labels
    mds = " ".join(m for m, _ in old_parts)
    clean = "; ".join(f"mdadm {m} --remove {p}; mdadm --zero-superblock {p}" for m, p in old_parts)
    serial = next((d.get("serial") for d in list_disks() if d["name"] == body.old), "") or ""
    # wipe the old drive so it shows as free - found again by serial number, and only if nothing holds it
    wipe = (f"D=$(lsblk -dnpo NAME,SERIAL | awk '$2==\"{serial}\"{{print $1}}'); "
            "if [ -n \"$D\" ] && [ -z \"$(ls /sys/class/block/$(basename $D)/holders 2>/dev/null)\" ] && "
            "! ls /sys/class/block/$(basename $D)/$(basename $D)*/holders/* >/dev/null 2>&1; then "
            "wipefs -a $D?* 2>/dev/null; wipefs -a $D; sgdisk --zap-all $D; partprobe $D; fi; ") if re.fullmatch(r"[A-Za-z0-9_.-]+", serial) else ""
    run(["systemd-run", f"--unit=cyn-replace-{body.old}-{int(time.time())}", "--collect",
         "--description", f"Cairnstone: replace {body.old} with {body.new}", "sh", "-c",
         f"for md in {mds}; do mdadm --wait $md; done; sleep 2; {clean}; {wipe}"
         "cd /opt/cairnstone/backend && CYN_STATE=/var/lib/cairnstone python3 -c "
         "'from cairnstone.storage import _save_mdadm_conf; _save_mdadm_conf()'"])
    return {"ok": True, "note": f"Copying {body.old} to {body.new} in the background. The pool stays protected throughout. "
                                f"When it's done, {body.old} is free to remove."}


class ChangeRaid(BaseModel):
    level: str            # raid5 | raid6
    disk: str


@router.post("/pools/{pool_id}/change-raid")
def change_raid(pool_id: int, body: ChangeRaid, _=Depends(require_admin)):
    """RAID 1 (2 drives) -> RAID 5 (3 drives), or RAID 5 -> RAID 6 (one more drive), while in use."""
    _native_only(next((x for x in load_pools() if x["id"] == pool_id), {}))
    pools_ = load_pools()
    pool = next((x for x in pools_ if x["id"] == pool_id), None)
    if not pool:
        raise HTTPException(404, "no such pool")
    if _busy(pool):
        raise HTTPException(409, "wait until the pool is healthy and idle")
    allowed = {("raid1", "raid5"), ("raid5", "raid6")}
    if (pool["raid"], body.level) not in allowed or len(pool["arrays"]) != 1:
        raise HTTPException(400, "possible changes: RAID 1 → RAID 5, RAID 5 → RAID 6 (for SHR, just add a drive)")
    a = pool["arrays"][0]
    members = array_members(a["md"])
    if pool["raid"] == "raid1" and len(members) != 2:
        raise HTTPException(400, "RAID 1 → RAID 5 works from a 2-drive RAID 1")
    dev, _ = _clone_layout(pool, body.disk)
    part = _part(dev, a["part"])
    run(["mdadm", "--add", a["md"], part])
    md_tune_soon()
    count = len(members) + 1
    if body.level == "raid5":
        run(["mdadm", "--grow", a["md"], "--level=5"])
        run(["mdadm", "--grow", a["md"], f"--raid-devices={count}"])
        a["level"] = "5"
    else:
        backup = os.path.join(STATE_DIR, f"reshape-{os.path.basename(a['md'])}.bak")
        run(["mdadm", "--grow", a["md"], "--level=6", f"--raid-devices={count}", f"--backup-file={backup}"])
        a["level"] = "6"
    pool["raid"] = body.level
    a["members"] = members + [body.disk]
    _grow_when_reshaped(pool)
    _save_mdadm_conf()
    save_pools(pools_)
    return {"ok": True, "note": "The conversion runs in the background and can take hours; the volume stays usable."}


class RemovePool(BaseModel):
    confirm: str            # the pool's name, typed by the user


def guard_mountpoint(mount: str) -> str:
    """The folder a pool is mounted on (on the system disk) is made immutable, so that while the pool is not
    mounted nothing - a login creating a home folder, a sync, a backup - can write there and fill the system disk
    with files that then vanish under the pool once it is back. When the pool is mounted, the folder underneath
    is reached through a bind mount of / in a private mount namespace (the pool itself is never touched).
    Returns "guarded", "not-empty" (files are already hidden there - left alone, and reported) or "" (dev/error)."""
    if DEV or not re.fullmatch(r"/volume\d+", mount or ""):
        return ""
    os.makedirs(mount, exist_ok=True)
    script = ('set -e; t=$(mktemp -d /run/cyn-under.XXXXXX); mount --bind / "$t"; d="$t$1"; '
              'if [ -n "$(ls -A "$d")" ]; then r=not-empty; else chattr +i "$d"; r=guarded; fi; '
              'umount "$t"; rmdir "$t"; echo "$r"')
    try:
        r = subprocess.run(["unshare", "--mount", "--propagation", "private", "sh", "-c", script, "sh", mount],
                           capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return r.stdout.strip() if r.returncode == 0 else ""


def unguard_mountpoint(mount: str) -> None:
    if not DEV and not os.path.ismount(mount):
        subprocess.run(["chattr", "-i", mount], capture_output=True)


def pool_users(pool: dict) -> list[str]:
    """What still lives on a pool (removing it would destroy these)."""
    mount = pool["mount"].rstrip("/") + "/"
    out = []
    from . import shares as shares_mod
    out += [f"shared folder {s['name']}" for s in shares_mod.load() if (s.get("cipher") or s["path"]).startswith(mount)]
    try:
        from . import san
        out += [f"iSCSI LUN {lun['name']}" for lun in san.load().get("luns", []) if lun.get("pool_id") == pool["id"]]
    except Exception:
        pass
    try:
        from . import vault
        if vault.load().get("enabled") and vault.load().get("pool_id") == pool["id"]:
            out.append("the Backup Vault")
    except Exception:
        pass
    try:
        cfg = json.load(open("/etc/docker/daemon.json")) if not DEV else {}
        if str(cfg.get("data-root", "")).startswith(mount):
            out.append("Docker's data (Container Manager)")
    except (OSError, ValueError):
        pass
    # anything else kept on the pool outside shared folders (virtual machines, mailboxes, calendars, ...)
    shared = {os.path.realpath(s.get("cipher") or s["path"]) for s in shares_mod.load()}
    try:
        names = sorted(os.listdir(pool["mount"]))
    except OSError:
        names = []
    for name in names:
        p = os.path.join(pool["mount"], name)
        if name in POOL_SCRATCH or os.path.realpath(p) in shared or not _has_files(p):
            continue
        out.append(POOL_DATA.get(name, f"the folder {name}") + f" ({name})" * (name in POOL_DATA))
    return out


POOL_SCRATCH = {"lost+found", ".cynthology-work", "@cynthology", "@cyn-uploads", POOL_META}
# (@cynthology: copies of the settings, also kept on other pools; @cyn-uploads: unfinished uploads;
#  POOL_META: the pool's own name tag, written by the NAS - none of them is the owner's data)
POOL_DATA = {"@vms": "virtual machines", "@mail": "the mail server's mailboxes", "@cyn-dav": "calendars and contacts",
             "@docker": "Docker's data (Container Manager)", "@vault": "the Backup Vault's data"}


def _has_files(path: str) -> bool:
    """True if anything but empty folders is below path (never following links)."""
    if os.path.islink(path) or not os.path.isdir(path):
        return True                                   # (a file or link of its own at the pool's top)
    try:
        for _, _, names in os.walk(path):
            if names:
                return True
    except OSError:
        return True
    return False


@router.delete("/pools/{pool_id}")
def remove_pool(pool_id: int, body: RemovePool, _=Depends(require_admin)):
    """Delete a storage pool and erase its drives. Refused while anything still uses it."""
    pools_ = load_pools()
    pool = next((x for x in pools_ if x["id"] == pool_id), None)
    if not pool:
        raise HTTPException(404, "no such pool")
    if body.confirm.strip() != pool["label"]:
        raise HTTPException(400, f"type the pool's name ({pool['label']}) to confirm")
    users = pool_users(pool)
    if users:
        raise HTTPException(409, "still in use: " + ", ".join(users) + " - delete or move them first")
    disks = (sorted({d for a in pool["arrays"] for d, _p, _r in member_states(a["md"])}) if not DEV and pool["arrays"]
             else pool_disks(pool))
    if pool.get("cache"):
        remove_cache(pool_id)
    if not DEV:
        if os.path.ismount(pool["mount"]):
            r = subprocess.run(["umount", pool["mount"]], capture_output=True, text=True)
            if r.returncode != 0:
                raise HTTPException(409, f"{pool['mount']} is busy: {r.stderr.strip()}")
        lines = open("/etc/fstab").read().splitlines()
        write_atomic("/etc/fstab.new", "\n".join(ln for ln in lines if not (len(ln.split()) > 1 and ln.split()[1] == pool["mount"])) + "\n")
        os.replace("/etc/fstab.new", "/etc/fstab")
        if pool.get("vg"):
            run(["vgchange", "-an", pool["vg"]], check=False)
            run(["vgremove", "-ff", "-y", pool["vg"]], check=False)
        for a in pool["arrays"]:
            run(["pvremove", "-ff", "-y", a["md"]], check=False)
            run(["mdadm", "--stop", a["md"]], check=False)
        for d in disks:
            if pool.get("zoned"):
                _refuse_if_in_use(f"/dev/{d}")
                run(["blkzone", "reset", f"/dev/{d}"], check=False)
            else:
                _scrub_disk(f"/dev/{d}")
        unguard_mountpoint(pool["mount"])
        try:
            os.rmdir(pool["mount"])
        except OSError:
            pass
        _save_mdadm_conf(initramfs=True)
    save_pools([x for x in pools_ if x["id"] != pool_id])
    return {"ok": True, "erased": disks}


if __name__ == "__main__":
    import sys
    if sys.argv[1:] == ["scrub-due"]:
        print("scrubs started for pools:", scrub_due())
        try:
            from . import configbackup               # (tonight's settings copy onto every pool)
            print("configuration copies:", ", ".join(configbackup.run_auto()) or "off")
        except Exception as e:  # noqa: BLE001
            print("configuration copy failed:", e)
        try:
            print("drive self-tests started:", ", ".join(smart_due()) or "none due")
        except Exception as e:  # noqa: BLE001     (a self-test problem mustn't hide the scrubs' result)
            print("drive self-tests failed:", e)
    elif sys.argv[1:2] == ["assemble-at-boot"]:
        print("repaired:", ", ".join(assemble_at_boot()) or "nothing needed")
