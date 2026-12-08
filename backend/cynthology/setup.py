"""First-run setup wizard + General settings (server name, time zone, NTP)."""
import os
import re
import socket

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from . import settings, tls
from .auth import current_user, require_admin
from .util import DEV, read_only, run

router = APIRouter(prefix="/api/setup", tags=["setup"])


def timezones() -> list[str]:
    out = read_only(["timedatectl", "list-timezones"]).split()
    if not out:
        import zoneinfo
        out = sorted(z for z in zoneinfo.available_timezones() if "/" in z or z == "UTC")
    return out


def current_timezone() -> str:
    tz = read_only(["timedatectl", "show", "-p", "Timezone", "--value"]).strip()
    if not tz:
        try:
            tz = os.path.realpath("/etc/localtime").split("zoneinfo/", 1)[1]
        except IndexError:
            tz = "UTC"
    return tz


def ntp_enabled() -> bool:
    return read_only(["timedatectl", "show", "-p", "NTP", "--value"]).strip() == "yes"


@router.get("/status")
def status(user=Depends(current_user)):
    s = settings.get_all()
    return {"setup_done": s["setup_done"], "needs_setup": user["admin"] and not s["setup_done"]}


@router.get("/general")
def general(_=Depends(require_admin)):
    return {"hostname": socket.gethostname(), "timezone": current_timezone(), "ntp": ntp_enabled(),
            "timezones": timezones(), "ips": tls.local_ips()}


class General(BaseModel):
    hostname: str
    timezone: str
    ntp: bool = True


def apply_hostname(name: str) -> bool:
    """Returns True if the name changed."""
    if not re.fullmatch(r"[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?", name):
        raise HTTPException(400, "Server name: letters, digits and '-' only, up to 63 characters")
    if name == socket.gethostname():
        return False
    run(["hostnamectl", "set-hostname", name])
    # keep 127.0.1.1 in /etc/hosts in step so sudo & friends resolve the new name
    run(["sed", "-i", rf"s/^127\.0\.1\.1\s.*/127.0.1.1\t{name}.local {name}/", "/etc/hosts"])
    run(["systemctl", "try-restart", "avahi-daemon", "smbd", "nmbd"], check=False)
    return True


@router.put("/general")
def put_general(body: General, _=Depends(require_admin)):
    if body.timezone not in timezones():
        raise HTTPException(400, "unknown time zone")
    changed = apply_hostname(body.hostname)
    run(["timedatectl", "set-timezone", body.timezone])
    run(["timedatectl", "set-ntp", "true" if body.ntp else "false"], check=False)
    # the self-signed certificate names the host, so re-issue it after a rename
    if changed and not DEV and tls.cert_info().get("kind") == "self-signed":
        tls.generate_self_signed()
        tls.restart_soon()
    return {"ok": True, "restarting": changed}


class Finish(BaseModel):
    https_redirect: bool = True


@router.post("/finish")
def finish(body: Finish, _=Depends(require_admin)):
    settings.update(setup_done=True, https_redirect=body.https_redirect)
    return {"ok": True}


# ---------- Control Panel > General > Time / Language / NTP service ----------
TIMESYNCD_CONF = os.path.join(settings.STATE_DIR, "timesyncd.conf") if DEV else "/etc/systemd/timesyncd.conf.d/cynthology.conf"
CHRONY_SOURCES = os.path.join(settings.STATE_DIR, "chrony.sources") if DEV else "/etc/chrony/sources.d/cynthology.sources"
CHRONY_SERVE = os.path.join(settings.STATE_DIR, "chrony-serve.conf") if DEV else "/etc/chrony/conf.d/cynthology-serve.conf"
HOST_RE = re.compile(r"(?=.{1,253}$)[A-Za-z0-9]([A-Za-z0-9.-]*[A-Za-z0-9])?")
LANGS = ("auto", "en", "de", "fr", "es", "nl")
PRIVATE_NETS = ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "100.64.0.0/10", "fc00::/7", "fe80::/10")


def chrony_installed() -> bool:
    import shutil
    return shutil.which("chronyd") is not None or os.path.exists("/usr/sbin/chronyd")


def ntp_server() -> str:
    return settings.get("ntp_server") or ""


def time_conf(server: str, chrony: bool) -> str:
    """Config for the chosen time server (pure; unit tested): chrony's sources file or timesyncd's drop-in."""
    if chrony:
        return f"# Managed by Cairnstone (Control Panel > General > Time)\nserver {server} iburst\n" if server else ""
    return f"# Managed by Cairnstone (Control Panel > General > Time)\n[Time]\nNTP={server}\n" if server else ""


def serve_conf() -> str:
    return "# Managed by Cairnstone (Control Panel > General > NTP service): devices on the local network may ask this NAS the time\n" + \
        "".join(f"allow {n}\n" for n in PRIVATE_NETS)


def _write_or_remove(path: str, text: str) -> None:
    if text:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        from .util import write_atomic
        write_atomic(path, text)
    elif os.path.exists(path):
        os.remove(path)


def _apply_time_server(server: str) -> None:
    chrony = chrony_installed()
    _write_or_remove(CHRONY_SOURCES if chrony else TIMESYNCD_CONF, time_conf(server, chrony))
    if DEV:
        return
    if chrony:
        run(["chronyc", "reload", "sources"], check=False)
    else:
        run(["systemctl", "try-restart", "systemd-timesyncd"], check=False)


@router.get("/time")
def get_time(_=Depends(require_admin)):
    import time as _t
    synced = read_only(["timedatectl", "show", "-p", "NTPSynchronized", "--value"]).strip() == "yes"
    return {"now": int(_t.time()), "timezone": current_timezone(), "timezones": timezones(), "ntp": ntp_enabled(),
            "synced": synced, "server": ntp_server(), "chrony": DEV or chrony_installed(),
            "serving": os.path.exists(CHRONY_SERVE), "language": settings.get("default_lang") or "auto"}


class TimeSettings(BaseModel):
    timezone: str
    ntp: bool = True
    server: str = ""                 # "" = Debian's default servers
    manual: str = ""                 # "YYYY-MM-DD HH:MM" when ntp is off


@router.put("/time")
def put_time(body: TimeSettings, _=Depends(require_admin)):
    if body.timezone not in timezones():
        raise HTTPException(400, "unknown time zone")
    server = body.server.strip()
    if server and not HOST_RE.fullmatch(server):
        raise HTTPException(400, "time server: a host name or address, e.g. time.google.com or 10.1.1.1")
    if not body.ntp and body.manual and not re.fullmatch(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}(:\d{2})?", body.manual):
        raise HTTPException(400, "date and time look like 2026-12-02 13:17")
    run(["timedatectl", "set-timezone", body.timezone])
    settings.update(ntp_server=server)
    _apply_time_server(server)
    run(["timedatectl", "set-ntp", "true" if body.ntp else "false"], check=False)
    if not body.ntp and body.manual and not DEV:
        run(["timedatectl", "set-time", body.manual if body.manual.count(":") == 2 else body.manual + ":00"])
    return {"ok": True}


@router.post("/time/sync")
def sync_now(_=Depends(require_admin)):
    if not DEV:
        if chrony_installed():
            run(["chronyc", "makestep"], check=False)
        else:
            run(["systemctl", "restart", "systemd-timesyncd"], check=False)
    return {"ok": True}


class NtpService(BaseModel):
    enabled: bool


@router.put("/ntp-service")
def put_ntp_service(body: NtpService, _=Depends(require_admin)):
    """Let cameras, switches and PCs on the local network take their time from the NAS (chrony; it replaces
    systemd-timesyncd, so it is installed the first time this is switched on)."""
    if body.enabled and not DEV and not chrony_installed():
        r = run(["apt-get", "install", "-y", "-q", "--no-install-recommends", "chrony"], check=False)
        if not chrony_installed():
            raise HTTPException(500, "installing chrony failed: " + str(r)[-300:])
        _apply_time_server(ntp_server())       # (the chosen server moves to chrony's config)
    _write_or_remove(CHRONY_SERVE, serve_conf() if body.enabled else "")
    if not DEV:
        run(["systemctl", "restart", "chrony"], check=False)
    return {"ok": True, "serving": body.enabled}


class Language(BaseModel):
    default: str


@router.put("/language")
def put_language(body: Language, _=Depends(require_admin)):
    if body.default not in LANGS:
        raise HTTPException(400, "unknown language")
    settings.update(default_lang=body.default)
    return {"ok": True}
