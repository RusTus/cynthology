"""Memory by app: what is using the NAS's memory, grouped the way people think about it -
each virtual machine, each Docker app, each service - for the desktop widget."""
import re
import time

import psutil
from fastapi import APIRouter, Depends

from .auth import require_admin
from .util import DEV

router = APIRouter(prefix="/api/system", tags=["system"])

# friendly names for common services (anything else shows its unit name)
SERVICES = {
    "cairnstone": "Cairnstone", "cairnstone-ui": "Cairnstone", "smbd": "File sharing (SMB)", "nmbd": "File sharing (SMB)",
    "winbind": "File sharing (SMB)", "nfs-server": "File sharing (NFS)", "jellyfin": "Jellyfin",
    "docker": "Docker engine", "containerd": "Docker engine", "libvirtd": "Virtual machines (manager)",
    "virtqemud": "Virtual machines (manager)", "clamav-daemon": "Antivirus", "clamav-freshclam": "Antivirus",
    "postfix": "Mail server", "dovecot": "Mail server", "rspamd": "Mail server", "sogo": "Mail server",
    "mariadb": "Database (MariaDB)", "nginx": "Web server", "apache2": "Web server",
    "proxmox-backup-proxy": "Proxmox Backup Server", "proxmox-backup": "Proxmox Backup Server",
    "tailscaled": "Remote access (Tailscale)", "ollama": "Local AI (Ollama)",
}
_DOCKER = re.compile(r"docker-([0-9a-f]{64})\.scope|/docker/([0-9a-f]{64})")
_VM = re.compile(r"machine-qemu\\x2d\d+\\x2d(.+?)\.scope|machine-qemu-\d+-(.+?)\.scope")
_UNIT = re.compile(r"/([^/]+)\.service(?:/|$)")


def classify(cgroup: str, cmdline: list[str]) -> tuple[str, str]:
    """(kind, key) for one process from its cgroup path and command line (pure).
    kind: vm | app | service | users | system."""
    m = _DOCKER.search(cgroup)
    if m:
        return "app", m.group(1) or m.group(2)
    if "machine.slice" in cgroup or (cmdline and "qemu-system" in cmdline[0]):
        for i, a in enumerate(cmdline):                   # (-name guest=NAME,debug-threads=on)
            if a == "-name" and i + 1 < len(cmdline):
                v = cmdline[i + 1]
                v = v.split("guest=", 1)[1] if "guest=" in v else v
                return "vm", v.split(",", 1)[0]
        m = _VM.search(cgroup)
        if m:
            return "vm", (m.group(1) or m.group(2)).replace("\\x2d", "-")
    if "user.slice" in cgroup:
        return "users", "Signed-in users"
    m = _UNIT.search(cgroup)
    if m:
        unit = m.group(1).split("@", 1)[0]
        return "service", SERVICES.get(unit, unit)
    return "system", "System"


def group(procs: list[tuple[str, list[str], int]], names: dict[str, str],
          packages: dict[str, str] | None = None) -> dict[tuple[str, str], int]:
    """Add up resident memory per (kind, name) (pure). names: container id -> app name;
    packages: package -> its display name (their services run as cyn-pkg-<package>)."""
    out: dict[tuple[str, str], int] = {}
    for cg, cmd, rss in procs:
        kind, key = classify(cg, cmd)
        if kind == "app":
            key = names.get(key, key[:12])
        elif kind == "service" and key.startswith("cyn-pkg-"):
            pkg = key[len("cyn-pkg-"):]
            key = (packages or {}).get(pkg) or (packages or {}).get(pkg.lower()) or pkg.capitalize()
        out[(kind, key)] = out.get((kind, key), 0) + rss
    return out


_NAMES: dict = {"t": 0, "map": {}}
_CACHE: dict = {"t": 0, "data": None}


def _container_names() -> dict[str, str]:
    """Container id -> app name (the compose project, else the container's name). Cached a minute."""
    if time.time() - _NAMES["t"] < 60:
        return _NAMES["map"]
    names = {}
    try:
        from .containers import _labels, docker, jlines
        for c in jlines(docker("ps", "--no-trunc", "--format", "{{json .}}", timeout=10, check=False)):
            names[c.get("ID", "")] = _labels(c.get("Labels", "")).get("com.docker.compose.project") or c.get("Names", "")
    except Exception:
        pass
    _NAMES.update(t=time.time(), map=names)
    return names


def _package_names() -> dict[str, str]:
    try:
        from .spk import installed_list
        return {p["package"].lower(): p["dname"] for p in installed_list()}
    except Exception:  # noqa: BLE001
        return {}


def _procs() -> list[tuple[str, list[str], int]]:
    out = []
    for p in psutil.process_iter(["pid", "cmdline", "memory_info"]):
        mi = p.info.get("memory_info")
        if not mi or not mi.rss:
            continue
        try:
            with open(f"/proc/{p.info['pid']}/cgroup") as f:
                cg = f.read().strip().splitlines()[-1].split(":", 2)[-1]
        except (OSError, IndexError):
            cg = ""
        out.append((cg, p.info.get("cmdline") or [], mi.rss))
    return out


@router.get("/memory")
def memory(_=Depends(require_admin)):
    """Memory by app, biggest first, plus the parts that aren't an app (cache, kernel)."""
    if _CACHE["data"] and time.time() - _CACHE["t"] < 10:
        return _CACHE["data"]
    vm = psutil.virtual_memory()
    if DEV:
        groups = {("vm", "Windows 11"): 8 << 30, ("app", "immich"): 3 << 30, ("service", "Jellyfin"): 900 << 20,
                  ("service", "Cairnstone"): 210 << 20, ("app", "comfyui"): 2 << 30, ("service", "File sharing (SMB)"): 120 << 20}
    else:
        groups = group(_procs(), _container_names(), _package_names())
    used = vm.total - vm.available
    rows = sorted(({"kind": k, "name": n, "bytes": b} for (k, n), b in groups.items() if b >= 16 << 20),
                  key=lambda r: -r["bytes"])
    apps = sum(r["bytes"] for r in rows)
    data = {"total": vm.total, "used": used, "available": vm.available,
            "cache": max(0, vm.available - vm.free),          # (disk cache: given back whenever something needs it)
            "other": max(0, used - apps),                      # (kernel, drivers, small programs)
            "rows": rows}
    _CACHE.update(t=time.time(), data=data)
    return data
