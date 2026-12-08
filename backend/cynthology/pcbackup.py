"""Active Backup for PCs: Windows, Mac and Linux computers back themselves up to the NAS.

Built on the Backup Vault (vault.py: restic's REST server, HTTPS with the NAS certificate, private
repositories, append-only): each computer gets a vault account "pc-<device>" and a restic repository
<vault>/pc-<device>/backup. The computer can only ADD backups - it can't delete or change old ones, so
ransomware on it can't take its backups with it. The NAS holds the repository password: it shows the
versions, restores files into a shared folder, and removes old versions by the retention rules.

On the computer: a setup script made for it (Windows PowerShell, macOS, Linux) installs restic - which
the NAS downloads once from restic's GitHub releases, checks against the published SHA-256 sums (signed with restic's release key) and
hands out on your network - and a daily job (Windows: a scheduled task as SYSTEM using volume shadow
copies, so open files are backed up too; macOS: launchd; Linux: systemd timer).
"""
import bz2
import hashlib
import io
import json
import os
import re
import secrets
import shutil
import subprocess
import time
import urllib.request
import zipfile

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, PlainTextResponse
from pydantic import BaseModel, Field

from . import vault
from .auth import require_admin
from .util import DEV, run, STATE_DIR, write_json

router = APIRouter(prefix="/api/pcbackup", tags=["pcbackup"])
public = APIRouter(tags=["pcbackup"])
DIR = os.path.join(STATE_DIR, "pcbackup")
DEVICES = os.path.join(DIR, "devices.json")
AGENT = os.path.join(DIR, "agent")
DEVICE_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,24}")
PLATFORMS = {"windows-amd64": ("windows_amd64.zip", "restic.exe"), "darwin-arm64": ("darwin_arm64.bz2", "restic"),
             "darwin-amd64": ("darwin_amd64.bz2", "restic"), "linux-amd64": ("linux_amd64.bz2", "restic"),
             "linux-arm64": ("linux_arm64.bz2", "restic")}
AGENT_PATHS = {f"/api/pcbackup/agent/{p}" for p in ("windows-amd64", "darwin-arm64", "darwin-amd64", "linux-amd64", "linux-arm64")}
DEFAULT_PATHS = {"windows": ["C:\\Users"], "mac": ["/Users"], "linux": ["/home", "/etc"]}
EXCLUDES = {
    "windows": ["*\\AppData\\Local\\Temp", "*\\AppData\\Local\\Microsoft\\Windows\\INetCache", "*\\AppData\\Local\\*\\Cache",
                "*\\AppData\\Local\\*\\Code Cache", "*\\AppData\\Local\\Packages\\*\\TempState", "*.tmp", "$Recycle.Bin",
                "*\\OneDrive\\.849C9593-D756-4E56-8D6E-42412F2A707B"],
    "mac": ["*/Library/Caches", "*/.Trash", "*/Library/Containers/*/Data/Library/Caches", "*.tmp"],
    "linux": ["*/.cache", "*/.local/share/Trash", "*.tmp"],
}
RETENTION_DEFAULT = {"daily": 7, "weekly": 4, "monthly": 12, "yearly": 3}
OVERDUE_DAYS = 3


# ---------- state ----------

def _load() -> dict:
    try:
        d = json.load(open(DEVICES))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(d: dict) -> None:
    os.makedirs(DIR, mode=0o700, exist_ok=True)
    fd = os.open(DEVICES + ".new", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(d, f, indent=1)
    os.replace(DEVICES + ".new", DEVICES)


def devices() -> dict:
    return _load().get("devices", {})


def retention() -> dict:
    return {**RETENTION_DEFAULT, **_load().get("retention", {})}


def _repo(name: str) -> str | None:
    base = vault.data_dir(vault.load())
    return os.path.join(base, f"pc-{name}", "backup") if base else None


def restic(name: str, *args: str, timeout: int = 600, json_out: bool = False) -> subprocess.CompletedProcess:
    """restic on the repository itself (on disk - not through the append-only server)."""
    dev = devices().get(name)
    repo = _repo(name)
    if not dev or not repo:
        raise HTTPException(404, "no such computer")
    env = {**os.environ, "RESTIC_REPOSITORY": repo, "RESTIC_PASSWORD": dev["repo_password"], "RESTIC_CACHE_DIR": os.path.join(DIR, "cache")}
    return subprocess.run(["restic", *(["--json"] if json_out else []), *args], env=env, capture_output=True, text=True, timeout=timeout)


def _give_back(name: str) -> None:
    """Files restic (as root) made in the repository go back to the vault service's account."""
    repo = _repo(name)
    if repo and not DEV:
        run(["chown", "-R", f"{vault.SVC_USER}:{vault.SVC_USER}", os.path.dirname(repo)], check=False)


# ---------- the restic program for the computers ----------
RESTIC_KEY = "/usr/share/cynthology/restic-release.gpg"
RESTIC_FPR = "CF8F18F2844575973F79D4E191A6868BD3F7A907"     # (restic's release signing key - Alexander Neumann)


def _verify_signature(sums: bytes, sig: bytes) -> None:
    """SHA256SUMS must be signed by restic's release key (shipped with Cairnstone): checksums from the same
    download alone don't help if the download itself was tampered with."""
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        a, b = os.path.join(d, "SHA256SUMS"), os.path.join(d, "SHA256SUMS.asc")
        with open(a, "wb") as f:
            f.write(sums)
        with open(b, "wb") as f:
            f.write(sig)
        r = subprocess.run(["gpgv", "--status-fd", "1", "--keyring", RESTIC_KEY, b, a], capture_output=True, text=True, timeout=60)
    valid = [ln.split()[2] for ln in r.stdout.splitlines() if ln.startswith("[GNUPG:] VALIDSIG ")]
    if r.returncode != 0 or RESTIC_FPR not in valid:
        raise HTTPException(502, "restic's checksum list isn't signed by restic's release key - not used")


def agent_info() -> dict:
    try:
        return json.load(open(os.path.join(AGENT, "agent.json")))
    except (OSError, ValueError):
        return {}


def fetch_agent() -> dict:
    """Download restic's latest release for all platforms from GitHub, check each file against the release's
    SHA256SUMS, unpack. Kept on the NAS so computers get it from your network."""
    if DEV:
        return {"version": "0.18.1", "files": {p: {"sha256": "0" * 64} for p in PLATFORMS}}
    ua = {"User-Agent": "Cairnstone-PCBackup"}
    try:      # (the releases page's redirect names the newest version - no GitHub API, so no rate limit)
        with urllib.request.urlopen(urllib.request.Request("https://github.com/restic/restic/releases/latest", headers=ua, method="HEAD"), timeout=30) as r:
            tag = r.geturl().rstrip("/").rsplit("/", 1)[-1]
    except OSError as e:
        raise HTTPException(502, f"couldn't reach GitHub to get restic: {e}")
    ver = tag.lstrip("v")
    if not re.fullmatch(r"\d+\.\d+\.\d+", ver):
        raise HTTPException(502, "unexpected restic release name")
    base = f"https://github.com/restic/restic/releases/download/v{ver}/"

    def get(fn: str) -> bytes:
        try:
            with urllib.request.urlopen(urllib.request.Request(base + fn, headers=ua), timeout=300) as r:
                return r.read()
        except OSError as e:
            raise HTTPException(502, f"couldn't download {fn} from GitHub: {e}")
    raw = get("SHA256SUMS")
    _verify_signature(raw, get("SHA256SUMS.asc"))
    sums = {}
    for ln in raw.decode().splitlines():
        h, _, fn = ln.partition("  ")
        sums[fn.strip()] = h.strip()
    os.makedirs(AGENT, mode=0o755, exist_ok=True)
    files = {}
    for plat, (suffix, binname) in PLATFORMS.items():
        fn = f"restic_{ver}_{suffix}"
        data = get(fn)
        if hashlib.sha256(data).hexdigest() != sums.get(fn):
            raise HTTPException(502, f"{fn}: checksum doesn't match restic's published SHA256SUMS - not used")
        if suffix.endswith(".zip"):
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                exe = next(n for n in z.namelist() if n.endswith(".exe"))
                binary = z.read(exe)
        else:
            binary = bz2.decompress(data)
        out = os.path.join(AGENT, f"restic-{plat}" + (".exe" if binname.endswith(".exe") else ""))
        with open(out + ".new", "wb") as f:
            f.write(binary)
        os.chmod(out + ".new", 0o755)
        os.replace(out + ".new", out)
        files[plat] = {"file": os.path.basename(out), "sha256": hashlib.sha256(binary).hexdigest()}
    info = {"version": ver, "files": files, "fetched": int(time.time())}
    write_json(os.path.join(AGENT, "agent.json.new"), info, indent=1)
    os.replace(os.path.join(AGENT, "agent.json.new"), os.path.join(AGENT, "agent.json"))
    return info


@public.get("/api/pcbackup/agent/{plat}")
def agent_download(plat: str):
    """restic for the computers (public: it's restic's own published program; the setup script checks its hash)."""
    info = agent_info().get("files", {}).get(plat)
    if not info:
        raise HTTPException(404, "not available - open Active Backup on the NAS first")
    return FileResponse(os.path.join(AGENT, info["file"]), media_type="application/octet-stream", filename=info["file"])


# ---------- setup scripts (pure; unit tested) ----------

def _ps_str(s: str) -> str:
    return "'" + s.replace("'", "''") + "'"


def _sh_str(s: str) -> str:
    return "'" + s.replace("'", "'\\''") + "'"


def render_script(os_: str, dev: dict, host: str, port: int, cert_pem: str, agent: dict, ui_port: int = 5000) -> str:
    """The setup script for one computer. It carries that computer's credentials: run it there, then delete it."""
    name, acct = dev["name"], f"pc-{dev['name']}"
    repo = f"rest:https://{acct}:{dev['rest_password']}@{host}:{port}/{acct}/backup/"
    paths, excludes = dev["paths"], EXCLUDES[os_]
    hh, mm = dev.get("time", "12:30").split(":")
    if os_ == "windows":
        a = agent["files"]["windows-amd64"]
        return "\r\n".join([
            "# Cairnstone Active Backup - setup for this Windows computer (" + name + ").",
            "# Run in PowerShell as Administrator:  powershell -ExecutionPolicy Bypass -File <this file>",
            "# It contains this computer's backup credentials: delete it afterwards.",
            "$ErrorActionPreference = 'Stop'",
            "$Dir = Join-Path $env:ProgramData 'Cynthology Backup'",
            "New-Item -ItemType Directory -Force $Dir | Out-Null",
            "icacls $Dir /inheritance:r /grant:r '*S-1-5-18:(OI)(CI)F' '*S-1-5-32-544:(OI)(CI)F' | Out-Null   # (SYSTEM and Administrators only)",
            "$Exe = Join-Path $Dir 'restic.exe'",
            f"Invoke-WebRequest -UseBasicParsing {_ps_str(f'http://{host}:{ui_port}/api/pcbackup/agent/windows-amd64')} -OutFile $Exe",
            f"if ((Get-FileHash $Exe -Algorithm SHA256).Hash -ne {_ps_str(a['sha256'].upper())}) {{ Remove-Item $Exe; throw 'The downloaded restic is damaged - not installed.' }}",
            *(["Set-Content -Encoding ascii (Join-Path $Dir 'nas.pem') @'", cert_pem.strip(), "'@"] if cert_pem else []),
            f"Set-Content -Encoding ascii -NoNewline (Join-Path $Dir 'password.txt') {_ps_str(dev['repo_password'])}",
            f"Set-Content -Encoding ascii -NoNewline (Join-Path $Dir 'repository.txt') {_ps_str(repo)}",
            "Set-Content -Encoding ascii (Join-Path $Dir 'excludes.txt') @'", *excludes, "'@",
            "Set-Content -Encoding utf8 (Join-Path $Dir 'run.ps1') @'",
            "$D = $PSScriptRoot",
            "$env:RESTIC_REPOSITORY_FILE = Join-Path $D 'repository.txt'",
            "$env:RESTIC_PASSWORD_FILE = Join-Path $D 'password.txt'",
            "$env:RESTIC_CACHE_DIR = Join-Path $D 'cache'",
            "& (Join-Path $D 'restic.exe') backup --use-fs-snapshot " + ("--cacert (Join-Path $D 'nas.pem') " if cert_pem else "")
            + f"--host {_ps_str(name)} --tag cynthology "
            + "--exclude-caches --iexclude-file (Join-Path $D 'excludes.txt') " + " ".join(_ps_str(p) for p in paths)
            + " *>> (Join-Path $D 'backup.log')",
            "'@",
            "$Action = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument ('-NoProfile -ExecutionPolicy Bypass -File \"' + (Join-Path $Dir 'run.ps1') + '\"')",
            f"$Trigger = New-ScheduledTaskTrigger -Daily -At {_ps_str(f'{hh}:{mm}')}",
            "$Principal = New-ScheduledTaskPrincipal -UserId 'NT AUTHORITY\\SYSTEM' -LogonType ServiceAccount -RunLevel Highest",
            "$Settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Hours 23)",
            "Register-ScheduledTask -TaskName 'Cynthology Backup' -Action $Action -Trigger $Trigger -Principal $Principal -Settings $Settings -Force | Out-Null",
            "Start-ScheduledTask -TaskName 'Cynthology Backup'",
            "Write-Host 'Cairnstone Backup is set up: the first backup is running now, then every day. Log:' (Join-Path $Dir 'backup.log')",
            ""])
    plat = agent["files"]
    dirn = "/Library/Application Support/Cynthology Backup" if os_ == "mac" else "/opt/cynthology-backup"   # (names on the computer itself stay as older setups made them)
    lines = [
        "#!/bin/sh",
        f"# Cairnstone Active Backup - setup for this {'Mac' if os_ == 'mac' else 'Linux computer'} ({name}).",
        "# Run as root:  sudo sh <this file>      It contains this computer's backup credentials: delete it afterwards.",
        "set -eu",
        f"D={_sh_str(dirn)}",
        'mkdir -p "$D" && chmod 700 "$D"',
        'arch=$(uname -m); case "$arch" in arm64|aarch64) A=arm64 ;; *) A=amd64 ;; esac',
        f"P={'darwin' if os_ == 'mac' else 'linux'}-$A",
        "case $P in " + " ".join(f"{k}) SUM={v['sha256']} ;;" for k, v in plat.items() if k.startswith(("darwin", "linux"))) + " esac",
        f'curl -fsSL -o "$D/restic" "http://{host}:{ui_port}/api/pcbackup/agent/$P"',
        'echo "$SUM  $D/restic" | shasum -a 256 -c - >/dev/null 2>&1 || echo "$SUM  $D/restic" | sha256sum -c - >/dev/null || '
        '{ rm -f "$D/restic"; echo "The downloaded restic is damaged - not installed." >&2; exit 1; }',
        'chmod 755 "$D/restic"',
        *(["cat > \"$D/nas.pem\" <<'PEM'", cert_pem.strip(), "PEM"] if cert_pem else []),
        f'printf %s {_sh_str(dev["repo_password"])} > "$D/password.txt"',
        f'printf %s {_sh_str(repo)} > "$D/repository.txt"',
        "cat > \"$D/excludes.txt\" <<'EXC'", *excludes, "EXC",
        "cat > \"$D/run.sh\" <<'RUN'", "#!/bin/sh",
        f"D={_sh_str(dirn)}",
        'export RESTIC_REPOSITORY_FILE="$D/repository.txt" RESTIC_PASSWORD_FILE="$D/password.txt" RESTIC_CACHE_DIR="$D/cache"',
        'exec "$D/restic" backup ' + ('--cacert "$D/nas.pem" ' if cert_pem else "") + f'--host {_sh_str(name)} --tag cynthology --exclude-caches '
        f'--iexclude-file "$D/excludes.txt" ' + " ".join(_sh_str(p) for p in paths) + ' >> "$D/backup.log" 2>&1',
        "RUN",
        'chmod 700 "$D/run.sh"; chmod 600 "$D/password.txt" "$D/repository.txt"']
    if os_ == "mac":
        lines += [
            "cat > /Library/LaunchDaemons/org.cynthology.backup.plist <<PLIST",
            '<?xml version="1.0" encoding="UTF-8"?>',
            '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">',
            '<plist version="1.0"><dict><key>Label</key><string>org.cynthology.backup</string>',
            '<key>ProgramArguments</key><array><string>/bin/sh</string><string>$D/run.sh</string></array>',
            f"<key>StartCalendarInterval</key><dict><key>Hour</key><integer>{int(hh)}</integer><key>Minute</key><integer>{int(mm)}</integer></dict>",
            "</dict></plist>", "PLIST",
            "launchctl bootout system/org.cynthology.backup 2>/dev/null || true",
            "launchctl bootstrap system /Library/LaunchDaemons/org.cynthology.backup.plist",
            "launchctl kickstart system/org.cynthology.backup",
            'echo "Set up. Give restic Full Disk Access (System Settings > Privacy & Security > Full Disk Access > +, then'
            ' press Cmd+Shift+G and type $D/restic) so it can back up everything. Log: $D/backup.log"']
    else:
        lines += [
            "cat > /etc/systemd/system/cynthology-backup.service <<UNIT", "[Unit]", "Description=Cairnstone Active Backup",
            "Wants=network-online.target", "After=network-online.target", "[Service]", "Type=oneshot", "Nice=10",
            "IOSchedulingClass=idle", "ExecStart=/bin/sh $D/run.sh", "UNIT",
            "cat > /etc/systemd/system/cynthology-backup.timer <<UNIT", "[Unit]", "Description=Cairnstone Active Backup, daily",
            "[Timer]", f"OnCalendar=*-*-* {hh}:{mm}:00", "Persistent=true", "RandomizedDelaySec=10min", "[Install]",
            "WantedBy=timers.target", "UNIT",
            "systemctl daemon-reload", "systemctl enable --now cynthology-backup.timer",
            "systemctl start --no-block cynthology-backup.service",
            'echo "Set up: the first backup is running now, then every day. Log: $D/backup.log"']
    return "\n".join(lines) + "\n"


# ---------- API ----------

def _vault_ready() -> bool:
    c = vault.load()
    return DEV or (c["enabled"] and c.get("append_only", True) and bool(vault.data_dir(c)))


def _last_backups(name: str) -> list[dict]:
    if DEV:
        return []
    r = restic(name, "snapshots", "--tag", "cynthology", json_out=True, timeout=120)
    try:
        return json.loads(r.stdout or "[]") or []
    except ValueError:
        return []


@router.get("")
def status(_=Depends(require_admin)):
    sizes = vault.repo_sizes(vault.load()) if not DEV else {}
    out = []
    for name, dev in sorted(devices().items()):
        snaps = _last_backups(name)
        last = max((_ts(s["time"]) for s in snaps), default=None)
        out.append({"name": name, "os": dev["os"], "created": dev["created"], "paths": dev["paths"], "time": dev.get("time"),
                    "versions": len(snaps), "last": last, "size": sizes.get(f"pc-{name}", 0),
                    "state": "waiting" if not last else "overdue" if time.time() - last > OVERDUE_DAYS * 86400 else "ok"})
    c = vault.load()
    return {"vault": {"ready": _vault_ready(), "enabled": c["enabled"], "append_only": c.get("append_only", True), "port": c["port"]},
            "devices": out, "retention": retention(), "agent": agent_info().get("version")}


def _ts(s: str) -> int:
    import datetime
    try:
        return int(datetime.datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp())
    except ValueError:
        return 0


class NewDevice(BaseModel):
    name: str
    os: str = "windows"                        # windows | mac | linux
    paths: list[str] = []
    time: str = Field("12:30", pattern=r"^([01]\d|2[0-3]):[0-5]\d$")


@router.post("/devices")
def add_device(body: NewDevice, _=Depends(require_admin)):
    name = body.name.lower()
    if not DEVICE_RE.fullmatch(name):
        raise HTTPException(400, "computer name: lowercase letters, digits and - (up to 25)")
    if body.os not in DEFAULT_PATHS:
        raise HTTPException(400, "windows, mac or linux")
    paths = [p for p in (body.paths or DEFAULT_PATHS[body.os]) if p.strip()]
    if not paths or any(len(p) > 400 or any(c in p for c in "\r\n'\"`$\u2018\u2019\u201a\u201b\u201c\u201d\u201e") for p in paths):
        raise HTTPException(400, "folders: one per line, no quotes")
    if not _vault_ready():
        raise HTTPException(409, "turn on the Backup Vault first (append-only), on the volume for the backups")
    if name in devices():
        raise HTTPException(409, "this computer is already set up")
    if not agent_info():
        fetch_agent()
    dev = {"name": name, "os": body.os, "paths": paths, "time": body.time, "created": int(time.time()),
           "rest_password": secrets.token_urlsafe(24), "repo_password": secrets.token_urlsafe(32)}
    vault.put_account(vault.Account(name=f"pc-{name}", password=dev["rest_password"]), None)
    d = _load()
    d.setdefault("devices", {})[name] = dev
    _save(d)
    if not DEV:
        repo = _repo(name)
        os.makedirs(os.path.dirname(repo), exist_ok=True)
        r = restic(name, "init", timeout=120)
        if r.returncode != 0 and "already" not in r.stderr:
            raise HTTPException(500, "couldn't create the backup repository: " + r.stderr.strip()[-200:])
        _give_back(name)
    return {"ok": True}


@router.get("/devices/{name}/script")
def script(name: str, request: Request, host: str = "", _=Depends(require_admin)):
    dev = devices().get(name)
    if not dev:
        raise HTTPException(404, "no such computer")
    host = host or (request.url.hostname or "")
    if not re.fullmatch(r"[A-Za-z0-9.-]{1,253}|\[[0-9a-fA-F:]+\]", host):
        raise HTTPException(400, "bad address")
    agent = agent_info() or fetch_agent()
    from . import settings, tls
    cert = ""
    if not DEV and vault.own_cert(vault.load()):
        # the vault has its own authority: the computer trusts that (it outlives every re-issued server
        # certificate); the server certificate must name the address the computer uses
        vault.refresh_cert()
        if host.strip("[]") not in vault.names():
            raise HTTPException(400, f"the Backup Vault's certificate isn't valid for '{host}' - open Active Backup "
                                     f"using one of {', '.join(n for n in vault.names() if n != 'localhost')}")
        cert = open(vault.anchor()).read()
    elif not DEV:
        info = tls.cert_info()
        if info.get("kind") == "self-signed":
            # the computer trusts exactly this certificate (--cacert): it must name the address the computer uses
            names = [x.split(":", 1)[1].strip() for x in info.get("san", []) if ":" in x]
            if host.strip("[]") not in names:
                raise HTTPException(400, f"the NAS certificate isn't valid for '{host}' - open Active Backup using one of "
                                         f"{', '.join(n for n in names if n != 'localhost') or 'its names'}, or renew the "
                                         "self-signed certificate (Control Panel > Security > Certificate)")
            cert = open(vault.TLS_CERT).read()
        # (a trusted certificate - Let's Encrypt or your own: the computer's normal trust store is used, so the
        # backups keep working when it's renewed)
    text = render_script(dev["os"], dev, host, int(vault.load()["port"]), cert, agent, int(settings.get_all()["http_port"]))
    fn = f"cynthology-backup-{name}." + ("ps1" if dev["os"] == "windows" else "sh")
    return PlainTextResponse(text, headers={"Content-Disposition": f'attachment; filename="{fn}"', "Cache-Control": "no-store"})


@router.delete("/devices/{name}")
def remove_device(name: str, delete_backups: bool = False, _=Depends(require_admin)):
    d = _load()
    if name not in d.get("devices", {}):
        raise HTTPException(404, "no such computer")
    repo = _repo(name)
    vault.put_account(vault.Account(name=f"pc-{name}", password=""), None)        # (it can't send any more)
    if delete_backups:
        if repo and not DEV:
            shutil.rmtree(os.path.dirname(repo), ignore_errors=True)
        d["devices"].pop(name)
    else:
        d["devices"][name]["disconnected"] = int(time.time())       # (its backups stay: versions and restore still work)
    _save(d)
    return {"ok": True}


@router.get("/devices/{name}/versions")
def versions(name: str, _=Depends(require_admin)):
    snaps = sorted(_last_backups(name), key=lambda s: s["time"], reverse=True)
    return [{"id": s["short_id"], "time": _ts(s["time"]), "paths": s.get("paths", []), "host": s.get("hostname")} for s in snaps]


@router.get("/devices/{name}/versions/{sid}/ls")
def browse(name: str, sid: str, path: str = "", _=Depends(require_admin)):
    if not re.fullmatch(r"[0-9a-f]{8,64}", sid):
        raise HTTPException(400, "bad version")
    if not path:          # (the folders that were backed up)
        snap = next((s for s in _last_backups(name) if s["short_id"] == sid or s["id"].startswith(sid)), None)
        return [{"name": p, "path": p, "dir": True} for p in (snap or {}).get("paths", [])]
    r = restic(name, "ls", sid, "--", path, json_out=True, timeout=300)
    out = []
    for ln in r.stdout.splitlines():
        try:
            n = json.loads(ln)
        except ValueError:
            continue
        if n.get("struct_type") == "node" and n.get("path") != path and os.path.dirname(n["path"].rstrip("/")) == path.rstrip("/"):
            out.append({"name": n["name"], "path": n["path"], "dir": n["type"] == "dir", "size": n.get("size", 0),
                        "mtime": _ts(n.get("mtime", ""))})
    out.sort(key=lambda x: (not x["dir"], x["name"].lower()))
    return out


class Restore(BaseModel):
    version: str
    paths: list[str]
    dest: str                    # a File Station folder


@router.post("/devices/{name}/restore")
def restore(name: str, body: Restore, user=Depends(require_admin)):
    """Restore files/folders from a version into a shared folder (as a new folder '<computer> <date>')."""
    if not re.fullmatch(r"[0-9a-f]{8,64}", body.version) or not body.paths:
        raise HTTPException(400, "choose a version and what to restore")
    from . import files, safepath
    share, dest = files.resolve(user, body.dest, write=True)
    root = os.path.realpath(share["path"])
    # 1. restic (as root) restores into a new folder only root can reach - nothing a user planted is followed
    stage = _private_stage(root)
    try:
        args = ["restore", body.version, "--target", stage]
        for p in body.paths:
            args += ["--include", p]
        r = restic(name, *args, timeout=6 * 3600)
        if r.returncode != 0:
            raise HTTPException(500, "restore failed: " + (r.stderr or r.stdout).strip()[-300:])
        # 2. copied into the shared folder with the link-safe file operations: as the user's files, no device
        #    files, no setuid/setgid bits, into a new folder (a name nobody can have prepared)
        import grp
        import pwd
        owner = None if DEV else (pwd.getpwnam(user["user"]).pw_uid, grp.getgrnam("users").gr_gid)
        dfd = safepath.open_dir(root, dest)
        sfd = os.open(stage, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            folder = f"{name} {time.strftime('%Y-%m-%d %H.%M')}"
            n = 1
            while safepath.lstat_at(dfd, folder) is not None:
                n += 1
                folder = f"{name} {time.strftime('%Y-%m-%d %H.%M')} ({n})"
            os.mkdir(folder, 0o2775, dir_fd=dfd)
            out = os.open(folder, safepath.DIR_FLAGS, dir_fd=dfd)
            try:
                for entry in os.listdir(sfd):
                    safepath.copy_at(sfd, entry, out, entry, owner=owner)
            finally:
                os.close(out)
            if owner:
                os.chown(folder, *owner, dir_fd=dfd, follow_symlinks=False)
        finally:
            os.close(sfd)
            os.close(dfd)
    finally:
        shutil.rmtree(stage, ignore_errors=True)
    return {"ok": True, "folder": os.path.join(dest, folder)}


def _private_stage(share_root: str) -> str:
    """A new folder only root can reach, on the share's volume (so the copy afterwards is quick)."""
    import tempfile
    vol = os.path.dirname(share_root)
    base = os.path.join(vol if not DEV else DIR, "@cyn-uploads")
    os.makedirs(base, mode=0o700, exist_ok=True)
    st = os.lstat(base)
    if not os.path.isdir(base) or os.path.islink(base) or st.st_uid != os.geteuid():
        raise HTTPException(500, f"{base} isn't a folder of the system")
    os.chmod(base, 0o700)
    return tempfile.mkdtemp(prefix="pc-restore-", dir=base)


class Retention(BaseModel):
    daily: int = Field(7, ge=0, le=3650)
    weekly: int = Field(4, ge=0, le=520)
    monthly: int = Field(12, ge=0, le=240)
    yearly: int = Field(3, ge=0, le=100)


@router.put("/retention")
def put_retention(body: Retention, _=Depends(require_admin)):
    if not any(body.model_dump().values()):
        raise HTTPException(400, "keep at least something")
    d = _load()
    d["retention"] = body.model_dump()
    _save(d)
    return {"ok": True}


def _arrivals(name: str) -> dict[str, float]:
    """Snapshot id -> when the NAS received it. The time inside a snapshot is whatever the computer says,
    so a hacked computer could send backups "from" every day of the year and push the real ones out of the
    retention rules; the file's time on the NAS can't be faked by it."""
    repo = _repo(name)
    out = {}
    try:
        with os.scandir(os.path.join(repo, "snapshots")) as it:
            for e in it:
                if e.is_file(follow_symlinks=False) and re.fullmatch(r"[0-9a-f]{64}", e.name):
                    out[e.name] = e.stat(follow_symlinks=False).st_mtime
    except (OSError, TypeError):
        pass
    return out


def keep_set(times: dict[str, float], keep: dict) -> set[str]:
    """restic's --keep-daily/weekly/monthly/yearly, applied to arrival times: the newest snapshot of each of
    the last N days (weeks, months, years) that have one."""
    kept: set[str] = set()
    order = sorted(times, key=lambda i: times[i], reverse=True)
    for k, fmt in (("daily", "%Y-%m-%d"), ("weekly", "%G-%V"), ("monthly", "%Y-%m"), ("yearly", "%Y")):
        n, seen = int(keep.get(k) or 0), set()
        for i in order:
            if len(seen) >= n:
                break
            b = time.strftime(fmt, time.localtime(times[i]))
            if b not in seen:
                seen.add(b)
                kept.add(i)
    if order:
        kept.add(order[0])                       # never the newest
    return kept


def _expired(name: str, keep: dict) -> list[str]:
    times = _arrivals(name)
    kept = keep_set(times, keep)
    return sorted(i for i in times if i not in kept)


def maintain() -> None:
    """Daily (cynthology-pcbackup.timer): old versions go by the retention rules (only the NAS can do this -
    the computers can't delete), and a computer that hasn't backed up for a while is reported."""
    from .notify import notify
    keep = retention()
    d = _load()
    for name, dev in d.get("devices", {}).items():
        drop = _expired(name, keep)
        if drop:
            r = restic(name, "forget", "--prune", *drop, timeout=6 * 3600)
            _give_back(name)
            if r.returncode != 0:
                print(name, "forget/prune failed:", r.stderr.strip()[-300:])
        if dev.get("disconnected"):
            continue
        last = max((_ts(s["time"]) for s in _last_backups(name)), default=0)
        overdue = time.time() - (last or dev["created"]) > OVERDUE_DAYS * 86400
        if overdue and dev.get("reported") != time.strftime("%Y-%m-%d"):
            notify("warning", f"{name} hasn't been backed up for {OVERDUE_DAYS}+ days",
                   f"The last backup of {name} was " + (time.strftime("%Y-%m-%d %H:%M", time.localtime(last)) if last else "never")
                   + ". Is the computer on, and can it reach the NAS?", event="backup")
            dev["reported"] = time.strftime("%Y-%m-%d")
    _save(d)


@router.post("/agent/refresh")
def refresh_agent(_=Depends(require_admin)):
    """Get the newest restic release (new setup scripts use it)."""
    return fetch_agent()


if __name__ == "__main__":
    import sys
    if sys.argv[1:] == ["maintain"]:
        maintain()
