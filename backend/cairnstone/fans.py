"""Fan control (Hardware & Power > Fans): quiet when the NAS is idle and cool, faster when the drives or the processor
warm up - by the drives' temperature first, because hard drives last longest kept around 30-45 °C.

Opt-in, step by step - nothing touches a fan until the administrator asks:
1. "Find my fans" briefly runs each fan header (the motherboard's PWM outputs, /sys/class/hwmon/*/pwmN) at full
   speed and at 40 %, and watches which fans' speeds follow. Then everything goes back to how it was.
2. Choosing Quiet, Cool or Full Speed starts a small service (cairnstone-fans) that sets the found headers every
   few seconds from a temperature curve. "BIOS" (the default) stops it and gives the fans back to the BIOS.

Safety: a drive at 55 °C or a processor at 90 °C means full speed whatever the curve says; no temperature to go by
means full speed; speeds rise at once and fall slowly; a header is never set below its minimum (a fan that stalls
at low speed is found in step 1); when the service stops - or crashes - the BIOS gets the fans back.
"""
import json
import os
import re
import signal
import subprocess
import sys
import threading
import time

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from .auth import require_admin
from .util import DEV, STATE_DIR, write_json

router = APIRouter(prefix="/api/hardware/fans", tags=["hardware"])
CFG = os.path.join(STATE_DIR, "fans.json")
STATE = os.path.join(STATE_DIR, "fans-state.json")
PROBING = os.path.join(STATE_DIR, "fans-probing.json")      # (a fan test under way: how each header was)
HWMON = os.environ.get("CYN_HWMON") or (os.path.join(STATE_DIR, "fake-hwmon") if DEV else "/sys/class/hwmon")
UNIT = "cairnstone-fans.service"
INTERVAL = 5
DRIVE_EVERY = 60                 # (drive temperatures change slowly; asking a drive too often isn't free)
EMERGENCY = {"drive": 55, "cpu": 90}
STEP_DOWN = 5                    # % per interval
# temperature (°C) -> fan speed (%) points; between points the speed is interpolated
PRESETS = {
    "quiet": {"drive": [[32, 25], [40, 40], [45, 70], [50, 100]], "cpu": [[45, 25], [65, 45], [78, 80], [86, 100]]},
    "cool": {"drive": [[28, 35], [35, 55], [42, 80], [47, 100]], "cpu": [[40, 35], [60, 55], [72, 85], [82, 100]]},
    "full": {"drive": [[0, 100]], "cpu": [[0, 100]]},
}
MODES = ("bios", *PRESETS)
_probe = {"running": False, "done": 0, "total": 0, "error": ""}


# ---------- the hardware ----------

def _read(path: str) -> str | None:
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        return None


def _write(path: str, value) -> None:
    with open(path, "w") as f:
        f.write(str(value))


def headers() -> list[dict]:
    """Every PWM output the kernel offers: {id, chip, pwm, enable, fans: [fan inputs on the same chip]}."""
    out = []
    try:
        chips = sorted(os.listdir(HWMON))
    except OSError:
        return []
    for c in chips:
        base = os.path.join(HWMON, c)
        name = _read(os.path.join(base, "name")) or c
        try:
            files = os.listdir(base)
        except OSError:
            continue
        fans = sorted(f for f in files if re.fullmatch(r"fan\d+_input", f))
        for f in sorted(files, key=lambda x: (len(x), x)):
            if re.fullmatch(r"pwm\d+", f) and f + "_enable" in files:
                out.append({"id": f"{name}/{f}", "chip": name, "pwm": os.path.join(base, f), "enable": os.path.join(base, f + "_enable"),
                            "fans": [{"id": f"{name}/{x.removesuffix('_input')}", "path": os.path.join(base, x),
                                      "label": _read(os.path.join(base, x.replace("_input", "_label"))) or x.removesuffix("_input")}
                                     for x in fans]})
    return out


def fan_inputs() -> list[dict]:
    """Every fan speed reading on every sensor chip, with or without control: [{id, path, label}]."""
    out = []
    try:
        chips = sorted(os.listdir(HWMON))
    except OSError:
        return []
    for c in chips:
        base = os.path.join(HWMON, c)
        name = _read(os.path.join(base, "name")) or c
        try:
            files = os.listdir(base)
        except OSError:
            continue
        for x in sorted((f for f in files if re.fullmatch(r"fan\d+_input", f)), key=lambda x: (len(x), x)):
            out.append({"id": f"{name}/{x.removesuffix('_input')}", "path": os.path.join(base, x),
                        "label": _read(os.path.join(base, x.replace("_input", "_label"))) or x.removesuffix("_input")})
    return out


# The usual mainboard sensor chips (Nuvoton, ITE). Linux doesn't load their drivers by itself - they sit on the
# old ISA bus with nothing to announce them - so "Look for fan sensors" tries them, on request only.
SENSOR_DRIVERS = ("nct6775", "nct6683", "it87")
MODULES_CONF = "/etc/modules-load.d/cairnstone-fans.conf"


def find_sensors() -> dict:
    """Load the first sensor driver that finds a chip with fans, and keep loading it at start-up."""
    before = {f["id"] for f in fan_inputs()}
    if DEV:
        return {"found": True, "driver": "nct6775", "fans": len(before), "hint": ""}
    tried = []
    for mod in SENSOR_DRIVERS:
        r = subprocess.run(["modprobe", mod], capture_output=True, text=True, timeout=30)
        tried.append(mod)
        if r.returncode != 0:
            continue
        time.sleep(0.5)
        now = [f for f in fan_inputs() if f["id"] not in before]
        if now:
            with open(MODULES_CONF, "w") as f:
                f.write(f"# Mainboard fan sensors (Cairnstone: Look for fan sensors)\n{mod}\n")
            return {"found": True, "driver": mod, "fans": len(now), "hint": ""}
        subprocess.run(["modprobe", "-r", mod], capture_output=True, timeout=30)   # (nothing of ours: leave it out)
    log = subprocess.run(["dmesg"], capture_output=True, text=True).stdout
    hint = ""
    if re.search(r"(nct6775|nct6683|it87).*(resource conflict|ACPI)", log, re.I) or re.search(r"ACPI Warning: SystemIO range.*conflicts", log):
        hint = ("The sensor chip is there, but the BIOS has claimed it (an ACPI resource conflict). Some boards let it go "
                "with the start-up option acpi_enforce_resources=lax.")
    return {"found": bool(before), "driver": "", "fans": len(before), "tried": tried, "hint": hint}


@router.post("/sensors")
def post_sensors(_=Depends(require_admin)):
    return find_sensors()


def rpm(path: str) -> int | None:
    v = _read(path)
    return int(v) if v and v.lstrip("-").isdigit() else None


def temps(drives: dict | None = None) -> dict:
    """{cpu: °C or None, drive: hottest hard drive °C or None}. Sleeping drives aren't woken (they're cool)."""
    cpu = None
    try:
        import psutil
        st = psutil.sensors_temperatures() or {}
        for chip in ("coretemp", "k10temp", "zenpower", "cpu_thermal", "acpitz"):
            vals = [e.current for e in st.get(chip, []) if e.current and (chip != "coretemp" or "Package" in (e.label or "")
                                                                            or not any("Package" in (x.label or "") for x in st[chip]))]
            if vals:
                cpu = max(vals)
                break
    except (AttributeError, OSError, ImportError):
        pass
    d = [t for t in (drives or {}).values() if isinstance(t, (int, float)) and t]
    return {"cpu": cpu, "drive": max(d) if d else None}


def drive_temps() -> dict:
    from . import hardware, storage
    out = {}
    for d in hardware.hard_drives():
        name = d["name"]
        try:
            s = storage.smart(name, let_sleep=True)
            out[name] = None if s.get("asleep") else (s.get("temperature") or "?")
        except Exception:  # noqa: BLE001
            out[name] = "?"                      # (awake or not, its temperature is unknown)
    return out


# ---------- the curve ----------

def curve(points: list, t: float) -> float:
    pts = sorted(points)
    if t <= pts[0][0]:
        return pts[0][1]
    for (t1, p1), (t2, p2) in zip(pts, pts[1:]):
        if t <= t2:
            return p1 + (p2 - p1) * (t - t1) / (t2 - t1)
    return pts[-1][1]


def target(mode: str, t: dict, drives_seen: bool = True) -> tuple[int, str]:
    """(speed %, why) for the temperatures. Pure; unit tested."""
    c = PRESETS[mode]
    if t.get("drive") is not None and t["drive"] >= EMERGENCY["drive"]:
        return 100, f"a drive is at {t['drive']:.0f} °C"
    if t.get("cpu") is not None and t["cpu"] >= EMERGENCY["cpu"]:
        return 100, f"the processor is at {t['cpu']:.0f} °C"
    parts = []
    if t.get("drive") is not None:
        parts.append((curve(c["drive"], t["drive"]), f"drives {t['drive']:.0f} °C"))
    if t.get("cpu") is not None:
        parts.append((curve(c["cpu"], t["cpu"]), f"processor {t['cpu']:.0f} °C"))
    if not parts:
        if not drives_seen:                       # (all hard drives asleep, no processor sensor: they're idle)
            return round(c["drive"][0][1]), "drives asleep"
        return 100, "no temperature to go by"
    pct, why = max(parts)
    return round(min(100, max(0, pct))), why


def smooth(prev: float | None, want: float) -> float:
    if prev is None or want >= prev:
        return want
    return max(want, prev - STEP_DOWN)


# ---------- configuration ----------

def load() -> dict:
    try:
        with open(CFG) as f:
            c = json.load(f)
    except (OSError, ValueError):
        c = {}
    return {"mode": c.get("mode", "bios"), "channels": c.get("channels", {}), "probed": c.get("probed", 0)}


def save(c: dict) -> None:
    write_json(CFG, c, indent=1)


def used(cfg: dict) -> list[dict]:
    """The headers to drive: found in step 1 to control at least one fan, and still there."""
    by = {h["id"]: h for h in headers()}
    return [{**by[i], **ch} for i, ch in cfg["channels"].items() if i in by and ch.get("controls")]


def give_back(cfg: dict | None = None) -> None:
    """Every header we touched back to how the BIOS had it."""
    cfg = cfg or load()
    by = {h["id"]: h for h in headers()}
    for i, ch in cfg["channels"].items():
        h = by.get(i)
        if not h:
            continue
        if ch.get("orig_enable") is None:
            if ch.get("controls"):                 # (how the BIOS had it is unknown: never leave it slow)
                try:
                    _write(h["pwm"], 255)
                except OSError:
                    pass
            continue
        restore(h, ch["orig_enable"], ch.get("orig_pwm"))


def restore(h: dict, enable, pwm, set_pwm: bool = False) -> None:
    """Put one header back. Each write tried on its own; a header that can't be handed back runs at full speed.
    set_pwm: also its speed value when the BIOS controls it (right after a test: it hasn't moved since)."""
    try:
        if pwm is not None and (str(enable) == "1" or set_pwm):
            _write(h["pwm"], pwm)
    except OSError:
        pass
    try:
        _write(h["enable"], enable)
        return
    except OSError:
        pass
    try:
        _write(h["pwm"], 255)
    except OSError:
        pass


# ---------- step 1: find the fans (only when asked) ----------

def _unlink(path: str) -> None:
    try:
        os.remove(path)
    except OSError:
        pass


def recover_probe() -> None:
    """At start-up: a fan test cut off by a restart or crash left headers in manual mode - put them back."""
    try:
        with open(PROBING) as f:
            pending = json.load(f)
    except (OSError, ValueError):
        return
    by = {h["id"]: h for h in headers()}
    for hid, o in pending.items():
        if hid in by and o.get("enable") is not None:
            restore(by[hid], o["enable"], o.get("pwm"), set_pwm=True)
    _unlink(PROBING)

def _dev_rpm_follow(h: dict, fan: dict) -> int | None:
    """(DEV: a pretend board - fan N spins with pwm N, the last header has nothing connected)"""
    n = re.search(r"\d+$", h["id"]).group()
    if fan["id"].endswith("fan" + n) and n != "3":
        return int(int(_read(h["pwm"]) or 0) * 5.5)
    return rpm(fan["path"])


def probe(settle: float = 6.0) -> dict:
    """Run each header at 100 % and 40 %; the fans that slow down belong to it. Everything is put back."""
    hs = headers()
    _probe.update(running=True, done=0, total=len(hs), error="")
    cfg = load()
    found = {}
    try:
        pending = {}
        for h in hs:
            orig_en, orig_pwm = _read(h["enable"]), _read(h["pwm"])
            pending[h["id"]] = {"enable": orig_en, "pwm": orig_pwm}
            write_json(PROBING, pending)                   # (before touching it: a restart mid-test puts it back)
            read = (lambda f, h=h: _dev_rpm_follow(h, f)) if DEV else (lambda f: rpm(f["path"]))
            try:
                _write(h["enable"], 1)
                _write(h["pwm"], 255)
                time.sleep(settle)
                hi = {f["id"]: read(f) for f in h["fans"]}
                _write(h["pwm"], 102)
                time.sleep(settle)
                lo = {f["id"]: read(f) for f in h["fans"]}
            except OSError as e:
                found[h["id"]] = {"controls": [], "error": str(e), "orig_enable": orig_en, "orig_pwm": orig_pwm}
                continue
            finally:
                if orig_en is not None:
                    restore(h, orig_en, orig_pwm, set_pwm=True)
                elif orig_pwm is not None:
                    try:
                        _write(h["pwm"], orig_pwm)
                    except OSError:
                        pass
                _probe["done"] += 1
            ctl = [f for f in hi if (hi[f] or 0) > 200 and (lo[f] or 0) < hi[f] * 0.8]
            stalls = any((hi[f] or 0) > 200 and not lo[f] for f in ctl)
            found[h["id"]] = {"controls": ctl, "rpm_full": {f: hi[f] for f in ctl}, "rpm_40": {f: lo[f] for f in ctl},
                              "min_pct": 55 if stalls else 30, "orig_enable": orig_en, "orig_pwm": orig_pwm,
                              "label": ", ".join(next((x["label"] for x in h["fans"] if x["id"] == f), f) for f in ctl)}
        cfg["channels"] = found
        cfg["probed"] = int(time.time())
        save(cfg)
        _unlink(PROBING)
        return found
    except Exception as e:  # noqa: BLE001
        _probe["error"] = str(e)
        raise
    finally:
        _probe["running"] = False


# ---------- the service (cairnstone-fans) ----------

class DriveReader(threading.Thread):
    """Drive temperatures every DRIVE_EVERY s beside the fan loop: a hanging drive mustn't freeze the fans."""
    def __init__(self, stop: threading.Event):
        super().__init__(daemon=True, name="drive-temps")
        self.stop, self.value, self.at = stop, None, 0.0

    def run(self):
        while not self.stop.is_set():
            try:
                self.value, self.at = drive_temps(), time.time()
            except Exception:  # noqa: BLE001
                pass
            self.stop.wait(DRIVE_EVERY)

    def current(self) -> dict | None:
        """The latest reading, or None when there's none from the last 3 readings' time."""
        if self.value is None:
            return {} if time.time() - self.started_at < 3 * DRIVE_EVERY else None
        return self.value if time.time() - self.at < 3 * DRIVE_EVERY else None

    def start(self):
        self.started_at = time.time()
        super().start()

def run() -> None:
    cfg = load()
    stop = threading.Event()
    if threading.current_thread() is threading.main_thread():
        signal.signal(signal.SIGTERM, lambda *_: stop.set())
        signal.signal(signal.SIGINT, lambda *_: stop.set())
    last = {}
    reader = DriveReader(stop)
    reader.start()
    try:
        while not stop.is_set():
            cfg = load()
            if cfg["mode"] == "bios":
                break
            drives = reader.current()
            t = temps(drives)
            if drives is None:                    # (no recent reading - a drive or controller hangs: assume the worst)
                drives = {}
                seen = True
            else:
                seen = any(v is not None for v in drives.values()) or not drives
            want, why = target(cfg["mode"], t, drives_seen=seen)
            out = {}
            for h in used(cfg):
                pct = max(want, h.get("min_pct", 30), h.get("min_user", 0))
                pct = smooth(last.get(h["id"]), pct)
                last[h["id"]] = pct
                try:
                    if _read(h["enable"]) != "1":
                        _write(h["enable"], 1)
                    _write(h["pwm"], round(pct * 255 / 100))
                except OSError as e:
                    out[h["id"]] = {"error": str(e)}
                    continue
                out[h["id"]] = {"pct": round(pct), "fans": {f: rpm(next(x["path"] for x in h["fans"] if x["id"] == f))
                                                             for f in h["controls"] if any(x["id"] == f for x in h["fans"])}}
            write_json(STATE, {"time": int(time.time()), "mode": cfg["mode"], "temps": t, "drives": drives, "want": want,
                               "why": why, "headers": out})
            stop.wait(INTERVAL)
    finally:
        give_back(cfg)


def state() -> dict:
    try:
        with open(STATE) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def health_issues() -> dict:
    cfg = load()
    if cfg["mode"] == "bios" or not cfg["channels"]:
        return {}
    st = state()
    if time.time() - st.get("time", 0) > 300:
        return {"fans-control": {"level": "warning", "title": "Fan control isn't running",
                                 "detail": "The fans follow the BIOS for now. Hardware & Power > Fans shows more; choosing the mode again restarts it."}}
    out = {}
    for hid, v in (st.get("headers") or {}).items():
        for f, r in (v.get("fans") or {}).items():
            if r == 0 and v.get("pct", 0) >= 30:
                out[f"fan-{f}-stopped"] = {"level": "warning", "title": f"Fan {f} has stopped",
                                           "detail": f"It should be turning ({v['pct']} %) but reports 0 RPM. Check that it isn't blocked or unplugged."}
    return out


_dev_thread: list = []


def _service(on: bool) -> None:
    if DEV:                                       # (DEV: the loop in a thread, so the page can be tried)
        if on and not any(t.is_alive() for t in _dev_thread):
            _dev_thread[:] = [threading.Thread(target=run, daemon=True)]
            _dev_thread[0].start()
        return
    subprocess.run(["systemctl", "enable" if on else "disable", "--now", UNIT], capture_output=True, timeout=30)
    if on:
        subprocess.run(["systemctl", "restart", UNIT], capture_output=True, timeout=30)


# ---------- API ----------

@router.get("")
def get_fans(_=Depends(require_admin)):
    cfg = load()
    hs = headers()
    live = {f["id"]: rpm(f["path"]) for h in hs for f in h["fans"]}
    return {"mode": cfg["mode"], "modes": list(MODES), "presets": PRESETS, "probed": cfg["probed"], "probe": dict(_probe),
            "headers": [{"id": h["id"], "chip": h["chip"], **{k: v for k, v in cfg["channels"].get(h["id"], {}).items()
                                                               if k in ("controls", "label", "min_pct", "min_user", "error")}}
                        for h in hs],
            "fans": live, "state": state() if cfg["mode"] != "bios" else {}, "emergency": EMERGENCY}


@router.post("/probe")
def start_probe(_=Depends(require_admin)):
    if _probe["running"]:
        raise HTTPException(409, "already looking")
    if load()["mode"] != "bios":
        raise HTTPException(409, "switch the fans to BIOS first - the test needs them to itself")
    if not headers():
        raise HTTPException(400, "this machine doesn't offer fan control to the system (no PWM fan headers found)")
    threading.Thread(target=probe, kwargs={"settle": 0.05 if DEV else 6.0}, daemon=True).start()
    return {"ok": True}


class FanSettings(BaseModel):
    mode: str = Field(pattern="^(bios|quiet|cool|full)$")
    min_user: dict[str, int] = {}


@router.put("")
def put_fans(body: FanSettings, _=Depends(require_admin)):
    cfg = load()
    if body.mode != "bios" and not any(ch.get("controls") for ch in cfg["channels"].values()):
        raise HTTPException(400, "find the fans first - no fan header was found to control a fan")
    if _probe["running"]:
        raise HTTPException(409, "wait for the fan test to finish")
    for hid, v in body.min_user.items():
        if hid in cfg["channels"]:
            if not 0 <= v <= 100:
                raise HTTPException(400, "minimum speed 0-100 %")
            cfg["channels"][hid]["min_user"] = v
    cfg["mode"] = body.mode
    save(cfg)
    _service(body.mode != "bios")
    if body.mode == "bios":
        give_back(cfg)
    return {"ok": True}


def dev_board() -> None:
    """(DEV: a pretend Nuvoton chip with three headers, so the page can be tried)"""
    base = os.path.join(HWMON, "hwmon2")
    if os.path.exists(base):
        return
    os.makedirs(base, exist_ok=True)
    files = {"name": "nct6798", "pwm1": 120, "pwm1_enable": 5, "pwm2": 90, "pwm2_enable": 5, "pwm3": 255, "pwm3_enable": 5,
             "fan1_input": 740, "fan1_label": "CPU fan", "fan2_input": 610, "fan2_label": "Drive cage", "fan3_input": 0}
    for k, v in files.items():
        _write(os.path.join(base, k), v)


if DEV:
    try:
        dev_board()
    except OSError:
        pass


if __name__ == "__main__":
    if sys.argv[1:] == ["run"]:
        run()
    elif sys.argv[1:] == ["restore"]:
        give_back()
