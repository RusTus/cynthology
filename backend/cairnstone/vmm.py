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
import errno
import json
import os
import re
import secrets
import shutil
import subprocess
import time
import xml.etree.ElementTree as ET
from xml.sax.saxutils import escape

from fastapi import APIRouter, Depends, HTTPException, Request, WebSocket
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from .auth import require_admin
from .util import DEV, run, STATE_DIR, write_atomic

router = APIRouter(prefix="/api/vms", tags=["vms"])
public = APIRouter(tags=["vms"])
PACKAGES = ["qemu-system-x86", "qemu-utils", "libvirt-daemon-system", "libvirt-clients", "ovmf", "swtpm", "swtpm-tools", "novnc"]
INSTALL_UNIT = "cairnstone-vmm-install"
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
    e = (lambda v: escape(str(v), {"'": "&apos;", '"': "&quot;"}))         # (attributes are single-quoted)
    x = [f"<domain type='{'kvm' if kvm_ok else 'qemu'}'>", f"  <name>{e(spec.name)}</name>",
         f"  <metadata><cyn:vm xmlns:cyn='{NS}'><cyn:os>{e(spec.os)}</cyn:os><cyn:network>{e(spec.network)}</cyn:network>"
         f"<cyn:iso>{e(spec.iso)}</cyn:iso><cyn:port>{e(getattr(spec, 'port', '') or '')}</cyn:port></cyn:vm></metadata>",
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
    # (VNC on a Unix socket in libvirt's own private folder - not a TCP port every program on the NAS could open)
    x += ["    <graphics type='vnc'><listen type='socket'/></graphics>",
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


def ports() -> list[str]:
    """Where a VM 'on your network' can sit: the NAS's wired ports, bonds and VLANs (e.g. enp3s0, bond0,
    enp3s0.20 - a VLAN set up in Control Panel > Network, with or without an address for the NAS)."""
    if DEV:
        return ["enp3s0", "enp5s0f0", "enp3s0.20"]
    from .network import SKIP, physical_nics
    member = lambda n: os.path.exists(f"/sys/class/net/{n}/master")      # (in a bond: use the bond)
    phys = [n for n in physical_nics() if not os.path.exists(f"/sys/class/net/{n}/wireless") and not member(n)]
    extra = [n for n in sorted(os.listdir("/sys/class/net"))
             if os.path.isdir(f"/sys/class/net/{n}") and not n.startswith(SKIP) and not n.startswith(("macvtap", "lo"))
             and n not in phys and not member(n)
             and (os.path.isdir(f"/sys/class/net/{n}/bonding") or os.path.exists(f"/proc/net/vlan/{n}"))]
    return phys + extra


DIRECT_IF = re.compile(r"(<interface type=['\"]direct['\"]>.*?<source dev=['\"])([^'\"]*)(['\"])", re.S)


def retarget(xml: str, want: str) -> str:
    """The domain XML with its 'on your network' interface(s) on port `want` - only that attribute changes,
    nothing else in the definition is rewritten (pure; unit tested)."""
    return DIRECT_IF.sub(lambda m: m.group(1) + want + m.group(3), xml) if want else xml


def _wanted_port(xml: str) -> str:
    m = re.search(r"<cyn:port>([^<]*)</cyn:port>", xml)
    return (m.group(1).strip() if m else "") or _nic()


def follow_port(name: str) -> bool:
    """Before a start: a VM on 'Automatic' moves to the port the NAS uses now (a card or cable may have
    moved since); one set to a port keeps it. Changes the saved definition (applies from this start)."""
    if DEV:
        return False
    xml = virsh("dumpxml", "--inactive", name)
    new = retarget(xml, _wanted_port(xml))
    if new == xml:
        return False
    path = f"/run/cairnstone/vm-{name}.xml"
    os.makedirs(os.path.dirname(path), exist_ok=True)
    write_atomic(path, new)
    try:
        virsh("define", path)
    finally:
        os.unlink(path)
    return True


def follow_ports_at_boot() -> None:
    """At start-up, before libvirt (and its auto-starting VMs): the saved definitions follow the port
    the NAS uses now. libvirt reads /etc/libvirt/qemu/*.xml when it starts."""
    d = "/etc/libvirt/qemu"
    for f in sorted(os.listdir(d)) if os.path.isdir(d) else []:
        if not f.endswith(".xml"):
            continue
        path = os.path.join(d, f)
        try:
            xml = open(path).read()
            new = retarget(xml, _wanted_port(xml))
            if new != xml:
                write_atomic(path, new)
                print(f"{f}: network port set to {_wanted_port(xml)}", flush=True)
        except OSError as e:
            print(f"{f}: {e}", flush=True)


def _open_share_file(path: str, user: dict, exts: tuple | None = None) -> int:
    """A file from a shared folder (File Station path), opened without following links (fd)."""
    from . import files, safepath
    share, full = files.resolve(user, path)
    if exts and not full.lower().endswith(exts):
        raise HTTPException(400, "choose a " + " or ".join(exts) + " file")
    fd = safepath.open_file(os.path.realpath(share["path"]), full)
    import stat as st_
    if not st_.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        raise HTTPException(400, "not a file")
    return fd


def _iso_for(ref: str, user: dict, folder: str) -> str:
    """What goes in the VM's drive: a library image as it is ('lib:...'), a shared-folder file copied in."""
    if not ref:
        return ""
    return image_path(ref) if ref.startswith("lib:") else _copy_iso(ref, user, folder)


def _copy_iso(path: str, user: dict, folder: str) -> str:
    """The installer image is copied into the VM's own folder (instant on Btrfs): libvirt never gets a path
    in a shared folder, where a user could swap the file for a link."""
    if not path:
        return ""
    src = _open_share_file(path, user, (".iso", ".img"))
    dst = os.path.join(folder, "installer.iso")
    tmp = dst + ".new"
    try:
        out = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
        try:
            left = os.fstat(src).st_size
            while left > 0:
                try:     # (instant on Btrfs within one pool; another pool -> a plain copy)
                    n = os.copy_file_range(src, out, min(left, 1 << 30))
                except OSError as e:
                    if e.errno not in (errno.EXDEV, errno.EINVAL, errno.ENOSYS, errno.EOPNOTSUPP):
                        raise
                    n = os.sendfile(out, src, None, min(left, 1 << 30))
                if n == 0:
                    break
                left -= n
        finally:
            os.close(out)
        os.replace(tmp, dst)
    finally:
        os.close(src)
    return dst


IMPORT_FORMATS = {"qcow2", "vmdk", "vdi", "vhdx", "vpc", "raw"}


def _import_image(path: str, user: dict, disk: str) -> None:
    """Convert a disk image from a shared folder into the VM's disk. The image is untrusted: opened without
    following links, copied into a private folder next to the disk (on Btrfs this shares the blocks: instant),
    and qemu-img - a large parser - only ever runs as an unprivileged account with memory/CPU limits on that
    copy. Its format is identified first and the image refused if it refers to other files (backing files,
    data files, multi-file VMDKs), then converted with exactly that format."""
    import pwd
    import shutil
    import stat as st_
    nobody = pwd.getpwnam("nobody")
    fd = _open_share_file(path, user)
    stage = os.path.join(os.path.dirname(disk), ".import-" + os.urandom(6).hex())
    os.mkdir(stage, 0o700)
    try:
        os.chown(stage, nobody.pw_uid, nobody.pw_gid)
        dst = os.open(os.path.join(stage, "in"), os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        try:
            left = os.fstat(fd).st_size
            while left > 0:
                try:
                    n = os.copy_file_range(fd, dst, min(left, 1 << 30))
                except OSError:
                    n = os.sendfile(dst, fd, None, min(left, 1 << 30))
                if n == 0:
                    break
                left -= n
            os.fchown(dst, nobody.pw_uid, nobody.pw_gid)
        finally:
            os.close(dst)
        jail = ["setpriv", f"--reuid={nobody.pw_uid}", f"--regid={nobody.pw_gid}", "--clear-groups", "--no-new-privs",
                "--", "prlimit", "--as=4294967296", "--cpu=7200", "--"]          # (runs in the private folder: cwd)
        r = subprocess.run(jail + ["qemu-img", "info", "--output=json", "in"], cwd=stage, capture_output=True, text=True, timeout=120)
        try:
            info = json.loads(r.stdout)
        except ValueError:
            raise HTTPException(400, "not a disk image qemu-img knows")
        fmt = info.get("format")
        data = (info.get("format-specific") or {}).get("data") or {}
        if fmt not in IMPORT_FORMATS:
            raise HTTPException(400, f"disk images of type '{fmt}' can't be imported")
        if info.get("backing-filename") or info.get("full-backing-filename") or data.get("data-file"):
            raise HTTPException(400, "this image refers to another file (a backing or data file) - export it as one self-contained image")
        if fmt == "vmdk" and (data.get("create-type") not in ("monolithicSparse", "streamOptimized") or len(data.get("extents") or []) > 1):
            raise HTTPException(400, "this VMDK is split over several files - export it as a single-file (monolithic) VMDK or OVA disk")
        r = subprocess.run(jail + ["qemu-img", "convert", "-f", fmt, "-O", "qcow2", "in", "out.qcow2"], cwd=stage,
                           capture_output=True, text=True, timeout=7200)
        if r.returncode != 0:
            raise HTTPException(400, "couldn't convert the image: " + (r.stderr.strip()[-300:] or "qemu-img failed"))
        sfd = os.open(stage, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            ofd = os.open("out.qcow2", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=sfd)
            try:
                if not st_.S_ISREG(os.fstat(ofd).st_mode):
                    raise HTTPException(400, "couldn't convert the image")
                os.fchown(ofd, 0, 0)
                os.fchmod(ofd, 0o600)
            finally:
                os.close(ofd)
            os.rename("out.qcow2", disk, src_dir_fd=sfd)
        finally:
            os.close(sfd)
    finally:
        os.close(fd)
        shutil.rmtree(stage, ignore_errors=True)


# ---------- reading VMs ----------

def _state(name: str) -> str:
    if DEV:
        return DEV_VMS.get(name, {}).get("state", "shut off")
    return virsh("domstate", name, check=False).strip() or "unknown"


def _meta(root: ET.Element) -> dict:
    m = root.find(f"metadata/{{{NS}}}vm")
    get = (lambda k: (m.findtext(f"{{{NS}}}{k}") or "") if m is not None else "")
    return {"os": get("os") or "other", "network": get("network") or "nat", "iso": get("iso"), "port": get("port"),
            "desc": get("desc")}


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
    src = root.find("devices/interface[@type='direct']/source")
    out["port_now"] = src.get("dev") if src is not None else None
    boots = [b.get("dev") for b in root.findall("os/boot")]
    out["boot_from"] = "cdrom" if boots[:1] == ["cdrom"] else "disk"
    out["nic_model"] = (root.find("devices/interface/model").get("type") if root.find("devices/interface/model") is not None else None)
    return out


def _disk_size(path: str) -> int:
    try:
        return json.loads(subprocess.run(["qemu-img", "info", "-U", "--output=json", path], capture_output=True, text=True).stdout)["virtual-size"]
    except (ValueError, KeyError):
        return 0


def _ips(name: str) -> list[str]:
    for src in ("agent", "lease", "arp"):
        out = virsh("domifaddr", name, "--source", src, check=False)
        # (the guest agent also reports loopback and link-local addresses: nobody can reach the VM on those)
        ips = [ip for ip in re.findall(r"ipv4\s+(\d+\.\d+\.\d+\.\d+)", out) if not ip.startswith(("127.", "169.254."))]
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
            "cpus": os.cpu_count(), "ports": ports(), "nas_port": _nic(), "locations": [{"mount": p["mount"], "label": p.get("label", "")} for p in _pools()]}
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
        except Exception as e:                 # (a VM made outside Cairnstone must not break the list)
            vms.append({"name": n, "state": _state(n), "error": str(e)[:200]})
    return {**base, "vms": vms}


# ---------- image library: installer images kept for VMs (in @vms/@images on a pool) ----------
# Not a shared folder: nobody can swap a file there for a link, so VMs use these directly (no copy),
# and the library knows which VMs use which image.

IMAGE_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._ ()+-]{0,120}\.(iso|img)", re.I)


def _image_dir(mount: str) -> str:
    return _root_dir(os.path.join(_root_dir(os.path.join(mount, "@vms")), "@images"))


def _pool_by_mount(mount: str) -> dict:
    pool = next((p for p in _pools() if p["mount"] == mount), None)
    if not pool:
        raise HTTPException(400, "choose a storage pool")
    return pool


def image_path(ref: str) -> str:
    """'lib:<pool mount>/<name>' -> the file (checked: a library image on one of the pools)."""
    mount, _, name = ref[4:].rpartition("/")
    if not IMAGE_RE.fullmatch(name):
        raise HTTPException(400, "not a library image")
    path = os.path.join(_image_dir(_pool_by_mount(mount)["mount"]), name)
    if not os.path.isfile(path) or os.path.islink(path):
        raise HTTPException(404, f"the image {name} isn't in the library any more")
    return path


def _iso_users() -> dict[str, list[str]]:
    """image file -> VMs that have it in their drive."""
    users: dict[str, list[str]] = {}
    if DEV:
        return {}
    for n in list_vms():
        x = virsh("dumpxml", "--inactive", n, check=False)
        for m in re.finditer(r"<disk[^>]*device=['\"]cdrom['\"].*?<source file=['\"]([^'\"]+)['\"]", x, re.S):
            users.setdefault(m.group(1), []).append(n)
    return users


@router.get("/images")
def images(_=Depends(require_admin)):
    out = []
    users = _iso_users()
    for p in _pools():
        d = os.path.join(p["mount"], "@vms", "@images")
        for f in sorted(os.listdir(d)) if os.path.isdir(d) else []:
            path = os.path.join(d, f)
            if IMAGE_RE.fullmatch(f) and os.path.isfile(path) and not os.path.islink(path):
                out.append({"name": f, "ref": f"lib:{p['mount']}/{f}", "pool": p.get("label") or p["mount"], "mount": p["mount"],
                            "size": os.path.getsize(path), "used_by": users.get(path, [])})
    if DEV and not out:
        out = [{"name": "debian-13.2.0-amd64-netinst.iso", "ref": "lib:/volume1/debian-13.2.0-amd64-netinst.iso",
                "pool": "VOLUME1", "mount": "/volume1", "size": 794820608, "used_by": ["Sentora-Fagin"]}]
    return {"images": out}


@router.post("/images/upload")
async def upload_image(request: Request, pool: str, name: str, _=Depends(require_admin)):
    """An image straight from the browser (streamed to the pool, never held in memory)."""
    if not IMAGE_RE.fullmatch(name):
        raise HTTPException(400, "the file must be a .iso or .img with a plain name")
    from starlette.concurrency import run_in_threadpool
    d = await run_in_threadpool(lambda: _image_dir(_pool_by_mount(pool)["mount"]))
    dst = os.path.join(d, name)
    if os.path.lexists(dst):
        raise HTTPException(409, f"{name} is already in the library")
    tmp = os.path.join(d, f".upload-{secrets.token_hex(6)}")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644)
    try:
        async for chunk in request.stream():
            await run_in_threadpool(os.write, fd, chunk)
        os.close(fd)
        fd = -1
        os.rename(tmp, dst)
    except BaseException:
        if fd >= 0:
            os.close(fd)
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return {"ok": True, "ref": f"lib:{pool}/{name}"}


class ImageImport(BaseModel):
    path: str                   # File Station path
    pool: str                   # mount point


@router.post("/images/import")
def import_image_file(body: ImageImport, user=Depends(require_admin)):
    """Copy an image from a shared folder into the library (instant on Btrfs within one pool)."""
    name = os.path.basename(body.path)
    if not IMAGE_RE.fullmatch(name):
        raise HTTPException(400, "choose a .iso or .img file with a plain name")
    d = _image_dir(_pool_by_mount(body.pool)["mount"])
    if os.path.lexists(os.path.join(d, name)):
        raise HTTPException(409, f"{name} is already in the library")
    tmpdir = os.path.join(d, f".import-{secrets.token_hex(6)}")
    os.mkdir(tmpdir, 0o700)
    try:
        got = _copy_iso(body.path, user, tmpdir)
        os.chmod(got, 0o644)
        os.rename(got, os.path.join(d, name))
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
    return {"ok": True, "ref": f"lib:{body.pool}/{name}"}


@router.delete("/images")
def delete_image(ref: str, _=Depends(require_admin)):
    path = image_path(ref)
    users = _iso_users().get(path)
    if users:
        raise HTTPException(409, f"in the drive of {', '.join(users)} - eject it there first")
    os.unlink(path)
    return {"ok": True}


# ---------- what the sections show: networks, storage, a VM's live numbers ----------

def _read(path: str) -> str:
    try:
        return open(path).read().strip()
    except OSError:
        return ""


@router.get("/networks")
def networks(_=Depends(require_admin)):
    vms = [] if DEV else [info(n) for n in list_vms()]
    if DEV:
        vms = [{"name": n, **v} for n, v in DEV_VMS.items()]
    nas = _nic()
    out = []
    for p in ports():
        base = f"/sys/class/net/{p}"
        kind = "vlan" if os.path.exists(f"/proc/net/vlan/{p}") or "." in p else "bond" if os.path.isdir(f"{base}/bonding") or p.startswith("bond") else "port"
        speed = _read(f"{base}/speed")
        out.append({"name": p, "kind": kind, "nas": p == nas, "up": _read(f"{base}/carrier") == "1" or DEV,
                    "speed_mbps": int(speed) if speed.lstrip("-").isdigit() and int(speed) > 0 else None,
                    "rx": int(_read(f"{base}/statistics/rx_bytes") or 0), "tx": int(_read(f"{base}/statistics/tx_bytes") or 0),
                    "vms": [v["name"] for v in vms if v.get("network") == "lan" and (v.get("port_now") or nas) == p]})
    out.append({"name": "NAT", "kind": "nat", "nas": False, "up": True, "speed_mbps": None, "rx": 0, "tx": 0,
                "vms": [v["name"] for v in vms if v.get("network") == "nat"]})
    return {"networks": out}


@router.get("/storage")
def vm_storage(_=Depends(require_admin)):
    from .storage import load_pools
    out = []
    names = [] if DEV else list_vms()
    for p in load_pools():
        if not (DEV or os.path.ismount(p["mount"])):
            continue
        st = os.statvfs(p["mount"]) if not DEV else None
        vms = []
        for n in names:
            f = folder_of(n)
            if f and f.startswith(p["mount"] + "/"):
                disks = [os.path.join(f, x) for x in os.listdir(f) if x.endswith(".qcow2")]
                vms.append({"name": n, "allocated": sum(_disk_size(x) for x in disks),
                            "used": sum(os.stat(x).st_blocks * 512 for x in disks)})
        out.append({"label": p.get("label") or p["mount"], "mount": p["mount"],
                    "total": st.f_blocks * st.f_frsize if st else 4 << 40, "free": st.f_bavail * st.f_frsize if st else 3 << 40,
                    "vms": vms})
    return {"pools": out}


def parse_domstats(text: str) -> dict:
    """`virsh domstats --cpu-total --balloon` -> numbers (pure; unit tested)."""
    v = dict(re.findall(r"^\s*([\w.]+)=(\S+)$", text, re.M))
    num = (lambda k: int(v[k]) if k in v and v[k].isdigit() else None)
    return {"cpu_time": num("cpu.time"), "mem_rss_kb": num("balloon.rss"), "mem_kb": num("balloon.current"),
            "mem_unused_kb": num("balloon.unused"), "mem_available_kb": num("balloon.available")}


@router.get("/{name}/stats")
def vm_stats(name: str, _=Depends(require_admin)):
    _name(name)
    if DEV:
        import random
        return {"t": time.time(), "cpu_time": int(time.time() * 1e8 + random.random() * 1e7), "vcpus": 2,
                "mem_rss_kb": 3 << 20, "mem_kb": 4 << 20, "mem_unused_kb": 1 << 20, "mem_available_kb": 4 << 20}
    out = parse_domstats(virsh("domstats", name, "--cpu-total", "--balloon", "--vcpu", check=False))
    out["t"] = time.time()
    out["vcpus"] = len(re.findall(r"vcpu\.\d+\.state", virsh("domstats", name, "--vcpu", check=False)))
    return out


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
    port: str = ""                    # "on your network": a port / bond / VLAN, "" = automatic
    disk_gb: int = Field(32, ge=1, le=64 * 1024)
    import_image: str = ""            # File Station path of a disk image (qcow2, vmdk, vdi, vhd(x), raw) instead of a new disk
    start: bool = True


@router.post("")
def create(body: Create, user=Depends(require_admin)):
    return create_vm(body, user)


def create_vm(body: Create, user: dict, from_raw: str | None = None) -> dict:
    """from_raw: (internal) a raw disk image the NAS made itself (e.g. rebuilt from a Clonezilla image) -
    converted straight into the VM's disk."""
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
    if body.port and body.port not in ports():
        raise HTTPException(400, "no such network port")
    iso = body.iso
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
        iso = _iso_for(body.iso, user, folder)
        if from_raw:
            run(["qemu-img", "convert", "-p", "-f", "raw", "-O", "qcow2", from_raw, disk])
        elif body.import_image:
            _import_image(body.import_image, user, disk)
            if body.disk_gb << 30 > _disk_size(disk):
                run(["qemu-img", "resize", disk, f"{body.disk_gb}G"])
        else:
            run(["qemu-img", "create", "-f", "qcow2", disk, f"{body.disk_gb}G"])
        os.chmod(folder, 0o711)                             # (the VM process may pass; nobody may look)
        os.chmod(disk, 0o600)
        tpm = body.os == "windows" and shutil.which("swtpm") is not None
        xml = render_xml(body, folder, ["disk0.qcow2"], iso, body.port or _nic(), kvm(), tpm=tpm)
        path = os.path.join(folder, "domain.xml")
        write_atomic(path, xml)
        virsh("define", path)
        if body.autostart:
            virsh("autostart", name)
        if body.start:
            virsh("start", name)
        vm_log(name, "created", user)
    except Exception:
        virsh("undefine", name, "--nvram", check=False)
        _remove_folder(folder)
        raise
    return {"ok": True}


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
    port: str | None = None           # "" = automatic (the port the NAS uses)
    description: str | None = Field(None, max_length=500)
    add_disk_gb: int | None = Field(None, ge=1, le=64 * 1024)
    boot_from: str | None = None      # disk | cdrom


def set_boot_order(xml: str, first: str) -> str:
    """The <os> boot order: 'cdrom' first (install / rescue) or the disk first (pure; unit tested)."""
    order = ["cdrom", "hd"] if first == "cdrom" else ["hd", "cdrom"]
    x = re.sub(r"\s*<boot dev=['\"](?:hd|cdrom)['\"]/>", "", xml)
    return re.sub(r"(<os[^>]*>.*?</type>)", lambda m: m.group(1) + "".join(f"\n    <boot dev='{d}'/>" for d in order), x, count=1, flags=re.S)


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
        folder = folder_of(name)
        if not folder:
            raise HTTPException(404, "the VM's folder is missing")
        root = ET.fromstring(virsh("dumpxml", "--inactive", name))
        target = root.find("devices/disk[@device='cdrom']/target").get("dev")
        flags = ["--config"] + (["--live"] if running else [])
        virsh("change-media", name, target, "--eject", "--force", *flags, check=False)
        try:
            os.remove(os.path.join(folder, "installer.iso"))
        except OSError:
            pass
        if body.iso:
            path = _iso_for(body.iso, user, folder)
            virsh("change-media", name, target, path, "--insert", "--force", *flags)
        _set_meta(name, "iso", body.iso)
    if body.autostart is not None:
        virsh("autostart", name, *([] if body.autostart else ["--disable"]))
    if body.port is not None:
        if body.port and body.port not in ports():
            raise HTTPException(400, "no such network port")
        _set_meta(name, "port", body.port)
        follow_port(name)                     # (a running VM moves at its next start)
    if body.description is not None:
        _set_meta(name, "desc", body.description.strip())
    if body.boot_from is not None:
        if body.boot_from not in ("disk", "cdrom"):
            raise HTTPException(400, "boot from: disk or cdrom")
        xml = set_boot_order(virsh("dumpxml", "--inactive", name), body.boot_from)
        tmp = f"/run/cairnstone/vm-{name}.xml"
        os.makedirs(os.path.dirname(tmp), exist_ok=True)
        write_atomic(tmp, xml)
        try:
            virsh("define", tmp)
        finally:
            os.unlink(tmp)
    if body.add_disk_gb:
        if running:
            raise HTTPException(409, "shut the VM down first to add a disk")
        folder = folder_of(name)
        if not folder:
            raise HTTPException(404, "the VM's folder is missing")
        root = ET.fromstring(virsh("dumpxml", "--inactive", name))
        targets = [t.get("dev") for t in root.findall("devices/disk/target")]
        bus = (root.find("devices/disk[@device='disk']/target").get("bus") if root.find("devices/disk[@device='disk']/target") is not None else "virtio")
        prefix = "vd" if bus == "virtio" else "sd"
        dev = next(f"{prefix}{c}" for c in "abcdefghijklmnop" if f"{prefix}{c}" not in targets)
        n = next(i for i in range(1, 64) if not os.path.exists(os.path.join(folder, f"disk{i}.qcow2")))
        disk = os.path.join(folder, f"disk{n}.qcow2")
        run(["qemu-img", "create", "-f", "qcow2", disk, f"{body.add_disk_gb}G"])
        os.chmod(disk, 0o600)
        virsh("attach-disk", name, disk, dev, "--subdriver", "qcow2", "--targetbus", bus, "--config")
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
    # (plain elements: libvirt puts them in the namespace itself - a prefixed one is refused,
    #  "failed to create a new XML namespace")
    xml = "<vm>" + "".join(f"<{k}>{escape(v or '')}</{k}>" for k, v in meta.items()) + "</vm>"
    virsh("metadata", name, NS, "--key", "cyn", "--set", xml, "--config")


@router.delete("/{name}")
def delete(name: str, user=Depends(require_admin)):
    _name(name)
    vm_log(name, "deleted", user)
    plans = _prot()
    if plans.pop(name, None):
        write_atomic(PROT_FILE, json.dumps(plans))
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
def take_snapshot(name: str, body: SnapNote, user=Depends(require_admin)):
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
            write_atomic(os.path.join(folder, ".note"), body.note)
        run(["btrfs", "subvolume", "snapshot", "-r", folder, os.path.join(d, sid)])
    finally:
        if running:
            virsh("domfsthaw", name, check=False)
        try:
            os.remove(os.path.join(folder, ".note"))
        except OSError:
            pass
    if isinstance(user, dict):
        vm_log(name, f"snapshot {sid}" + (f" ({body.note})" if body.note else ""), user)
    return {"ok": True, "id": sid}


@router.post("/{name}/snapshots/{sid}/revert")
def revert(name: str, sid: str, user=Depends(require_admin)):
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
    vm_log(name, f"went back to snapshot {sid}", user)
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


def _vnc_socket(name: str) -> str:
    """The running VM's VNC socket (libvirt's private folder; only root and the VM process can open it)."""
    root = ET.fromstring(virsh("dumpxml", name))
    for g in root.findall("devices/graphics[@type='vnc']"):
        lst = g.find("listen[@type='socket']")
        sock = (lst.get("socket") if lst is not None else None) or g.get("socket")
        if sock:
            return sock
    raise HTTPException(409, "the VM has no screen")


def _vnc_tcp(name: str) -> int | None:
    """VMs made before 1.0.0-beta.11 (until their next start): VNC on 127.0.0.1."""
    m = re.search(r"^vnc://127\.0\.0\.1:(\d+)$", virsh("domdisplay", "--type", "vnc", name, check=False).strip())
    return 5900 + int(m.group(1)) if m else None


def migrate_graphics() -> None:
    """At startup: VMs made before 1.0.0-beta.11 get their screen on a private socket (from their next start)."""
    if DEV or not installed():
        return
    try:
        names = list_vms()
    except HTTPException:
        return
    for n in names:
        x = virsh("dumpxml", "--inactive", n, check=False)
        if "<graphics type='vnc'" in x and "listen='127.0.0.1'" in x and "type='socket'" not in x:
            new = re.sub(r"<graphics type='vnc'[^>]*?(/>|>.*?</graphics>)", "<graphics type='vnc'><listen type='socket'/></graphics>", x, flags=re.S)
            path = f"/run/cyn-vm-{n}.xml"
            write_atomic(path, new)
            virsh("define", path, check=False)
            os.remove(path)


@public.websocket("/api/vms/console")
async def console(ws: WebSocket, ticket: str = ""):
    exp, name = _TICKETS.pop(ticket, (0, ""))
    if exp < time.time():
        await ws.close(code=4403)
        return
    await ws.accept(subprotocol="binary" if "binary" in ws.scope.get("subprotocols", []) else None)
    from starlette.concurrency import run_in_threadpool
    try:
        try:
            reader, writer = await asyncio.open_unix_connection(await run_in_threadpool(_vnc_socket, name))
        except HTTPException:
            port = await run_in_threadpool(_vnc_tcp, name)
            if not port:
                raise
            reader, writer = await asyncio.open_connection("127.0.0.1", port)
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


# ---------- activity log (Virtual Machine Manager > Log) ----------

LOG_FILE = os.path.join(STATE_DIR, "vm-log.json")
LOG_MAX = 500


def vm_log(vm: str, event: str, user: dict | str | None = None, level: str = "info") -> None:
    who = user.get("user", "") if isinstance(user, dict) else (user or "system")
    try:
        with open(LOG_FILE) as f:
            entries = json.load(f)
    except (OSError, ValueError):
        entries = []
    entries.append({"t": int(time.time()), "vm": vm, "event": event[:300], "user": who, "level": level})
    try:
        write_atomic(LOG_FILE, json.dumps(entries[-LOG_MAX:]))
    except OSError:
        pass


@router.get("/log")
def get_log(_=Depends(require_admin)):
    try:
        with open(LOG_FILE) as f:
            return list(reversed(json.load(f)))
    except (OSError, ValueError):
        return []


# ---------- protection: scheduled snapshots with retention ----------

PROT_FILE = os.path.join(STATE_DIR, "vm-protection.json")
PROT_HOURS = {"hourly": 1, "6h": 6, "daily": 24, "weekly": 168}
SCHEDULED = "scheduled"


def _prot() -> dict:
    try:
        with open(PROT_FILE) as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


class Protection(BaseModel):
    schedule: str = "off"              # off | hourly | 6h | daily | weekly
    keep: int = Field(24, ge=1, le=500)


def plan_due(schedule: str, last: int | None, now: float) -> bool:
    """A scheduled snapshot is due (pure; unit tested). 5 minutes of slack: the hourly timer may run a little early."""
    hours = PROT_HOURS.get(schedule)
    if not hours:
        return False
    return last is None or now - last >= hours * 3600 - 300


def to_prune(snaps: list[dict], keep: int) -> list[str]:
    """The scheduled snapshots beyond the newest `keep` (manual ones are never removed) (pure; unit tested)."""
    sched = sorted((s for s in snaps if s.get("note") == SCHEDULED), key=lambda s: s["time"], reverse=True)
    return [s["id"] for s in sched[keep:]]


@router.get("/protection")
def get_protection(_=Depends(require_admin)):
    plans = _prot()
    out = []
    for n in list_vms():
        folder = folder_of(n)
        snaps = snapshots(n, None) if folder else []
        sched = [x for x in snaps if x.get("note") == SCHEDULED]
        plan = plans.get(n, {})
        out.append({"name": n, "supported": DEV or (bool(folder) and _btrfs(folder)), "schedule": plan.get("schedule", "off"),
                    "keep": plan.get("keep", 24), "snapshots": len(snaps), "scheduled": len(sched),
                    "last": max((x["time"] for x in snaps), default=None)})
    return out


@router.put("/{name}/protection")
def set_protection(name: str, body: Protection, user=Depends(require_admin)):
    _name(name)
    if body.schedule not in ("off", *PROT_HOURS):
        raise HTTPException(400, "schedule: off, hourly, 6h, daily or weekly")
    if name not in list_vms():
        raise HTTPException(404, "no such VM")
    folder = folder_of(name)
    if body.schedule != "off" and not DEV and not (folder and _btrfs(folder)):
        raise HTTPException(400, "scheduled snapshots need the VM on a Btrfs volume")
    plans = _prot()
    if body.schedule == "off":
        plans.pop(name, None)
    else:
        plans[name] = {"schedule": body.schedule, "keep": body.keep}
    write_atomic(PROT_FILE, json.dumps(plans))
    vm_log(name, f"protection: {body.schedule}" + (f", keep {body.keep}" if body.schedule != "off" else ""), user)
    return {"ok": True}


def protection_due(now: float | None = None) -> list[str]:
    """Take due scheduled snapshots and prune old ones (hourly, from cairnstone-snapshots.timer)."""
    now = now or time.time()
    done = []
    vms = set(list_vms()) if installed() else set()
    for name, plan in _prot().items():
        if name not in vms:
            continue
        try:
            snaps = snapshots(name, None)
            last = max((x["time"] for x in snaps if x.get("note") == SCHEDULED), default=None)
            if plan_due(plan.get("schedule", "off"), last, now):
                take_snapshot(name, SnapNote(note=SCHEDULED), None)
                done.append(name)
                snaps = snapshots(name, None)
            for sid in to_prune(snaps, int(plan.get("keep", 24))):
                delete_snapshot(name, sid, None)
        except Exception as e:  # noqa: BLE001 - one VM's problem doesn't stop the others
            vm_log(name, f"scheduled snapshot failed: {getattr(e, 'detail', e)}", None, "error")
    for n in done:
        vm_log(n, "scheduled snapshot taken")
    return done


# ---------- clone, export, import ----------

JOBS: dict[str, dict] = {}


def clone_xml(xml: str, old_folder: str, new_folder: str, new_name: str) -> str:
    """The definition for a copy of a VM: new name, no UUID and MAC addresses (libvirt makes new ones, so the
    copy can run next to the original), its files in the new folder (pure; unit tested)."""
    x = re.sub(r"<name>[^<]*</name>", f"<name>{escape(new_name)}</name>", xml, count=1)
    x = re.sub(r"\s*<uuid>[^<]*</uuid>", "", x, count=1)
    x = re.sub(r"\s*<mac address=['\"][^'\"]*['\"]\s*/>", "", x)
    old = old_folder.rstrip("/") + "/"
    return x.replace(old, new_folder.rstrip("/") + "/")


def _copy_folder(src: str, dst: str) -> None:
    """A VM's files into a new folder: a Btrfs snapshot (instant, shares the blocks) when both are on the same
    Btrfs volume, otherwise a copy (reflinks where the filesystem can)."""
    same_fs = os.stat(src).st_dev == os.stat(os.path.dirname(dst)).st_dev
    if _btrfs(src) and same_fs:
        run(["btrfs", "subvolume", "snapshot", src, dst])
        snaps = os.path.join(dst, ".snapshots")
        if os.path.isdir(snaps):               # (nested snapshots aren't copied: empty folders remain)
            for s in os.listdir(snaps):
                try:
                    os.rmdir(os.path.join(snaps, s))
                except OSError:
                    subprocess.run(["btrfs", "subvolume", "delete", os.path.join(snaps, s)], capture_output=True)
            shutil.rmtree(snaps, ignore_errors=True)
        return
    if _btrfs(os.path.dirname(dst)):
        run(["btrfs", "subvolume", "create", dst])
    else:
        os.mkdir(dst, 0o711)
    run(["chattr", "+C", dst], check=False)
    for f in os.listdir(src):
        if f in (".snapshots", ".note"):
            continue
        r = subprocess.run(["cp", "-a", "--reflink=auto", os.path.join(src, f), os.path.join(dst, f)], capture_output=True, text=True)
        if r.returncode != 0:
            raise HTTPException(500, "copying failed: " + r.stderr.strip()[-200:])


class _Source:
    """What to copy a VM from: its folder when it is off; a temporary read-only snapshot while it runs (Btrfs)."""
    def __init__(self, name: str):
        self.name, self.folder, self.sid = name, folder_of(name), None
        if not self.folder:
            raise HTTPException(404, "the VM's folder wasn't found")
        if _state(name) == "running":
            if not _btrfs(self.folder):
                raise HTTPException(409, "shut the VM down first (copying a running VM needs a Btrfs volume)")
            self.sid = take_snapshot(name, SnapNote(note="for a copy"), None)["id"]

    @property
    def path(self) -> str:
        return os.path.join(self.folder, ".snapshots", self.sid) if self.sid else self.folder

    def done(self) -> None:
        if self.sid:
            subprocess.run(["btrfs", "subvolume", "delete", self.path], capture_output=True)


def _job(key: str, kind: str, fn) -> None:
    import threading
    JOBS[key] = {"kind": kind, "state": "running", "started": int(time.time()), "detail": ""}

    def go():
        try:
            JOBS[key]["detail"] = fn() or ""
            JOBS[key]["state"] = "done"
        except Exception as e:  # noqa: BLE001
            JOBS[key].update(state="failed", detail=str(getattr(e, "detail", e))[:300])
        JOBS[key]["finished"] = int(time.time())
    threading.Thread(target=go, daemon=True).start()


@router.get("/jobs")
def jobs(_=Depends(require_admin)):
    return JOBS


class CloneBody(BaseModel):
    new_name: str
    location: str = ""            # volume mount; "" = the same as the original


@router.post("/{name}/clone")
def clone(name: str, body: CloneBody, user=Depends(require_admin)):
    _name(name)
    new = _name(body.new_name)
    vms = list_vms()
    if name not in vms:
        raise HTTPException(404, "no such VM")
    if new in vms:
        raise HTTPException(409, "a VM with this name exists")
    if DEV:
        DEV_VMS[new] = {**DEV_VMS[name], "state": "shut off", "running": False}
        vm_log(new, f"cloned from {name}", user)
        return {"ok": True, "job": f"clone:{new}"}
    src = _Source(name)
    pools = _pools()
    pool = next((p for p in pools if p["mount"] == body.location), None) if body.location else None
    base = _root_dir(os.path.join(pool["mount"], "@vms")) if pool else os.path.dirname(src.folder)
    dst = os.path.join(base, new)
    if os.path.lexists(dst):
        src.done()
        raise HTTPException(409, f"{dst} already exists")
    xml = virsh("dumpxml", "--inactive", name)

    def work():
        try:
            _copy_folder(src.path, dst)
            path = os.path.join(dst, "domain.xml")
            write_atomic(path, clone_xml(xml, src.folder, dst, new))
            virsh("define", path)
        except Exception:
            virsh("undefine", new, "--nvram", check=False)
            _remove_folder(dst)
            vm_log(new, f"cloning {name} failed", user, "error")
            raise
        finally:
            src.done()
        vm_log(new, f"cloned from {name}", user)
    _job(f"clone:{new}", "clone", work)
    return {"ok": True, "job": f"clone:{new}"}


class ExportBody(BaseModel):
    share: str


def _share_path(share: str) -> str:
    from . import shares
    s = next((x for x in shares.load() if x["name"] == share), None)
    if not s or s.get("usb"):
        raise HTTPException(400, "choose a shared folder")
    if not os.path.isdir(s["path"]):
        raise HTTPException(400, "that shared folder isn't available (locked or its volume is missing)")
    return s["path"]


@router.post("/{name}/export")
def export(name: str, body: ExportBody, user=Depends(require_admin)):
    """A copy of the VM - disks, UEFI settings and definition - in a shared folder, under 'VM exports'.
    Import it again here or on another Cairnstone NAS; the disks are ordinary qcow2 files (Proxmox, virt-manager...)."""
    _name(name)
    if name not in list_vms():
        raise HTTPException(404, "no such VM")
    root = _share_path(body.share)
    if DEV:
        vm_log(name, f"exported to {body.share}", user)
        return {"ok": True, "job": f"export:{name}"}
    src = _Source(name)
    xml = virsh("dumpxml", "--inactive", name)
    dest = os.path.join(root, "VM exports", f"{name}-{time.strftime('%Y%m%d-%H%M%S')}")

    def work():
        try:
            os.makedirs(dest, exist_ok=False)
            for f in os.listdir(src.path):
                if f in (".snapshots", ".note", "domain.xml"):
                    continue
                r = subprocess.run(["cp", "--reflink=auto", os.path.join(src.path, f), os.path.join(dest, f)], capture_output=True, text=True)
                if r.returncode != 0:
                    raise HTTPException(500, "copying failed: " + r.stderr.strip()[-200:])
            write_atomic(os.path.join(dest, "domain.xml"), xml.replace(src.folder.rstrip("/") + "/", "@VMDIR@/"))
            write_atomic(os.path.join(dest, "README.txt"),
                         f"Virtual machine '{name}' exported by Cairnstone on {time.strftime('%Y-%m-%d %H:%M')}.\n"
                         "Import it in Virtual Machine Manager > Virtual machines > Import, or use the .qcow2 disks elsewhere.\n")
            for f in os.listdir(dest):
                os.chmod(os.path.join(dest, f), 0o644)
        except Exception:
            shutil.rmtree(dest, ignore_errors=True)
            vm_log(name, f"export to {body.share} failed", user, "error")
            raise
        finally:
            src.done()
        vm_log(name, f"exported to {body.share}/VM exports/{os.path.basename(dest)}", user)
        return os.path.basename(dest)
    _job(f"export:{name}", "export", work)
    return {"ok": True, "job": f"export:{name}"}


@router.get("/exports")
def list_exports(_=Depends(require_admin)):
    """VM exports in any shared folder (for Import)."""
    from . import shares
    out = []
    for s in shares.load():
        d = os.path.join(s["path"], "VM exports")
        if s.get("usb") or not os.path.isdir(d):
            continue
        for e in sorted(os.listdir(d), reverse=True):
            if os.path.isfile(os.path.join(d, e, "domain.xml")):
                out.append({"share": s["name"], "folder": e})
    return out


class ImportBody(BaseModel):
    share: str
    folder: str
    name: str
    location: str = ""


@router.post("/import-vm")
def import_vm(body: ImportBody, user=Depends(require_admin)):
    name = _name(body.name)
    if not installed():
        raise HTTPException(400, "install Virtual Machine Manager first")
    if name in list_vms():
        raise HTTPException(409, "a VM with this name exists")
    if "/" in body.folder or body.folder.startswith(".") or not body.folder:
        raise HTTPException(400, "bad folder")
    src = os.path.join(_share_path(body.share), "VM exports", body.folder)
    if not os.path.isfile(os.path.join(src, "domain.xml")) or os.path.islink(src):
        raise HTTPException(404, "that isn't a VM export")
    pools = _pools()
    pool = next((p for p in pools if p["mount"] == body.location), pools[0] if pools else None)
    if not pool:
        raise HTTPException(400, "choose a volume")
    if DEV:
        DEV_VMS[name] = {"state": "shut off", "running": False, "cpus": 2, "memory_mb": 2048, "os": "linux", "network": "lan",
                         "uefi": True, "iso": "", "iso_loaded": False, "autostart": False, "disks": [], "location": pool["mount"]}
        vm_log(name, f"imported from {body.share}/VM exports/{body.folder}", user)
        return {"ok": True, "job": f"import:{name}"}
    xml = open(os.path.join(src, "domain.xml")).read()
    if "@VMDIR@/" not in xml:
        raise HTTPException(400, "this export wasn't made by Cairnstone")
    base = _root_dir(os.path.join(pool["mount"], "@vms"))
    dst = os.path.join(base, name)
    if os.path.lexists(dst):
        raise HTTPException(409, f"{dst} already exists")

    def work():
        try:
            if _btrfs(base):
                run(["btrfs", "subvolume", "create", dst])
            else:
                os.mkdir(dst, 0o711)
            run(["chattr", "+C", dst], check=False)
            for f in os.listdir(src):
                if f in ("domain.xml", "README.txt") or os.path.islink(os.path.join(src, f)) or not os.path.isfile(os.path.join(src, f)):
                    continue
                r = subprocess.run(["cp", "--reflink=auto", os.path.join(src, f), os.path.join(dst, f)], capture_output=True, text=True)
                if r.returncode != 0:
                    raise HTTPException(500, "copying failed: " + r.stderr.strip()[-200:])
                os.chmod(os.path.join(dst, f), 0o600)
            os.chmod(dst, 0o711)
            path = os.path.join(dst, "domain.xml")
            write_atomic(path, clone_xml(xml, "@VMDIR@", dst, name))
            virsh("define", path)
        except Exception:
            virsh("undefine", name, "--nvram", check=False)
            _remove_folder(dst)
            vm_log(name, "import failed", user, "error")
            raise
        vm_log(name, f"imported from {body.share}/VM exports/{body.folder}", user)
    _job(f"import:{name}", "import", work)
    return {"ok": True, "job": f"import:{name}"}


# ---------- settings: what VMs do when the NAS shuts down (libvirt-guests) ----------

GUESTS_CONF = os.path.join(STATE_DIR, "libvirt-guests") if DEV else "/etc/default/libvirt-guests"


def guests_conf(on_shutdown: str, timeout: int) -> str:
    """/etc/default/libvirt-guests (pure; unit tested). VMs set to start with the NAS start through libvirt's
    autostart, so ON_BOOT stays 'ignore' (no double start)."""
    lines = ["# Managed by Cairnstone (Virtual Machine Manager > Settings)", "ON_BOOT=ignore",
             f"ON_SHUTDOWN={on_shutdown}", f"SHUTDOWN_TIMEOUT={timeout}"]
    if on_shutdown == "shutdown":
        lines.append("PARALLEL_SHUTDOWN=4")
    return "\n".join(lines) + "\n"


def get_guest_settings() -> dict:
    try:
        text = open(GUESTS_CONF).read()
    except OSError:
        text = ""
    val = lambda k, d: (re.search(rf"^{k}=(\S+)", text, re.M) or [None, d])[1]
    on = val("ON_SHUTDOWN", "shutdown")
    try:
        tmo = int(val("SHUTDOWN_TIMEOUT", "300"))
    except ValueError:
        tmo = 300
    return {"on_shutdown": on if on in ("shutdown", "suspend") else "shutdown", "timeout": tmo,
            "managed": "Managed by Cairnstone" in text or "Managed by Cynthology" in text}


class GuestSettings(BaseModel):
    on_shutdown: str = "shutdown"       # shutdown | suspend
    timeout: int = Field(300, ge=30, le=3600)


@router.get("/settings")
def settings_get(_=Depends(require_admin)):
    out = get_guest_settings()
    try:
        import psutil
        out["system_free"] = psutil.disk_usage("/var/lib/libvirt" if os.path.isdir("/var/lib/libvirt") else "/").free
    except OSError:
        out["system_free"] = None
    return out


@router.post("/settings")
def settings_put(body: GuestSettings, user=Depends(require_admin)):
    if body.on_shutdown not in ("shutdown", "suspend"):
        raise HTTPException(400, "on_shutdown: shutdown or suspend")
    write_atomic(GUESTS_CONF, guests_conf(body.on_shutdown, body.timeout))
    if not DEV:
        run(["systemctl", "enable", "--now", "libvirt-guests.service"], check=False)
    vm_log("-", f"when the NAS shuts down: {body.on_shutdown} the VMs (wait up to {body.timeout} s)", user)
    return get_guest_settings()


# (last: the generic /{name}/{action} must not catch /snapshots or /console)
ACTIONS = {"start": ["start"], "shutdown": ["shutdown"], "stop": ["destroy"], "reboot": ["reboot"],
           "reset": ["reset"], "suspend": ["suspend"], "resume": ["resume"]}


@router.post("/{name}/{action}")
def action(name: str, action: str, user=Depends(require_admin)):
    _name(name)
    if action not in ACTIONS:
        raise HTTPException(404, "unknown action")
    vm_log(name, action, user)
    if DEV:
        DEV_VMS[name]["state"] = "running" if action in ("start", "reboot", "reset", "resume") else "shut off"
        DEV_VMS[name]["running"] = DEV_VMS[name]["state"] == "running"
        return {"ok": True}
    if action == "start":
        follow_port(name)                     # (the NAS's port may have changed since the last start)
    virsh(ACTIONS[action][0], name)
    return {"ok": True}


if __name__ == "__main__":
    import sys
    if sys.argv[1:] == ["follow-ports"]:
        follow_ports_at_boot()
