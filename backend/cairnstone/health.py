"""Health monitoring + email notifications.

`python3 -m cairnstone.health` runs every 10 minutes (cairnstone-health.timer). It collects the
current problems, compares them with the previous run and emails only what changed
(new problem / problem resolved), so a degraded array doesn't send a mail every 10 minutes.
"""
import json
import os
import subprocess
import smtplib
import socket
import ssl
import time
from email.message import EmailMessage

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from . import storage, tls
from .auth import current_user, require_admin
from .util import DEV, STATE_DIR, write_json

router = APIRouter(prefix="/api/health", tags=["health"])
SMTP_FILE = os.path.join(STATE_DIR, "smtp.json")
STATE_FILE = os.path.join(STATE_DIR, "health-state.json")
LOG_FILE = os.path.join(STATE_DIR, "alerts.json")
FULL_PCT = 90


# ---------- checks ----------

ASLEEP: set[str] = set()      # drives that were spun down during the last collect()
UNAVAILABLE: set[tuple[int, str]] = set()     # (pool id, volume name) not mounted during the last collect()
FULL_CRIT_PCT = 97


def _mount_options(mount: str, table: str = "/proc/mounts") -> list[str]:
    """The options of what is mounted on `mount` now (the last line for it is the one in use)."""
    opts: list[str] = []
    try:
        with open(table) as f:
            for ln in f:
                parts = ln.split()
                if len(parts) > 3 and parts[1] == mount:
                    opts = parts[3].split(",")
    except OSError:
        pass
    return opts


def collect() -> dict[str, dict]:
    """key -> {level: 'critical'|'warning', title, detail}. Keys are stable so changes can be detected."""
    issues = {}
    try:
        with open(STATE_FILE) as f:
            prev = json.load(f)                  # (the issues of the last check)
    except (OSError, ValueError):
        prev = {}
    ASLEEP.clear()
    UNAVAILABLE.clear()
    if not DEV and os.path.exists("/usr/lib/cairnstone/md-tune"):   # (a rebuild that just started gets its minimum speed)
        for md in os.listdir("/sys/block"):
            if md.startswith("md"):
                subprocess.run(["/usr/lib/cairnstone/md-tune", md], capture_output=True)
    for p in storage.pools():
        if storage.guard_mountpoint(p["mount"]) == "not-empty":
            issues[f"pool-{p['id']}-hidden-files"] = {
                "level": "warning", "title": f"Files are hidden under {p['label']}",
                "detail": f"Something saved files into {p['mount']} on the system disk while {p['label']} was not "
                          "mounted; they are hidden underneath it now and use space on the system disk. Ask for help "
                          "moving them onto the pool (they can be reached by unmounting it briefly)."}
        if p["status"] == "not available":
            UNAVAILABLE.add((p["id"], p.get("name") or p["mount"]))    # (the name forecast.py keys its alerts by)
            issues[f"pool-{p['id']}-unavailable"] = {
                "level": "critical", "title": f"{p['label']} is not available",
                "detail": f"{p['label']} ({p['mount']}) did not start or is not mounted - its shared folders, backups "
                          "and apps can't reach their data. Nothing on it has been changed. Open Storage Manager; if "
                          "drives are missing, check their cables and power, then restart the NAS."}
            continue
        if p["status"] == "SSD cache degraded":
            issues[f"pool-{p['id']}-cache-degraded"] = {
                "level": "warning", "title": f"The SSD cache of {p['label']} is degraded",
                "detail": f"An SSD of {p['label']}'s cache has failed or is missing. Replace it in Storage Manager."}
        if not DEV and "ro" in _mount_options(p["mount"]):
            issues[f"pool-{p['id']}-readonly"] = {
                "level": "critical", "title": f"{p['label']} has become read-only",
                "detail": f"The file system on {p['label']} switched itself to read-only, which it does after a serious "
                          "error (a failing drive, or no room left for its own records). Nothing can be saved there. "
                          "Look at Storage Manager and Log Center, and don't restart before you have a backup."}
        if p["status"] == "degraded":
            issues[f"pool-{p['id']}-degraded"] = {
                "level": "critical", "title": f"{p['label']} is degraded",
                "detail": f"A drive in {p['label']} ({p['mount']}) has failed or is missing. Data is still "
                          f"available but no longer protected. Replace the drive and use Storage Manager → Repair"
                          f" (tip: a hot spare would have started the rebuild automatically)."}
        elif p["status"].startswith("rebuilding"):
            issues[f"pool-{p['id']}-rebuilding"] = {
                "level": "warning", "title": f"{p['label']} is rebuilding",
                "detail": f"{p['label']} is {p['status']}. Avoid powering off until it completes."}
        if p.get("failed") and p["status"] == "healthy":
            issues[f"pool-{p['id']}-failed-replaced"] = {
                "level": "warning", "title": f"Hot spare took over in {p['label']}",
                "detail": f"Drive(s) {', '.join(p['failed'])} failed and the hot spare rebuilt the pool - it is protected "
                          f"again. Replace the failed drive and add the new one as hot spare (Storage Manager)."}
        if p.get("total") and p["used"] / p["total"] * 100 >= FULL_PCT:
            pct = round(p["used"] / p["total"] * 100)
            issues[f"pool-{p['id']}-full"] = {
                "level": "warning", "title": f"{p['label']} is {pct}% full",
                "detail": f"Only {storage_fmt(p['total'] - p['used'])} left on {p['label']}."}
            if pct >= FULL_CRIT_PCT:
                issues[f"pool-{p['id']}-almost-full"] = {
                    "level": "critical", "title": f"{p['label']} is almost full ({pct}%)",
                    "detail": f"Only {storage_fmt(p['total'] - p['used'])} left on {p['label']}. When it is full, saving "
                              "fails, snapshots and backups stop, and Btrfs may switch to read-only. Free up space now."}
    for d in storage.list_disks():
        if not d.get("system") and not d.get("in_use"):     # (the system drive counts too: it holds the OS)
            continue
        try:
            s = storage.smart(d["name"], let_sleep=True)     # (never wake a hibernating drive)
        except Exception:
            continue
        if s.get("asleep"):
            ASLEEP.add(d.get("serial") or d["name"])
            continue
        try:
            from . import forecast                 # (the daily trend of the warning-sign counters)
            fdb = forecast.connect()
            try:
                forecast.record_drive(fdb, d, s.get("counters") or {})
            finally:
                fdb.close()
        except Exception:  # noqa: BLE001
            pass
        from . import myhw
        dn = f"System drive {myhw.where(d['name'], d.get('port'))}" if d.get("system") else f"Drive {myhw.where(d['name'], d.get('port'))}"
        pin = myhw.hint(d.get("port"))
        if s.get("supported") and s.get("passed") is False:
            issues[f"disk-{d.get('serial') or d['name']}-smart"] = {
                "level": "critical", "title": f"{dn} is failing (SMART)", "drive": d["name"],
                "detail": f"{d['model']} (serial {d.get('serial')}) reports a SMART failure. Back up and replace it soon.{pin}"}
        elif s.get("supported") and s.get("last_test") and s["last_test"].get("passed") is False:
            issues[f"disk-{d.get('serial') or d['name']}-selftest"] = {
                "level": "critical", "title": f"{dn} failed its self-test", "drive": d["name"],
                "detail": f"{d['model']} (serial {d.get('serial')}): {s['last_test'].get('type')} self-test: "
                          f"{s['last_test'].get('result')}. Back up and replace it soon.{pin}"}
        temp, nvme = s.get("temperature"), d["name"].startswith("nvme")
        warn_t, crit_t = (70, 80) if nvme else (55, 63)          # (hard drives age fast above ~55 C)
        if f"disk-{d.get('serial') or d['name']}-hot" in prev:
            warn_t -= 3                          # (cleared only 3 degrees below: no alert ping-pong at the threshold)
        if isinstance(temp, (int, float)) and temp >= warn_t:
            issues[f"disk-{d.get('serial') or d['name']}-hot"] = {
                "level": "critical" if temp >= crit_t else "warning", "title": f"{dn} is running hot ({temp} °C)", "drive": d["name"],
                "detail": f"{d['model']} (serial {d.get('serial')}) is at {temp} °C. Check the fans, the air flow and the "
                          "room temperature: heat shortens a drive's life and can cause errors."}
        if s.get("supported") and (s.get("reallocated") or 0) > 0 and f"disk-{d.get('serial') or d['name']}-smart" not in issues \
                and f"disk-{d.get('serial') or d['name']}-selftest" not in issues:
            issues[f"disk-{d.get('serial') or d['name']}-realloc"] = {
                "level": "warning", "title": f"{dn} has reallocated sectors", "drive": d["name"],
                "detail": f"{d['model']} (serial {d.get('serial')}): {s['reallocated']} reallocated sectors. Keep an eye on it.{pin}"}
    try:
        from . import ups
        issues.update(ups.health_issues())
    except Exception:
        pass
    try:
        from . import repl                       # (this NAS keeps replicas of another one: is it still there?)
        issues.update(repl.health_issues())
    except Exception:
        pass
    issues.update(system_disk_issues())
    try:
        from . import backup                     # (scheduled backups that haven't succeeded for too long)
        issues.update(backup.health_issues())
    except Exception:  # noqa: BLE001
        pass
    try:
        from . import forecast                   # (volumes filling up, drives getting worse)
        issues.update(forecast.health_issues())
        from . import buddy                      # (buddy backup: over the promised space, or gone quiet)
        issues.update(buddy.health_issues())
        from . import vault                      # (new addresses: re-issue the vault's server certificate)
        vault.refresh_cert()
    except Exception:
        pass
    try:
        from . import fans                       # (fan control switched on: running, and every fan turning)
        issues.update(fans.health_issues())
    except Exception:
        pass
    try:
        from . import crashcheck                 # (crashes that point at the hardware - usually memory)
        issues.update(crashcheck.issues())
    except Exception:
        pass
    try:
        from . import netfallback                # (a swapped network card: on a temporary port)
        issues.update(netfallback.health_issues())
    except Exception:
        pass
    issues.update(failed_services())
    try:
        from . import diskerrors                 # (Btrfs error counters, scrub results, kernel I/O errors)
        issues.update(diskerrors.health_issues())
    except Exception:  # noqa: BLE001
        pass
    try:
        from .notify import _outbox
        waiting = _outbox()
        if waiting:
            issues["alerts-unsent"] = {
                "level": "warning", "title": "Alerts can't be sent",
                "detail": f"{len(waiting)} alert(s) since {time.strftime('%Y-%m-%d %H:%M', time.localtime(waiting[0]['time']))} "
                          "reached nobody - email and push failed (see Log Center). They are sent as soon as one works. "
                          "Check Control Panel > Notifications."}
    except Exception:  # noqa: BLE001
        pass
    try:
        c = tls.cert_info()
    except Exception:  # noqa: BLE001
        c = {}
    if c.get("present") and c.get("kind") == "uploaded" and c.get("days_left", 999) < 14:
        issues["cert-expiry"] = {"level": "warning", "title": "HTTPS certificate expires soon",
                                 "detail": f"The certificate expires on {c['expires']}. Upload a renewed one in Control Panel → Security."}
    return issues


SYS_WARN_PCT, SYS_WARN_BYTES = 10, 2 << 30          # warn below 10% or 2 GB free on the boot disk,
SYS_CRIT_PCT, SYS_CRIT_BYTES = 3, 512 << 20         # critical below 3% or 512 MB (services start failing)


WATCHED_UNITS = ("cairnstone*", "smbd.service", "nmbd.service", "nfs-server.service", "docker.service",
                 "ssh.service", "avahi-daemon.service")


def failed_services(out: str | None = None) -> dict:
    """Services that crashed or whose last scheduled run failed (a backup or scrub timer job, file sharing...)."""
    if out is None:
        if DEV:
            return {}
        try:
            out = subprocess.run(["systemctl", "list-units", "--failed", "--plain", "--no-legend", "--no-pager",
                                  *WATCHED_UNITS], capture_output=True, text=True, timeout=20).stdout
        except (OSError, subprocess.SubprocessError):
            return {}
    issues = {}
    for line in out.splitlines():
        unit = line.split()[0] if line.split() else ""
        if not unit or unit.startswith("●"):
            unit = line.split()[1] if len(line.split()) > 1 else ""
        if not unit:
            continue
        name = unit.rsplit(".", 1)[0]
        issues[f"service-{name}-failed"] = {
            "level": "warning", "title": f"Service {name} failed",
            "detail": f"The system service {unit} stopped with an error. Log Center and 'journalctl -u {unit}' show why; "
                      "restarting the NAS or the related app usually brings it back."}
    return issues


def _docker_on_system_disk() -> bool:
    try:
        root = json.load(open("/etc/docker/daemon.json")).get("data-root") or "/var/lib/docker"
    except (OSError, ValueError, AttributeError):
        root = "/var/lib/docker"
    try:
        return os.path.isdir(root) and os.stat(root).st_dev == os.stat("/").st_dev
    except OSError:
        return False


def system_disk_issues(path: str = "/") -> dict:
    """The boot disk holds Debian, the settings and - unless moved - Docker. When it runs full, databases,
    the antivirus and updates stop working, so say so early."""
    try:
        st = os.statvfs(path)
    except OSError:
        return {}
    total, free = st.f_blocks * st.f_frsize, st.f_bavail * st.f_frsize
    if not total:
        return {}
    pct = free / total * 100
    if pct >= SYS_WARN_PCT and free >= SYS_WARN_BYTES:
        return {}
    crit = pct < SYS_CRIT_PCT or free < SYS_CRIT_BYTES
    tip = (" Docker keeps its images and container data on it: Container Manager > Settings can move them to a storage pool."
           if _docker_on_system_disk() else "")
    return {"system-disk-full": {
        "level": "critical" if crit else "warning",
        "title": f"The system disk is {round(100 - pct)}% full",
        "detail": f"Only {storage_fmt(free)} left on the boot disk (Debian, settings, logs). When it is full, databases, "
                  f"the antivirus and updates stop working.{tip}"}}


def free_system_disk() -> None:
    """Run by the health timer when the boot disk is getting full: drop what is safe to drop - downloaded
    Debian packages and the journal beyond 200 MB."""
    import subprocess
    subprocess.run(["apt-get", "clean"], capture_output=True, timeout=120)
    subprocess.run(["journalctl", "--vacuum-size=200M"], capture_output=True, timeout=120)


def storage_fmt(b: int) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB", "PB"):
        if b < 1000:
            return f"{b:.0f} {unit}"
        b /= 1000
    return f"{b:.0f} EB"


# ---------- email ----------

def load_smtp() -> dict:
    try:
        with open(SMTP_FILE) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def send_mail(subject: str, body: str, cfg: dict | None = None) -> None:
    cfg = cfg or load_smtp()
    if not cfg.get("host") or not cfg.get("to"):
        raise RuntimeError("email notifications are not set up")
    msg = EmailMessage()
    msg["Subject"] = f"[{socket.gethostname()}] {subject}"
    msg["From"] = cfg.get("sender") or cfg.get("username") or f"cynthology@{socket.gethostname()}"
    msg["To"] = cfg["to"]
    msg.set_content(body + f"\n\n-- \nCairnstone on {socket.gethostname()}\n")
    port = int(cfg.get("port") or 587)
    ctx = ssl.create_default_context()
    if cfg.get("security") == "ssl":
        server = smtplib.SMTP_SSL(cfg["host"], port, context=ctx, timeout=20)
    else:
        server = smtplib.SMTP(cfg["host"], port, timeout=20)
        if cfg.get("security", "starttls") == "starttls":
            server.starttls(context=ctx)
    with server:
        if cfg.get("username"):
            server.login(cfg["username"], cfg.get("password", ""))
        server.send_message(msg)


def _log(entries: list[dict]) -> None:
    try:
        with open(LOG_FILE) as f:
            log = json.load(f)
    except (OSError, ValueError):
        log = []
    log = (entries + log)[:200]
    write_json(LOG_FILE, log)


def run_check() -> list[dict]:
    """One monitoring pass: detect changes, log them, email them."""
    # power events are alerted instantly by the UPS hook (ups.py); don't repeat them here
    now = {k: v for k, v in collect().items() if k not in ("ups-onbatt", "ups-lowbatt")}
    try:
        with open(STATE_FILE) as f:
            before = json.load(f)
    except (OSError, ValueError):
        before = {}
    changes = []
    for k, v in now.items():
        if k not in before:
            changes.append({**v, "key": k, "event": "new", "time": int(time.time())})
    for k, v in before.items():
        if k not in now and any(k.startswith(f"disk-{s}-") for s in ASLEEP):
            now[k] = v               # asleep: not checked this time - keep what we knew
            continue
        if k not in now and any(k.startswith((f"pool-{i}-", f"forecast-{n}-")) for i, n in UNAVAILABLE):
            now[k] = v               # pool not there: its fullness etc. are unknown, not resolved
            continue
        if k not in now:
            changes.append({**v, "key": k, "event": "resolved", "level": "info",
                            "title": f"Resolved: {v['title']}", "time": int(time.time())})
    from . import notify as notify_mod
    notify_mod.retry_unsent()                 # (alerts that couldn't be sent before: now, if a channel works)
    try:
        write_json(STATE_FILE, now)
    except OSError as e:                      # (system disk full: the alerts must still go out)
        print("health state:", e)
    if changes:
        try:
            _log(changes)
        except OSError as e:
            print("alert log:", e)
        order = {"info": 0, "warning": 1, "critical": 2}
        worst = max((c["level"] for c in changes), key=lambda lv: order.get(lv, 1))
        subject = changes[0]["title"] if len(changes) == 1 else f"{len(changes)} health changes ({worst})"
        body = "\n\n".join(f"{'⚠' if c['level'] != 'info' else '✓'} {c['title']}\n{c.get('detail', '')}" for c in changes)
        from .notify import notify
        notify(worst, subject, body, event="health", log=False)    # email + phone (mail/push trouble never breaks monitoring)
    return changes


# ---------- API ----------

@router.get("")
def health(_=Depends(current_user)):
    issues = collect()
    worst = "critical" if any(i["level"] == "critical" for i in issues.values()) else \
            "warning" if issues else "healthy"
    return {"status": worst, "issues": list(issues.values())}


@router.get("/alerts")
def alerts(_=Depends(require_admin)):
    try:
        with open(LOG_FILE) as f:
            return json.load(f)
    except (OSError, ValueError):
        return []


class Smtp(BaseModel):
    enabled: bool = True
    host: str = ""
    port: int = 587
    security: str = "starttls"     # starttls | ssl | none
    username: str = ""
    password: str | None = None    # None = keep the stored password
    sender: str = ""
    to: str = ""


@router.get("/smtp")
def get_smtp(_=Depends(require_admin)):
    cfg = load_smtp()
    cfg.pop("password", None)
    return {**Smtp(password=None).model_dump(exclude={"password"}), **cfg, "has_password": bool(load_smtp().get("password"))}


@router.put("/smtp")
def put_smtp(body: Smtp, _=Depends(require_admin)):
    if body.security not in ("starttls", "ssl", "none"):
        raise HTTPException(400, "security must be starttls, ssl or none")
    cfg = body.model_dump()
    if body.password is None:
        cfg["password"] = load_smtp().get("password", "")
    fd = os.open(SMTP_FILE + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(cfg, f)
    os.replace(SMTP_FILE + ".tmp", SMTP_FILE)
    return {"ok": True}


@router.post("/smtp/test")
def test_smtp(_=Depends(require_admin)):
    if DEV:
        return {"ok": True, "note": "dev mode: not sent"}
    try:
        send_mail("Test message", "Email notifications from your Cairnstone NAS are working.")
    except Exception as e:
        raise HTTPException(400, f"sending failed: {e}")
    return {"ok": True}


if __name__ == "__main__":
    if system_disk_issues():
        try:
            free_system_disk()
        except Exception as e:
            print("free system disk:", e)
    for c in run_check():
        print(c["event"], c["title"])
    try:
        from .digest import maybe_send
        maybe_send()                       # (daily/weekly status report, Control Panel > Notifications)
    except Exception as e:
        print("digest:", e)
    try:
        from .advisor import daily
        daily()
    except Exception as e:  # (never let the advisor break health monitoring)
        print("advisor:", e)
