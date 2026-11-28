"""Virtual Machine Manager: virtual machines with QEMU/KVM through libvirt (installed on request).

Each VM lives in <volume>/@vms/<name>/ - only root can reach it - as its own Btrfs subvolume (when the
volume is Btrfs), with copy-on-write off for its disk images:

    disk0.qcow2      the system disk (more: disk1.qcow2, ...)
    nvram.fd         UEFI settings (UEFI VMs)
    .snapshots/<id>  read-only snapshots of the whole folder (disk + UEFI settings together)

libvirt holds the VM definition (with our settings in <metadata>). Snapshots are Btrfs snapshots of the
folder, taken while the VM is off or - crash-consistent, like pulling the plug - while it runs; libvirt's
own snapshots can't do UEFI VMs.

Network: "lan" puts the VM on your network next to the NAS (macvtap on the NAS's network port: no
change to the NAS's own network settings; the NAS and the VM can't reach each other directly that way,
everything else can), "nat" behind the NAS (libvirt's default network).
Console: noVNC in the browser; the VM's screen is passed through the web server (an authenticated
WebSocket) - VNC itself only listens on 127.0.0.1.
"""
import asyncio
import json
import os
import re
import secrets
import shutil
import subprocess
import time
import xml.etree.ElementTree as ET
from xml.sax.saxutils import escape

from fastapi import APIRouter, Depends, HTTPException, WebSocket
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from .auth import require_admin
from .util import DEV, STATE_DIR, run

router = APIRouter(prefix="/api/vms", tags=["vms"])
public = APIRouter(tags=["vms"])
PACKAGES = ["qemu-system-x86", "qemu-utils", "libvirt-daemon-system", "libvirt-clients", "ovmf", "swtpm", "swtpm-tools", "novnc"]
INSTALL_UNIT = "cynthology-vmm-install"
LOG = os.path.join(STATE_DIR, "vmm-install.log")
NOVNC = "/usr/share/novnc"
NS = "https://cynthology.org/vm"
NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,39}")
DEV_VMS: dict[str, dict] = {}


def installed() -> bool:
    return DEV or (shutil.which("virsh") is not None and os.path.exists("/usr/bin/qemu-system-x86_64"))


def _unit_active(unit: str) -> bool:
    if DEV:
        return False
    return subprocess.run(["systemctl", "is-active", unit], capture_output=True, text=True).stdout.strip() in ("active", "activating")


def kvm() -> bool:
    """Hardware virtualisation available (otherwise VMs still run, but much slower: emulated)."""
    return DEV or os.path.exists("/dev/kvm")


def virsh(*args: str, check: bool = True) -> str:
    return run(["virsh", "-c", "qemu:///system", *args], check=check)


def _name(name: str) -> str:
    if not NAME_RE.fullmatch(name or ""):
        raise HTTPException(400, "name: letters, digits, - and _ (up to 40), starting with a letter or digit")
    return name


# ---------- the VM definition (pure; unit tested) ----------

class VMSpec(BaseModel):
    name: str
    os: str = "linux"                 # linux | windows | other
    cpus: int = Field(2, ge=1, le=64)
    memory_mb: int = Field(2048, ge=128, le=1024 * 1024)
    uefi: bool = True
    network: str = "lan"              # lan | nat | none
    iso: str = ""                     # File Station path of an installer image, or ""
    autostart: bool = False


def render_xml(spec: VMSpec, folder: str, disks: list[str], iso_path: str = "", nic: str = "", kvm_ok: bool = True,
               mac: str = "", tpm: bool = False) -> str:
    """libvirt domain XML. Windows gets SATA disks and an e1000e network card (its installer has no
    virtio drivers), a TPM 2.0 and the local clock; everything else virtio."""
    win = spec.os == "windows"
    bus, dev = ("sata", "sd") if win else ("virtio", "vd")
    e = escape
    x = [f"<domain type='{'kvm' if kvm_ok else 'qemu'}'>", f"  <name>{e(spec.name)}</name>",
         f"  <metadata><cyn:vm xmlns:cyn='{NS}'><cyn:os>{e(spec.os)}</cyn:os><cyn:network>{e(spec.network)}</cyn:network>"
         f"<cyn:iso>{e(spec.iso)}</cyn:iso></cyn:vm></metadata>",
         f"  <memory unit='MiB'>{spec.memory_mb}</memory>", f"  <vcpu>{spec.cpus}</vcpu>",
         f"  <os{' firmware=' + chr(39) + 'efi' + chr(39) if spec.uefi else ''}>",
         "    <type arch='x86_64' machine='q35'>hvm</type>"]
    if spec.uefi:
        x.append(f"    <nvram>{e(os.path.join(folder, 'nvram.fd'))}</nvram>")
    x += ["    <boot dev='hd'/>", "    <boot dev='cdrom'/>", "    <bootmenu enable='yes' timeout='2000'/>", "  </os>",
          "  <features><acpi/><apic/>" + ("<hyperv mode='passthrough'/>" if win and kvm_ok else "") + "</features>"]
    if kvm_ok:
        x.append("  <cpu mode='host-passthrough'/>")
    x += [f"  <clock offset='{'localtime' if win else 'utc'}'/>", "  <on_poweroff>destroy</on_poweroff>",
          "  <on_reboot>restart</on_reboot>", "  <on_crash>restart</on_crash>", "  <devices>"]
    for i, d in enumerate(disks):
        x.append(f"    <disk type='file' device='disk'><driver name='qemu' type='qcow2' discard='unmap'/>"
                 f"<source file='{e(os.path.join(folder, d))}'/><target dev='{dev}{chr(97 + i)}' bus='{bus}'/></disk>")
    x.append("    <disk type='file' device='cdrom'><driver name='qemu' type='raw'/>"
             + (f"<source file='{e(iso_path)}'/>" if iso_path else "")
             + f"<target dev='sd{chr(97 + (len(disks) if win else 0))}' bus='sata'/><readonly/></disk>")
    model = "e1000e" if win else "virtio"
    macx = f"<mac address='{e(mac)}'/>" if mac else ""
    if spec.network == "lan" and nic:
        x.append(f"    <interface type='direct'>{macx}<source dev='{e(nic)}' mode='bridge'/><model type='{model}'/></interface>")
    elif spec.network in ("nat", "lan"):        # (lan without a known network port: behind the NAS instead)
        x.append(f"    <interface type='network'>{macx}<source network='default'/><model type='{model}'/></interface>")
    x += ["    <graphics type='vnc' port='-1' autoport='yes' listen='127.0.0.1'/>",
          # (standard VGA: the firmware - BIOS or UEFI - can draw on it, so the console shows the boot screens and
          # installers; virtio-gpu here has no VGA mode and stays blank until the guest's own driver starts)
          "    <video><model type='vga' vram='16384'/></video>",
          "    <controller type='usb' model='qemu-xhci'/>", "    <input type='tablet' bus='usb'/>",
          "    <channel type='unix'><target type='virtio' name='org.qemu.guest_agent.0'/></channel>",
          "    <memballoon model='virtio'/>"]
    if tpm and win:
        x.append("    <tpm model='tpm-crb'><backend type='emulator' version='2.0'/></tpm>")
    x += ["  </devices>", "</domain>"]
    return "\n".join(x) + "\n"


# ---------- where VMs live ----------

def _pools() -> list[dict]:
    from .storage import load_pools
    return [p for p in load_pools() if DEV or os.path.ismount(p["mount"])]


def _root_dir(path: str) -> str:
    os.makedirs(path, mode=0o711, exist_ok=True)
    st = os.lstat(path)
    if not os.path.isdir(path) or os.path.islink(path) or st.st_uid != os.geteuid():
        raise HTTPException(500, f"{path} isn't a folder of the system")
    return path


def _btrfs(path: str) -> bool:
    return not DEV and subprocess.run(["stat", "-f", "-c", "%T", path], capture_output=True, text=True).stdout.strip() == "btrfs"


def folder_of(name: str) -> str | None:
    for p in _pools():
        d = os.path.join(p["mount"], "@vms", name)
        if os.path.isdir(d):
            return d
    return None


def _nic() -> str:
    """The NAS's own network port (the one with the default route) - VMs on the LAN sit next to it."""
    if DEV:
        return "eth0"
    out = subprocess.run(["ip", "-j", "route", "show", "default"], capture_output=True, text=True).stdout
    try:
        return json.loads(out)[0]["dev"]
    except (ValueError, IndexError, KeyError):
        return ""


def _iso_path(path: str, user: dict) -> str:
    """An installer image from a shared folder (File Station path) -> its real path."""
    if not path:
        return ""
    from . import files
    _, full = files.resolve(user, path)
    if not os.path.isfile(full) or not full.lower().endswith((".iso", ".img")):
        raise HTTPException(400, "choose an .iso (or .img) file")
    return full


# ---------- reading VMs ----------

def _state(name: str) -> str:
    if DEV:
        return DEV_VMS.get(name, {}).get("state", "shut off")
    return virsh("domstate", name, check=False).strip() or "unknown"


def _meta(root: ET.Element) -> dict:
    m = root.find(f"metadata/{{{NS}}}vm")
    get = (lambda k: (m.findtext(f"{{{NS}}}{k}") or "") if m is not None else "")
    return {"os": get("os") or "other", "network": get("network") or "nat", "iso": get("iso")}


def info(name: str) -> dict:
    if DEV:
        return {"name": name, **DEV_VMS[name]}
    x = virsh("dumpxml", "--inactive", name)
    root = ET.fromstring(x)
    meta = _meta(root)
    disks = [d.find("source").get("file") for d in root.findall("devices/disk[@device='disk']") if d.find("source") is not None]
    cd = root.find("devices/disk[@device='cdrom']/source")
    st = _state(name)
    out = {"name": name, "state": st, "running": st == "running", "cpus": int(root.findtext("vcpu") or 1),
           "memory_mb": int(root.findtext("memory") or 0) // 1024 if root.find("memory").get("unit", "KiB") == "KiB"
           else int(root.findtext("memory") or 0),
           "uefi": root.find("os").get("firmware") == "efi", **meta, "iso_loaded": cd is not None,
           "autostart": "enable" in virsh("dominfo", name, check=False).split("Autostart:")[-1].split("\n")[0],
           "disks": [{"file": os.path.basename(d), "size": _disk_size(d)} for d in disks]}
    folder = folder_of(name)
    out["location"] = os.path.dirname(os.path.dirname(folder)) if folder else None
    out["snapshots_supported"] = bool(folder) and _btrfs(folder)
    if st == "running":
        out["ip"] = _ips(name)
    return out


def _disk_size(path: str) -> int:
    try:
        return json.loads(subprocess.run(["qemu-img", "info", "-U", "--output=json", path], capture_output=True, text=True).stdout)["virtual-size"]
    except (ValueError, KeyError):
        return 0


def _ips(name: str) -> list[str]:
    for src in ("agent", "lease", "arp"):
        out = virsh("domifaddr", name, "--source", src, check=False)
        ips = re.findall(r"ipv4\s+(\d+\.\d+\.\d+\.\d+)", out)
        if ips:
            return ips
    return []


def list_vms() -> list[str]:
    if DEV:
        return sorted(DEV_VMS)
    return [n for n in virsh("list", "--all", "--name").split() if n]


# ---------- API ----------

@router.get("")
def status(_=Depends(require_admin)):
    import psutil
    base = {"installed": installed(), "installing": _unit_active(INSTALL_UNIT), "kvm": kvm(),
            "memory_total": psutil.virtual_memory().total, "memory_free": psutil.virtual_memory().available,
            "cpus": os.cpu_count(), "locations": [{"mount": p["mount"], "label": p.get("label", "")} for p in _pools()]}
    if not base["installed"] or base["installing"]:
        return {**base, "installed": base["installed"] and not base["installing"], "vms": []}
    try:
        names = list_vms()
    except HTTPException as e:              # (libvirt not running: say so instead of failing)
        return {**base, "vms": [], "error": f"libvirt isn't answering: {e.detail}"}
    vms = []
    for n in names:
        try:
            vms.append(info(n))
        except Exception as e:                 # (a VM made outside Cynthology must not break the list)
            vms.append({"name": n, "state": _state(n), "error": str(e)[:200]})
    return {**base, "vms": vms}


@router.post("/install")
def install(_=Depends(require_admin)):
    if installed():
        return {"ok": True}
    if _unit_active(INSTALL_UNIT):
        raise HTTPException(409, "already installing")
    script = ("set -e; export DEBIAN_FRONTEND=noninteractive; apt-get update -q || true; "
              f"apt-get install -y -q --no-install-recommends {' '.join(PACKAGES)}; "
              "systemctl enable --now libvirtd; "
              "virsh -c qemu:///system net-info default >/dev/null 2>&1 && "
              "{ virsh -c qemu:///system net-autostart default; virsh -c qemu:///system net-start default || true; }")
    run(["systemd-run", f"--unit={INSTALL_UNIT}", "--collect", f"--property=StandardOutput=file:{LOG}",
         f"--property=StandardError=file:{LOG}", "sh", "-c", script])
    return {"ok": True}


@router.get("/install/log")
def install_log(_=Depends(require_admin)):
    try:
        return {"log": open(LOG, errors="replace").read()[-8000:], "running": _unit_active(INSTALL_UNIT)}
    except OSError:
        return {"log": "", "running": _unit_active(INSTALL_UNIT)}


class Create(VMSpec):
    location: str = ""                # a pool's mount point (default: the first)
    disk_gb: int = Field(32, ge=1, le=64 * 1024)
    import_image: str = ""            # File Station path of a disk image (qcow2, vmdk, vdi, vhd(x), raw) instead of a new disk
    start: bool = True


@router.post("")
def create(body: Create, user=Depends(require_admin)):
    name = _name(body.name)
    if not installed():
        raise HTTPException(400, "install Virtual Machine Manager first")
    if name in list_vms():
        raise HTTPException(409, "a VM with this name exists")
    if body.os not in ("linux", "windows", "other") or body.network not in ("lan", "nat", "none"):
        raise HTTPException(400, "bad os or network")
    pools = _pools()
    pool = next((p for p in pools if p["mount"] == body.location), pools[0] if pools and not body.location else None)
    if not pool:
        raise HTTPException(400, "choose a volume (create a storage pool first)")
    iso = _iso_path(body.iso, user)
    src_image = _iso_path_any(body.import_image, user) if body.import_image else ""
    if DEV:
        DEV_VMS[name] = {"state": "shut off", "running": False, "cpus": body.cpus, "memory_mb": body.memory_mb, "os": body.os,
                         "network": body.network, "uefi": body.uefi, "iso": body.iso, "iso_loaded": bool(iso), "autostart": body.autostart,
                         "disks": [{"file": "disk0.qcow2", "size": body.disk_gb << 30}], "location": pool["mount"], "snapshots_supported": True}
        return {"ok": True}
    base = _root_dir(os.path.join(pool["mount"], "@vms"))
    folder = os.path.join(base, name)
    if os.path.lexists(folder):
        raise HTTPException(409, f"{folder} already exists")
    if _btrfs(base):
        run(["btrfs", "subvolume", "create", folder])
    else:
        os.mkdir(folder, 0o711)
    try:
        run(["chattr", "+C", folder], check=False)          # (no copy-on-write for disk images: much faster)
        disk = os.path.join(folder, "disk0.qcow2")
        if src_image:
            run(["qemu-img", "convert", "-p", "-O", "qcow2", src_image, disk])
            if body.disk_gb << 30 > _disk_size(disk):
                run(["qemu-img", "resize", disk, f"{body.disk_gb}G"])
        else:
            run(["qemu-img", "create", "-f", "qcow2", disk, f"{body.disk_gb}G"])
        os.chmod(folder, 0o711)                             # (the VM process may pass; nobody may look)
        os.chmod(disk, 0o600)
        tpm = body.os == "windows" and shutil.which("swtpm") is not None
        xml = render_xml(body, folder, ["disk0.qcow2"], iso, _nic(), kvm(), tpm=tpm)
        path = os.path.join(folder, "domain.xml")
        with open(path, "w") as f:
            f.write(xml)
        virsh("define", path)
        if body.autostart:
            virsh("autostart", name)
        if body.start:
            virsh("start", name)
    except Exception:
        virsh("undefine", name, "--nvram", check=False)
        _remove_folder(folder)
        raise
    return {"ok": True}


def _iso_path_any(path: str, user: dict) -> str:
    from . import files
    _, full = files.resolve(user, path)
    if not os.path.isfile(full):
        raise HTTPException(400, "choose a disk image file")
    return full


def _remove_folder(folder: str) -> None:
    if not folder or "/@vms/" not in folder:
        return
    snaps = os.path.join(folder, ".snapshots")
    if os.path.isdir(snaps):
        for s in os.listdir(snaps):
            subprocess.run(["btrfs", "subvolume", "delete", os.path.join(snaps, s)], capture_output=True)
    if subprocess.run(["btrfs", "subvolume", "delete", folder], capture_output=True).returncode != 0:
        shutil.rmtree(folder, ignore_errors=True)


class Edit(BaseModel):
    cpus: int | None = Field(None, ge=1, le=64)
    memory_mb: int | None = Field(None, ge=128, le=1024 * 1024)
    iso: str | None = None            # "" ejects
    autostart: bool | None = None
    grow_disk_gb: int | None = Field(None, ge=1, le=64 * 1024)


@router.put("/{name}")
def edit(name: str, body: Edit, user=Depends(require_admin)):
    _name(name)
    if DEV:
        DEV_VMS[name].update({k: v for k, v in body.model_dump().items() if v is not None and k in DEV_VMS[name]})
        return {"ok": True}
    running = _state(name) == "running"
    if (body.cpus or body.memory_mb or body.grow_disk_gb) and running:
        raise HTTPException(409, "shut the VM down first to change its processors, memory or disk")
    if body.cpus:
        virsh("setvcpus", name, str(body.cpus), "--config", "--maximum")
        virsh("setvcpus", name, str(body.cpus), "--config")
    if body.memory_mb:
        virsh("setmaxmem", name, f"{body.memory_mb}M", "--config")
        virsh("setmem", name, f"{body.memory_mb}M", "--config")
    if body.iso is not None:
        path = _iso_path(body.iso, user)
        root = ET.fromstring(virsh("dumpxml", "--inactive", name))
        target = root.find("devices/disk[@device='cdrom']/target").get("dev")
        flags = ["--config"] + (["--live"] if running else [])
        if path:
            virsh("change-media", name, target, path, "--insert", "--force", *flags)
        else:
            virsh("change-media", name, target, "--eject", "--force", *flags, check=False)
        _set_meta(name, "iso", body.iso)
    if body.autostart is not None:
        virsh("autostart", name, *([] if body.autostart else ["--disable"]))
    if body.grow_disk_gb:
        folder = folder_of(name)
        disk = os.path.join(folder, "disk0.qcow2") if folder else ""
        if not disk or body.grow_disk_gb << 30 <= _disk_size(disk):
            raise HTTPException(400, "the disk can only grow")
        run(["qemu-img", "resize", disk, f"{body.grow_disk_gb}G"])
    return {"ok": True}


def _set_meta(name: str, key: str, value: str) -> None:
    root = ET.fromstring(virsh("dumpxml", "--inactive", name))
    meta = {**_meta(root), key: value}
    xml = (f"<cyn:vm xmlns:cyn='{NS}'>" + "".join(f"<cyn:{k}>{escape(v)}</cyn:{k}>" for k, v in meta.items()) + "</cyn:vm>")
    virsh("metadata", name, NS, "--key", "cyn", "--set", xml, "--config")


@router.delete("/{name}")
def delete(name: str, _=Depends(require_admin)):
    _name(name)
    if DEV:
        DEV_VMS.pop(name, None)
        return {"ok": True}
    if _state(name) == "running":
        raise HTTPException(409, "shut the VM down first")
    folder = folder_of(name)
    virsh("undefine", name, "--nvram", "--tpm", check=False)
    virsh("undefine", name, check=False)
    _remove_folder(folder)
    return {"ok": True}


# ---------- snapshots (Btrfs, of the VM's whole folder) ----------

SNAP_RE = re.compile(r"\d{8}-\d{6}(-\d{1,3})?")


@router.get("/{name}/snapshots")
def snapshots(name: str, _=Depends(require_admin)):
    _name(name)
    folder = folder_of(name)
    d = os.path.join(folder, ".snapshots") if folder else ""
    if DEV or not d or not os.path.isdir(d):
        return []
    out = []
    for s in sorted(os.listdir(d), reverse=True):
        if SNAP_RE.fullmatch(s):
            note = ""
            try:
                note = open(os.path.join(d, s, ".note")).read()[:200]
            except OSError:
                pass
            out.append({"id": s, "time": int(time.mktime(time.strptime(s[:15], "%Y%m%d-%H%M%S"))), "note": note})
    return out


class SnapNote(BaseModel):
    note: str = Field("", max_length=200)


@router.post("/{name}/snapshots")
def take_snapshot(name: str, body: SnapNote, _=Depends(require_admin)):
    _name(name)
    folder = folder_of(name)
    if not folder or not _btrfs(folder):
        raise HTTPException(400, "snapshots need the VM on a Btrfs volume")
    d = os.path.join(folder, ".snapshots")
    os.makedirs(d, mode=0o700, exist_ok=True)
    sid = base = time.strftime("%Y%m%d-%H%M%S")
    n = 1
    while os.path.lexists(os.path.join(d, sid)):          # (two snapshots in the same second: e.g. going back right away)
        n += 1
        sid = f"{base}-{n}"
    running = _state(name) == "running"
    if running:      # (let the guest write out what it has, if its agent is installed: a cleaner snapshot)
        virsh("domfsfreeze", name, check=False)
    try:
        if body.note:
            with open(os.path.join(folder, ".note"), "w") as f:
                f.write(body.note)
        run(["btrfs", "subvolume", "snapshot", "-r", folder, os.path.join(d, sid)])
    finally:
        if running:
            virsh("domfsthaw", name, check=False)
        try:
            os.remove(os.path.join(folder, ".note"))
        except OSError:
            pass
    return {"ok": True, "id": sid}


@router.post("/{name}/snapshots/{sid}/revert")
def revert(name: str, sid: str, _=Depends(require_admin)):
    """Back to a snapshot: the VM must be off; its disks and UEFI settings are replaced by the snapshot's
    (a snapshot of the current state is taken first, so nothing is lost)."""
    _name(name)
    if not SNAP_RE.fullmatch(sid):
        raise HTTPException(400, "bad snapshot")
    if _state(name) == "running":
        raise HTTPException(409, "shut the VM down first")
    folder = folder_of(name)
    snap = os.path.join(folder or "", ".snapshots", sid)
    if not folder or not os.path.isdir(snap):
        raise HTTPException(404, "no such snapshot")
    take_snapshot(name, SnapNote(note=f"before going back to {sid}"))
    for f in os.listdir(snap):
        if f in (".snapshots", ".note"):
            continue
        r = subprocess.run(["cp", "-a", "--reflink=auto", os.path.join(snap, f), os.path.join(folder, f + ".restoring")],
                           capture_output=True, text=True)
        if r.returncode != 0:
            raise HTTPException(500, "restoring failed: " + r.stderr.strip()[-200:])
        os.replace(os.path.join(folder, f + ".restoring"), os.path.join(folder, f))
    return {"ok": True}


@router.delete("/{name}/snapshots/{sid}")
def delete_snapshot(name: str, sid: str, _=Depends(require_admin)):
    _name(name)
    if not SNAP_RE.fullmatch(sid):
        raise HTTPException(400, "bad snapshot")
    folder = folder_of(name)
    if folder:
        run(["btrfs", "subvolume", "delete", os.path.join(folder, ".snapshots", sid)])
    return {"ok": True}


# ---------- console (noVNC through an authenticated WebSocket) ----------

_TICKETS: dict[str, tuple[float, str]] = {}


@router.post("/{name}/console")
def console_ticket(name: str, _=Depends(require_admin)):
    """A single-use, 60-second ticket for the console page (a WebSocket can't send the sign-in header)."""
    _name(name)
    if not DEV and _state(name) != "running":
        raise HTTPException(409, "start the VM first")
    now = time.time()
    for k in [k for k, v in _TICKETS.items() if v[0] < now]:
        del _TICKETS[k]
    t = secrets.token_urlsafe(24)
    _TICKETS[t] = (now + 60, name)
    return {"url": f"/static/vmconsole.html#{t}", "ticket": t}


def _vnc_port(name: str) -> int:
    out = virsh("domdisplay", "--type", "vnc", name, check=False).strip()          # vnc://127.0.0.1:0
    m = re.search(r":(\d+)$", out)
    if not m:
        raise HTTPException(409, "the VM has no screen")
    return 5900 + int(m.group(1))


@public.websocket("/api/vms/console")
async def console(ws: WebSocket, ticket: str = ""):
    exp, name = _TICKETS.pop(ticket, (0, ""))
    if exp < time.time():
        await ws.close(code=4403)
        return
    await ws.accept(subprotocol="binary" if "binary" in ws.scope.get("subprotocols", []) else None)
    try:
        reader, writer = await asyncio.open_connection("127.0.0.1", _vnc_port(name))
    except (OSError, HTTPException):
        await ws.close(code=4404)
        return

    async def up():
        try:
            while True:
                msg = await ws.receive()
                if msg["type"] == "websocket.disconnect":
                    break
                data = msg.get("bytes") or (msg.get("text") or "").encode()
                writer.write(data)
                await writer.drain()
        finally:
            writer.close()

    async def down():
        while True:
            data = await reader.read(65536)
            if not data:
                break
            await ws.send_bytes(data)

    tasks = [asyncio.create_task(up()), asyncio.create_task(down())]
    await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    for t in tasks:
        t.cancel()
    try:
        await ws.close()
    except RuntimeError:
        pass


@public.get("/novnc/{path:path}")
def novnc(path: str):
    """noVNC's own files (Debian's package), for the console page."""
    full = os.path.realpath(os.path.join(NOVNC, path))
    if not full.startswith(NOVNC + "/") or not os.path.isfile(full):
        raise HTTPException(404, "not found")
    return FileResponse(full, headers={"Cache-Control": "max-age=86400"},
                        media_type="text/javascript" if full.endswith(".js") else None)


# (last: the generic /{name}/{action} must not catch /snapshots or /console)
ACTIONS = {"start": ["start"], "shutdown": ["shutdown"], "stop": ["destroy"], "reboot": ["reboot"],
           "reset": ["reset"], "suspend": ["suspend"], "resume": ["resume"]}


@router.post("/{name}/{action}")
def action(name: str, action: str, _=Depends(require_admin)):
    _name(name)
    if action not in ACTIONS:
        raise HTTPException(404, "unknown action")
    if DEV:
        DEV_VMS[name]["state"] = "running" if action in ("start", "reboot", "reset", "resume") else "shut off"
        DEV_VMS[name]["running"] = DEV_VMS[name]["state"] == "running"
        return {"ok": True}
    virsh(ACTIONS[action][0], name)
    return {"ok": True}
