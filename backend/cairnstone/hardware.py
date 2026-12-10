"""Hardware & Power (DSM: Control Panel > Hardware & Power).

- Drive hibernation: hard drives that have been idle for N minutes spin down (hd-idle watches
  the I/O counters; it works for drives that ignore their own standby timer). SSDs and the
  system drive are left alone. Background checks (health/SMART) don't wake sleeping drives.
- Power schedule: shut down at set times, and start up again at set times where the board's
  real-time clock can wake the machine (most PCs; the alarm is set before each shutdown).
- Wake-on-LAN: let the NAS be switched on from the network; and wake other computers from here.
- Temperatures and fans as the hardware reports them.
"""
import datetime
import json
import os
import shutil
import re
import socket
import subprocess

import psutil
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from .auth import require_admin
from .util import DEV, STATE_DIR, run

router = APIRouter(prefix="/api/hardware", tags=["hardware"])
CFG = os.path.join(STATE_DIR, "hardware.json")
HDIDLE_DEFAULT = os.path.join(STATE_DIR, "hd-idle") if DEV else "/etc/default/hd-idle"
UNIT_DIR = os.path.join(STATE_DIR, "units") if DEV else "/etc/systemd/system"
WAKEALARM = "/sys/class/rtc/rtc0/wakealarm"
DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
DEFAULTS = {"hibernate_minutes": 0, "schedule": [], "wol": []}


def load() -> dict:
    try:
        return {**DEFAULTS, **json.load(open(CFG))}
    except (OSError, ValueError):
        return dict(DEFAULTS)


def save(cfg: dict) -> None:
    with open(CFG + ".new", "w") as f:
        json.dump(cfg, f, indent=1)
    os.replace(CFG + ".new", CFG)


# ---------- drive hibernation ----------

def hard_drives() -> list[dict]:
    """Spinning data drives (not SSDs, not the system drive)."""
    from .storage import list_disks
    out = []
    for d in list_disks():
        if d.get("rota") and not d.get("system"):
            out.append(d)
    return out


def render_hdidle(minutes: int, disks: list[str]) -> str:
    """/etc/default/hd-idle (pure; unit tested). -i 0 = default off; each listed drive gets the timeout."""
    if minutes <= 0 or not disks:
        return 'START_HD_IDLE=false\nHD_IDLE_OPTS="-i 0"\n'
    opts = ["-i", "0"] + [x for d in disks for x in ("-a", d, "-i", str(minutes * 60))]
    return f'START_HD_IDLE=true\nHD_IDLE_OPTS="{" ".join(opts)}"\n'


def apply_hibernation(cfg: dict) -> None:
    disks = [d["name"] for d in hard_drives()] if not DEV else ["sdb"]
    with open(HDIDLE_DEFAULT, "w") as f:
        f.write(render_hdidle(int(cfg["hibernate_minutes"]), disks))
    if DEV:
        return
    if int(cfg["hibernate_minutes"]) > 0 and disks:
        run(["systemctl", "enable", "hd-idle"], check=False)
        run(["systemctl", "restart", "hd-idle"], check=False)
    else:
        run(["systemctl", "disable", "--now", "hd-idle"], check=False)


def drive_states() -> list[dict]:
    out = []
    for d in hard_drives() if not DEV else [{"name": "sdb", "model": "WD Red", "serial": "X"}]:
        state = "unknown"
        if not DEV:
            try:                    # (a drive stuck in the kernel mustn't hang the caller)
                r = subprocess.run(["hdparm", "-C", f"/dev/{d['name']}"], capture_output=True, text=True, timeout=10)
            except subprocess.TimeoutExpired:
                out.append({"name": d["name"], "model": d.get("model", ""), "serial": d.get("serial", ""), "state": "unknown"})
                continue
            m = re.search(r"drive state is:\s+(.+)", r.stdout)
            state = "asleep" if m and "standby" in m.group(1) else "spinning" if m else "unknown"
        out.append({"name": d["name"], "model": d.get("model", ""), "serial": d.get("serial", ""), "state": state})
    return out


# ---------- power schedule ----------

def _on_days(e: dict) -> list[int]:
    return sorted({int(x) for x in e.get("days", []) if 0 <= int(x) <= 6})


def next_time(entries: list[dict], action: str, after: datetime.datetime) -> datetime.datetime | None:
    """The next time any enabled entry of this action fires (pure; unit tested)."""
    best = None
    for e in entries:
        if e.get("action") != action or not e.get("enabled", True):
            continue
        hh, mm = (int(x) for x in e["time"].split(":"))
        for add in range(0, 8):
            day = after.date() + datetime.timedelta(days=add)
            if day.weekday() not in _on_days(e):
                continue
            t = datetime.datetime.combine(day, datetime.time(hh, mm), after.tzinfo)
            if t > after:
                best = t if best is None or t < best else best
                break
    return best


def rtc_supported() -> bool:
    return os.path.exists(WAKEALARM)


def set_wake_alarm(cfg: dict) -> datetime.datetime | None:
    """Program the real-time clock for the next scheduled start-up (or clear it)."""
    now = datetime.datetime.now().astimezone()
    nxt = next_time(cfg["schedule"], "startup", now + datetime.timedelta(minutes=2))
    if DEV or not rtc_supported():
        return nxt
    try:
        with open(WAKEALARM, "w") as f:
            f.write("0")
        if nxt:
            with open(WAKEALARM, "w") as f:
                f.write(str(int(nxt.timestamp())))
    except OSError:
        return None          # (many PC clocks can only wake the machine up to 24 hours ahead)
    return nxt


def wake_alarm() -> int | None:
    """The start-up time actually programmed into the clock."""
    try:
        v = open(WAKEALARM).read().strip()
        return int(v) if v else None
    except (OSError, ValueError):
        return None


def render_shutdown_units(entries: list[dict]) -> dict[str, str]:
    """systemd timer + service that shut the NAS down on the schedule (pure; unit tested)."""
    cal = []
    for e in entries:
        if e.get("action") == "shutdown" and e.get("enabled", True) and _on_days(e):
            cal.append(f"OnCalendar={','.join(DAYS[d] for d in _on_days(e))} *-*-* {e['time']}:00")
    if not cal:
        return {}
    return {
        "cyn-power-off.timer": "[Unit]\nDescription=Cairnstone scheduled shutdown\n\n[Timer]\n" + "\n".join(cal) +
                               "\n\n[Install]\nWantedBy=timers.target\n",
        "cyn-power-off.service": "[Unit]\nDescription=Cairnstone scheduled shutdown\n\n[Service]\nType=oneshot\n"
                                 "WorkingDirectory=/opt/cairnstone/backend\nEnvironment=CYN_STATE=/var/lib/cairnstone\n"
                                 "ExecStart=/usr/bin/python3 -m cairnstone.hardware scheduled-shutdown\n",
    }


def apply_schedule(cfg: dict) -> None:
    units = render_shutdown_units(cfg["schedule"])
    for name in ("cyn-power-off.timer", "cyn-power-off.service"):
        path = os.path.join(UNIT_DIR, name)
        if name in units:
            os.makedirs(UNIT_DIR, exist_ok=True)
            with open(path, "w") as f:
                f.write(units[name])
        elif os.path.exists(path):
            if not DEV:
                run(["systemctl", "disable", "--now", "cyn-power-off.timer"], check=False)
            os.remove(path)
    if not DEV:
        run(["systemctl", "daemon-reload"])
        if units:
            run(["systemctl", "enable", "--now", "cyn-power-off.timer"])
    set_wake_alarm(cfg)


def scheduled_shutdown() -> None:
    """Runs from the timer. Never shut down in the middle of a backup, a RAID rebuild or a scrub."""
    from . import backup, storage
    busy = []
    for t in backup.load_tasks():
        if backup.read_status(t["id"]).get("state") == "running":
            busy.append(f"backup '{t['name']}'")
    for p in storage.pools():
        if p["status"].startswith(("rebuilding", "resync", "scrub", "reshap")):
            busy.append(f"{p['label']} ({p['status']})")
    if busy:
        from .notify import notify
        notify("warning", "Scheduled shutdown skipped", "The NAS stays on because it is busy: " + ", ".join(busy) + ".", event="power")
        return
    set_wake_alarm(load())
    subprocess.run(["systemctl", "poweroff"])


# ---------- Wake-on-LAN ----------

# ---------- video acceleration (hardware transcoding for media servers) ----------

VENDORS = {"0x8086": "intel", "0x1002": "amd", "0x10de": "nvidia"}
JELLYFIN_SETTING = {"intel": "Intel QuickSync (QSV)", "amd": "Video Acceleration API (VAAPI)",
                    "nvidia": "Nvidia NVENC", "other": "Video Acceleration API (VAAPI)"}


def video_accel() -> dict:
    """{"kind": intel|amd|nvidia|other|None, "name", "dri": [render nodes], "nvidia_runtime": bool}."""
    dri = sorted(f"/dev/dri/{n}" for n in (os.listdir("/dev/dri") if os.path.isdir("/dev/dri") else []) if n.startswith("renderD"))
    kind, name = None, ""
    for node in dri:
        base = f"/sys/class/drm/{os.path.basename(node)}/device"
        try:
            vendor = open(f"{base}/vendor").read().strip()
        except OSError:
            continue
        kind = VENDORS.get(vendor, "other")
        try:
            name = subprocess.run(["lspci", "-s", os.path.basename(os.path.realpath(base)), "-mm"], capture_output=True,
                                  text=True, timeout=5).stdout.split('"')[5]
        except (OSError, IndexError, subprocess.SubprocessError):
            name = kind
        if kind in ("intel", "amd"):
            break                                  # (prefer the integrated GPU for transcoding)
    nvidia_rt = shutil.which("nvidia-container-runtime") is not None and os.path.exists("/dev/nvidia0")
    if nvidia_rt and kind in (None, "nvidia", "other"):
        kind = "nvidia"
    if kind == "nvidia" and not nvidia_rt:
        kind = None                                # (an NVIDIA card needs its driver + container toolkit first)
    return {"kind": kind, "name": name, "dri": dri, "nvidia_runtime": nvidia_rt,
            "jellyfin_setting": JELLYFIN_SETTING.get(kind or "", "")}


def graphics() -> list[dict]:
    """Every graphics card: [{"slot", "vendor", "name", "driver"}] (driver: the kernel driver in use, or "")."""
    if DEV:
        return [{"slot": "0000:00:02.0", "vendor": "intel", "name": "UHD Graphics 770", "driver": "i915", "device": 0x4680},
                {"slot": "0000:01:00.0", "vendor": "nvidia", "name": "GeForce RTX 3060", "driver": "nouveau", "device": 0x2504}]
    out = []
    base = "/sys/bus/pci/devices"
    for slot in sorted(os.listdir(base)) if os.path.isdir(base) else []:
        try:
            if not open(f"{base}/{slot}/class").read().startswith("0x03"):
                continue
            vendor = VENDORS.get(open(f"{base}/{slot}/vendor").read().strip(), "other")
        except OSError:
            continue
        drv = os.path.basename(os.path.realpath(f"{base}/{slot}/driver")) if os.path.exists(f"{base}/{slot}/driver") else ""
        try:
            device = int(open(f"{base}/{slot}/device").read().strip(), 16)
        except (OSError, ValueError):
            device = 0
        try:
            name = subprocess.run(["lspci", "-s", slot, "-mm"], capture_output=True, text=True, timeout=5).stdout.split('"')[5]
        except (OSError, IndexError, subprocess.SubprocessError):
            name = vendor
        out.append({"slot": slot, "vendor": vendor, "name": name, "driver": drv, "device": device})
    return out


GPU_Q = "name,memory.total,memory.used,utilization.gpu,temperature.gpu,power.draw,driver_version,pci.bus_id"


def parse_smi(text: str) -> list[dict]:
    """nvidia-smi's CSV (GPU_Q, noheader, nounits) as [{name, mem_total, mem_used (MiB), busy %, temp °C, watts,
    driver, slot}] - a value a card doesn't report ("[N/A]") is None. (pure; unit tested)"""
    def num(v):
        try:
            return float(v)
        except ValueError:
            return None
    out = []
    for line in text.strip().splitlines():
        f = [x.strip() for x in line.split(",")]
        if len(f) < 8:
            continue
        out.append({"name": f[0], "mem_total": num(f[1]), "mem_used": num(f[2]), "busy": num(f[3]), "temp": num(f[4]),
                    "watts": num(f[5]), "driver": f[6], "slot": f[7].lower()[-12:]})
    return out


def nvidia_live() -> list[dict]:
    """Memory, load and temperature of each NVIDIA card (needs its driver; [] without)."""
    if DEV:
        return parse_smi("NVIDIA GeForce RTX 3060, 12288, 5321, 37, 54, 41.20, 580.95.05, 00000000:01:00.0")
    if not shutil.which("nvidia-smi"):
        return []
    try:
        r = subprocess.run(["nvidia-smi", f"--query-gpu={GPU_Q}", "--format=csv,noheader,nounits"],
                           capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return []
    return parse_smi(r.stdout) if r.returncode == 0 else []


def secure_boot() -> bool:
    """Secure Boot on? (then a driver built here, like NVIDIA's, only loads once its key is enrolled)"""
    import glob
    for f in glob.glob("/sys/firmware/efi/efivars/SecureBoot-*"):
        try:
            return open(f, "rb").read()[-1:] == b"\x01"
        except OSError:
            pass
    return False


def nvidia_state() -> dict | None:
    """None without an NVIDIA card; else what's installed for it."""
    cards = [g for g in graphics() if g["vendor"] == "nvidia"]
    if not cards:
        return None
    plan = driver_plan([c.get("device", 0) for c in cards])
    installed = DEV or os.path.exists("/usr/bin/nvidia-smi")
    return {"cards": [c["name"] for c in cards], "driver": any(c["driver"] == "nvidia" for c in cards), "plan": plan,
            "needs_newer": installed and plan == "nvidia-open" and not DEV and not os.path.exists(NVIDIA_PIN),
            "driver_installed": installed,
            "toolkit": shutil.which("nvidia-ctk") is not None, "secure_boot": secure_boot(),
            "installing": _nvidia_job_running()}


NVIDIA_JOB = os.path.join(STATE_DIR, "nvidia-job")
NVIDIA_PIN = "/etc/apt/preferences.d/cairnstone-nvidia"
TURING = 0x1E00          # (PCI device ids from the GeForce 20 / GTX 16 series on; Blackwell - RTX 50 - starts at 0x2900)


def driver_plan(devices: list[int]) -> str:
    """Which driver: "nvidia-open" (NVIDIA's own repository, 620 series, open kernel modules) for the GeForce 20 /
    GTX 16 series and newer - the only one that drives the RTX 50 series, and the same one for a 2060, 3060, 4080 or
    5080, so swapping cards needs nothing reinstalled; "debian" (Debian's 550) only when a card is older than that
    (the 620 series no longer supports the GTX 900 / 10 series). (pure; unit tested)"""
    devs = [d for d in devices if d]
    if devs and all(d >= TURING for d in devs):
        return "nvidia-open"
    return "debian" if devs else "nvidia-open"


def _nvidia_job_running() -> str | None:
    try:
        jid = open(NVIDIA_JOB).read().strip()
    except OSError:
        return None
    from . import containers as ct
    try:
        return jid if (ct.job_state(jid) or {}).get("state") == "running" else None
    except Exception:
        return None


# The driver (built for the kernel by DKMS) + NVIDIA's container toolkit (from NVIDIA's own signed repository: Debian
# doesn't have it), so apps like Jellyfin, Immich, Speech to text and the Image generator can use the card. A restart
# finishes it. Which driver: see driver_plan().
NVIDIA_HEADERS = r"""set -e
export DEBIAN_FRONTEND=noninteractive
apt-get update -q
apt-get install -y -q linux-headers-amd64 "linux-headers-$(uname -r)" || apt-get install -y -q linux-headers-amd64
install -d -m 755 /usr/share/keyrings
"""
NVIDIA_DEBIAN = r"""echo '==> Driver (Debian non-free: nvidia-driver 550, built for this kernel)'
grep -rqs 'non-free' /etc/apt/sources.list /etc/apt/sources.list.d/ || { echo 'Debian non-free sources are not enabled'; exit 1; }
apt-get install -y -q nvidia-driver firmware-misc-nonfree nvidia-smi
"""
NVIDIA_OPEN = r"""echo '==> Driver (NVIDIA repository for Debian 13: 620 series, open kernel modules - GeForce 20 series and newer)'
curl -fsSL -o /tmp/cuda-keyring.deb https://developer.download.nvidia.com/compute/cuda/repos/debian13/x86_64/cuda-keyring_1.1-1_all.deb
dpkg -i /tmp/cuda-keyring.deb
rm -f /tmp/cuda-keyring.deb
cat > /etc/apt/preferences.d/cairnstone-nvidia <<'PIN'
# Cairnstone: stay on NVIDIA's 620 driver series (it drives the GeForce 20 series up to the RTX 50 series;
# a later series might drop the older cards). Security and bug-fix updates within 620 still come in.
Package: *nvidia* libcuda* libnv* libxnvctrl* xserver-xorg-video-nvidia
Pin: version 620.*
Pin-Priority: 900
PIN
apt-get update -q
# (nvidia-smi comes with nvidia-open, in NVIDIA's nvidia-driver-cuda: Debian's nvidia-smi package conflicts with it)
apt-get install -y -q nvidia-open
"""
# (Debian's 550 driver only: NVIDIA's CUDA repository, used for the 620 driver, carries the container toolkit itself)
NVIDIA_TOOLKIT_REPO = r"""curl -fsSL https://nvidia.github.io/libnvidia-container/gpgkey | gpg --dearmor --yes -o /usr/share/keyrings/nvidia-container-toolkit.gpg
curl -fsSL https://nvidia.github.io/libnvidia-container/stable/deb/nvidia-container-toolkit.list   | sed 's#deb https://#deb [signed-by=/usr/share/keyrings/nvidia-container-toolkit.gpg] https://#'   > /etc/apt/sources.list.d/nvidia-container-toolkit.list
apt-get update -q
"""
NVIDIA_TOOLKIT = r"""echo '==> Container toolkit (NVIDIA repository) for apps like Jellyfin and Immich'
apt-get install -y -q nvidia-container-toolkit
nvidia-ctk runtime configure --runtime=docker
systemctl restart docker || true
echo '==> Keep the open-source nouveau driver off the card (otherwise it can take the card first at start-up)'
printf '# Cairnstone: the NVIDIA driver drives this card\nblacklist nouveau\noptions nouveau modeset=0\n' > /etc/modprobe.d/cairnstone-nvidia-no-nouveau.conf
update-initramfs -u
echo '==> Done. Restart the NAS to start using the NVIDIA driver.'
"""


def nvidia_script(plan: str) -> str:
    if plan == "nvidia-open":
        return NVIDIA_HEADERS + NVIDIA_OPEN + NVIDIA_TOOLKIT
    return NVIDIA_HEADERS + NVIDIA_DEBIAN + NVIDIA_TOOLKIT_REPO + NVIDIA_TOOLKIT


NVIDIA_SCRIPT = nvidia_script("nvidia-open")


NVIDIA_HOSTS = ("deb.debian.org", "developer.download.nvidia.com")


def unreachable(hosts, resolve=socket.getaddrinfo) -> list[str]:
    """The hosts whose names don't resolve - checked before a download-heavy install, so a NAS without DNS
    says so at once instead of apt retrying every package for many minutes."""
    bad = []
    for host in hosts:
        try:
            resolve(host, 443)
        except OSError:
            bad.append(host)
    return bad


@router.post("/nvidia/install")
def nvidia_install(_=Depends(require_admin)):
    st = nvidia_state()
    if not st:
        raise HTTPException(400, "no NVIDIA graphics card found")
    if st["installing"]:
        raise HTTPException(409, "the NVIDIA driver is already being installed")
    if DEV:
        return {"job": None}
    if bad := unreachable(NVIDIA_HOSTS):
        raise HTTPException(409, "The NAS can't look up " + ", ".join(bad) + " on the internet, so it can't download the driver. "
                            "Check Control Panel > Network > General: the DNS servers box needs your router's address "
                            "(or press Use public DNS) - then try again.")
    from . import containers as ct
    jid = ct.start_job("Install NVIDIA driver", ["bash", "-c", nvidia_script(st["plan"])])
    with open(NVIDIA_JOB, "w") as f:
        f.write(jid)
    return {"job": jid}


# ---------- memory test (memtest86+, started once at the next restart) ----------

GRUB_CFG = "/boot/grub/grub.cfg"


def memtest_entry(grub_cfg: str, efi: bool) -> str | None:
    """The GRUB menu entry that runs memtest86+ on this machine (pure; unit tested)."""
    titles = re.findall(r"^\s*menuentry\s+'([^']*memtest[^']*)'", grub_cfg, re.M | re.I)
    want = [t for t in titles if ("efi" in t.lower()) == efi] or titles
    x64 = [t for t in want if "64" in t]
    return (x64 or want or [None])[0]


# ---------- memory compression (zram) ----------
ZRAM_CONF = os.path.join(STATE_DIR, "zram-generator.conf") if DEV else "/etc/systemd/zram-generator.conf"
ZRAM_GENERATOR = "/usr/lib/systemd/system-generators/zram-generator"
ZRAM_TEXT = ("# Managed by Cairnstone (Control Panel > Hardware & Power > Memory compression)\n"
             "[zram0]\nzram-size = min(ram / 4, 8192)\ncompression-algorithm = zstd\nswap-priority = 100\n")


def zram_state() -> dict:
    on = os.path.exists(ZRAM_CONF) and any(m in open(ZRAM_CONF).read() for m in ("Managed by Cairnstone", "Managed by Cynthology"))
    active, size = False, 0
    try:
        for line in open("/proc/swaps").read().splitlines()[1:]:
            f = line.split()
            if f[0].startswith("/dev/zram"):
                active, size = True, int(f[2]) // 1024
    except OSError:
        pass
    return {"available": DEV or os.path.exists(ZRAM_GENERATOR), "on": on, "active": active, "size_mb": size}


class Zram(BaseModel):
    on: bool


@router.put("/memory-compression")
def set_zram(body: Zram, _=Depends(require_admin)):
    """Compressed swap in RAM: under memory pressure, pages are compressed instead of written to disk -
    VMs and containers keep running smoothly. Uses up to a quarter of RAM (8 GB at most)."""
    st = zram_state()
    if not st["available"]:
        raise HTTPException(400, "memory compression isn't installed yet - update Cairnstone first")
    if os.path.exists(ZRAM_CONF) and not st["on"]:
        raise HTTPException(409, f"{ZRAM_CONF} was set up by hand - edit it there")
    if body.on:
        with open(ZRAM_CONF, "w") as f:
            f.write(ZRAM_TEXT)
    elif os.path.exists(ZRAM_CONF):
        os.remove(ZRAM_CONF)
    if not DEV:
        run(["systemctl", "daemon-reload"], check=False)
        if body.on:
            run(["systemctl", "restart", "systemd-zram-setup@zram0.service"], check=False)
        else:
            run(["systemctl", "stop", "systemd-zram-setup@zram0.service"], check=False)
    return zram_state()


def memtest_state() -> dict:
    if DEV:
        return {"available": True, "entry": "Memory test (memtest86+x64.efi)"}
    try:
        cfg = open(GRUB_CFG).read()
    except OSError:
        return {"available": False}
    entry = memtest_entry(cfg, os.path.isdir("/sys/firmware/efi"))
    saved = "saved" in subprocess.run(["sh", "-c", ". /etc/default/grub; for f in /etc/default/grub.d/*.cfg; do [ -e \"$f\" ] && . \"$f\"; done; "
                                       "echo \"$GRUB_DEFAULT\""], capture_output=True, text=True).stdout
    return {"available": bool(entry) and saved, "entry": entry}


@router.post("/memtest")
def memtest(_=Depends(require_admin)):
    """Restart into the memory test, once (the restart after it is a normal one)."""
    st = memtest_state()
    if not st["available"]:
        raise HTTPException(400, "the memory test isn't installed on this NAS (update Cairnstone, or: sudo apt install memtest86+)")
    if DEV:
        return {"ok": True}
    r = subprocess.run(["grub-reboot", st["entry"]], capture_output=True, text=True)
    if r.returncode != 0:
        raise HTTPException(500, "couldn't set the next start-up: " + (r.stderr or r.stdout).strip()[-200:])
    run(["systemctl", "reboot"])
    return {"ok": True}


def nvidia_compute() -> str:
    """The NVIDIA card AI apps can run on (its name), or "" - driver and container toolkit both needed."""
    if not (shutil.which("nvidia-container-runtime") and os.path.exists("/dev/nvidia0")):
        return ""
    cards = [g["name"] for g in graphics() if g["vendor"] == "nvidia"]
    return cards[0] if cards else "NVIDIA"


def gpu_compose(indent: str, compute: bool = False) -> str:
    """The compose lines that hand the GPU to a container (empty without one). compute: AI apps need the
    NVIDIA card (CUDA) even when an Intel/AMD chip is preferred for video transcoding."""
    v = video_accel()
    if compute and not v["nvidia_runtime"]:
        return ""
    if v["kind"] == "nvidia" or compute:
        lines = ["deploy:", "  resources:", "    reservations:", "      devices:", "        - driver: nvidia",
                 "          count: all", "          capabilities: [gpu, video, compute, utility]"]
    elif v["dri"] and v["kind"] in ("intel", "amd", "other"):   # (not an NVIDIA card waiting for its driver)
        import grp
        gids = []
        for g in ("render", "video"):
            try:
                gids.append(str(grp.getgrnam(g).gr_gid))
            except KeyError:
                pass
        lines = ["devices:", "  - /dev/dri:/dev/dri"] + (["group_add:"] + [f'  - "{x}"' for x in gids] if gids else [])
    else:
        return ""
    return "".join(f"{indent}{ln}\n" for ln in lines)


def nics() -> list[dict]:
    from .network import physical_nics
    out = []
    for n in physical_nics() if not DEV else ["eth0"]:
        txt = "" if DEV else subprocess.run(["ethtool", n], capture_output=True, text=True).stdout
        sup = re.search(r"Supports Wake-on:\s*(\S+)", txt)
        cur = re.search(r"^\s*Wake-on:\s*(\S+)", txt, re.M)
        mac = psutil.net_if_addrs().get(n, [])
        mac = next((a.address for a in mac if a.family == psutil.AF_LINK), "")
        out.append({"name": n, "mac": mac, "supported": bool(sup and "g" in sup.group(1)) or DEV,
                    "enabled": bool(cur and "g" in cur.group(1))})
    return out


def apply_wol(cfg: dict) -> None:
    if DEV:
        return
    for n in nics():
        if n["supported"]:
            run(["ethtool", "-s", n["name"], "wol", "g" if n["name"] in cfg["wol"] else "d"], check=False)


def magic_packet(mac: str) -> bytes:
    hexs = re.sub(r"[:.\-\s]", "", mac)
    raw = bytes.fromhex(hexs) if re.fullmatch(r"[0-9a-fA-F]{12}", hexs) else b""
    if len(raw) != 6:
        raise HTTPException(400, "a MAC address looks like 00:11:22:33:44:55")
    return b"\xff" * 6 + raw * 16


def boot() -> None:
    """cairnstone-power.service at every start: re-apply what the hardware forgets."""
    cfg = load()
    apply_wol(cfg)
    apply_hibernation(cfg)        # (drive names can change between boots)
    set_wake_alarm(cfg)


# ---------- System details (like CPU-Z): processor, memory sticks, motherboard, BIOS ----------

def parse_lscpu(data: dict) -> dict:
    """lscpu -J (fields may be nested) -> the processor's details. (pure; unit tested)"""
    f: dict = {}

    def walk(items):
        for it in items or []:
            f.setdefault(it.get("field", "").rstrip(":"), it.get("data", ""))
            walk(it.get("children"))
    walk(data.get("lscpu"))

    def n(k):
        try:
            return int(float(f.get(k) or 0))
        except ValueError:
            return 0
    sockets, cores, tpc = n("Socket(s)") or 1, n("Core(s) per socket"), n("Thread(s) per core") or 1
    caches = {k.split()[0]: re.sub(r"\s*\(.*\)", "", v or "") for k, v in f.items() if re.match(r"^L[1-3][di]?( cache)?$", k) and v}
    return {"model": f.get("Model name", ""), "sockets": sockets, "cores": cores * sockets, "threads": cores * sockets * tpc,
            "max_mhz": n("CPU max MHz"), "caches": caches,
            "virtualization": f.get("Virtualization", "")}


def parse_dmi(text: str) -> list[dict]:
    """dmidecode output -> one dict per record (key: value lines). Serial numbers are left out. (pure; unit tested)"""
    out, cur = [], None
    for line in text.splitlines():
        if line.startswith("Handle "):
            cur = {}
            out.append(cur)
        elif cur is not None and line.startswith("\t") and not line.startswith("\t\t") and ":" in line:
            k, v = line.strip().split(":", 1)
            if "serial" not in k.lower() and "asset tag" not in k.lower():
                cur[k.strip()] = v.strip()
    return [r for r in out if r]


def _junk(v: str) -> str:
    return "" if not v or v.lower() in ("unknown", "not specified", "none", "to be filled by o.e.m.", "default string",
                                        "not provided", "undefined") else v


def memory_slots(text: str) -> list[dict]:
    """dmidecode -t 17 -> every memory slot: {slot, size, type, speed, maker, part} (size "" = empty). (pure)"""
    slots = []
    for r in parse_dmi(text):
        if "Size" not in r:
            continue
        size = "" if r["Size"].lower().startswith("no module") else r["Size"]
        slots.append({"slot": _junk(r.get("Locator", "")) or _junk(r.get("Bank Locator", "")), "size": size,
                      "type": _junk(r.get("Type", "")) if size else "", "form": _junk(r.get("Form Factor", "")) if size else "",
                      "speed": _junk(r.get("Configured Memory Speed", "") or r.get("Configured Clock Speed", "")) if size else "",
                      "rated": _junk(r.get("Speed", "")) if size else "",
                      "maker": _junk(r.get("Manufacturer", "")) if size else "", "part": _junk(r.get("Part Number", "")) if size else ""})
    return slots


def _dmidecode(t: str) -> str:
    try:
        return subprocess.run(["dmidecode", "-t", t], capture_output=True, text=True, timeout=15).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def _sysid(name: str) -> str:
    try:
        return _junk(open(f"/sys/class/dmi/id/{name}").read().strip())
    except OSError:
        return ""


DEV_DMI17 = """Handle 0x0040, DMI type 17, 92 bytes
Memory Device
\tSize: 16 GB
\tForm Factor: DIMM
\tLocator: DIMM_A1
\tType: DDR4
\tSpeed: 3200 MT/s
\tManufacturer: Corsair
\tSerial Number: 00000000
\tPart Number: CMK32GX4M2E3200C16
\tConfigured Memory Speed: 2133 MT/s

Handle 0x0041, DMI type 17, 92 bytes
Memory Device
\tSize: No Module Installed
\tLocator: DIMM_A2

Handle 0x0042, DMI type 17, 92 bytes
Memory Device
\tSize: 16 GB
\tForm Factor: DIMM
\tLocator: DIMM_B1
\tType: DDR4
\tSpeed: 3200 MT/s
\tManufacturer: Corsair
\tPart Number: CMK32GX4M2E3200C16
\tConfigured Memory Speed: 2133 MT/s

Handle 0x0043, DMI type 17, 92 bytes
Memory Device
\tSize: No Module Installed
\tLocator: DIMM_B2
"""


@router.get("/details")
def details(_=Depends(require_admin)):
    try:
        cpu = parse_lscpu(json.loads(subprocess.run(["lscpu", "-J"], capture_output=True, text=True, timeout=10).stdout or "{}"))
    except (OSError, ValueError, subprocess.SubprocessError):
        cpu = {}
    tool = DEV or bool(shutil.which("dmidecode"))
    slots = memory_slots(DEV_DMI17 if DEV else _dmidecode("17")) if tool else []
    arr = [{"Maximum Capacity": "128 GB"}] if DEV else parse_dmi(_dmidecode("16")) if tool else []
    return {"cpu": cpu, "memory_total": psutil.virtual_memory().total, "tool": tool, "slots": slots,
            "max_memory": next((_junk(r.get("Maximum Capacity", "")) for r in arr if r.get("Maximum Capacity")), ""),
            "board": {"maker": _sysid("board_vendor"), "model": _sysid("board_name"), "version": _sysid("board_version")}
            if not DEV else {"maker": "ASUSTeK COMPUTER INC.", "model": "PRIME B560M-A", "version": "Rev 1.xx"},
            "bios": {"maker": _sysid("bios_vendor"), "version": _sysid("bios_version"), "date": _sysid("bios_date")}
            if not DEV else {"maker": "American Megatrends Inc.", "version": "1601", "date": "08/24/2023"}}


@router.post("/details/tool")
def details_tool(_=Depends(require_admin)):
    """Memory sticks need dmidecode (a small Debian tool that reads the motherboard's own list) - installed on request."""
    if DEV or shutil.which("dmidecode"):
        return {"ok": True}
    r = subprocess.run(["apt-get", "install", "-y", "-q", "--no-install-recommends", "dmidecode"], capture_output=True, text=True,
                       env={**os.environ, "DEBIAN_FRONTEND": "noninteractive"}, timeout=600)
    if r.returncode != 0:
        raise HTTPException(500, "couldn't install dmidecode: " + (r.stderr or r.stdout).strip()[-300:])
    return {"ok": True}


# ---------- API ----------

class Entry(BaseModel):
    action: str                    # shutdown | startup
    time: str                      # HH:MM
    days: list[int]                # 0 = Monday
    enabled: bool = True


class Settings(BaseModel):
    hibernate_minutes: int = 0
    schedule: list[Entry] = []
    wol: list[str] = []


class Wake(BaseModel):
    mac: str


@router.get("")
def get_hw(_=Depends(require_admin)):
    cfg = load()
    temps = {}
    try:
        for name, entries in (psutil.sensors_temperatures() or {}).items():
            for e in entries:
                if e.current:
                    temps[f"{name} {e.label}".strip()] = e.current
    except (AttributeError, OSError):
        pass
    fans = {}
    try:
        for name, entries in (psutil.sensors_fans() or {}).items():
            for e in entries:
                fans[f"{name} {e.label}".strip()] = e.current
    except (AttributeError, OSError):
        pass
    now = datetime.datetime.now().astimezone()
    nxt_on = next_time(cfg["schedule"], "startup", now)
    nxt_off = next_time(cfg["schedule"], "shutdown", now)
    return {**cfg, "drives": drive_states(), "nics": nics(), "rtc": rtc_supported() or DEV,
            "hdidle_installed": DEV or os.path.exists("/usr/sbin/hd-idle"),
            "next_startup": int(nxt_on.timestamp()) if nxt_on else None,
            "alarm_set": wake_alarm() if not DEV else (int(nxt_on.timestamp()) if nxt_on else None),
            "next_shutdown": int(nxt_off.timestamp()) if nxt_off else None,
            "temps": temps, "fans": fans, "graphics": graphics(), "nvidia": nvidia_state(), "gpu_live": nvidia_live(),
            "memtest": memtest_state(), "zram": zram_state(), "ram_mb": psutil.virtual_memory().total // 2**20}


@router.put("")
def put_hw(body: Settings, _=Depends(require_admin)):
    if not 0 <= body.hibernate_minutes <= 600:
        raise HTTPException(400, "hibernation: 0 (never) to 600 minutes")
    if 0 < body.hibernate_minutes < 10:
        raise HTTPException(400, "spinning drives up and down too often wears them out - use 10 minutes or more")
    for e in body.schedule:
        if e.action not in ("shutdown", "startup") or not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", e.time) \
                or not e.days or any(not 0 <= d <= 6 for d in e.days):
            raise HTTPException(400, "each schedule entry needs shutdown/startup, a time (HH:MM) and at least one day")
    names = {n["name"] for n in nics()}
    if any(w not in names for w in body.wol):
        raise HTTPException(400, "unknown network port")
    cfg = body.model_dump()
    save(cfg)
    apply_hibernation(cfg)
    apply_schedule(cfg)
    apply_wol(cfg)
    return get_hw(_=None)


@router.post("/wake")
def wake(body: Wake, _=Depends(require_admin)):
    """Send a Wake-on-LAN packet to another computer on the network."""
    pkt = magic_packet(body.mac)
    if not DEV:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            s.sendto(pkt, ("255.255.255.255", 9))
    return {"ok": True}


if __name__ == "__main__":
    import sys
    if sys.argv[1:2] == ["scheduled-shutdown"]:
        scheduled_shutdown()
    else:
        boot()
