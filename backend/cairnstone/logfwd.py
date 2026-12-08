"""Log Center > Send logs: forward the NAS's logs to a syslog server or an ELK stack (Logstash).

What goes out: the system journal (everything services log, at or above the chosen level), sign-ins, alerts,
file access (Samba audit, when "log file access" is on for a shared folder) - and, for dashboards, a statistics
record a minute (CPU, memory, temperature, network, disk I/O, space per volume) and one per finished backup.
The NAS's own events are written into the journal with a CYN_TYPE field and CYN_DATA (JSON), so everything
travels the same way. Only entries written by root from Cairnstone's own services count as NAS events (and Samba
audit lines only from smbd itself): any program can write to the journal, and must not be able to forge a
sign-in or a file deletion in the log server.

How it stays reliable: a small service (cairnstone-logfwd) follows the journal and remembers the last entry
the server accepted (a journal cursor). Over TCP/TLS, when the server is unreachable it waits and later
continues from there - what happened meanwhile is sent then (as long as the journal still holds it). UDP has
no way of knowing what arrived; it is offered because plain syslog servers often only listen on UDP.

Formats:
  rfc5424  <PRI>1 2026-12-06T01:02:03.456Z host app pid - - message        (syslog, newline-framed over TCP)
  rfc3164  <PRI>Dec  6 01:02:03 host app[pid]: message                       (older syslog servers)
  json     one JSON object per line, fields named like Elastic's ECS - for Logstash's tcp input with the
           json_lines codec; the dashboards in Log Center are built on these fields.
TLS checks the server's certificate against the system's CAs or a CA certificate pasted in Log Center;
it is never switched off.
"""
import datetime
import ipaddress
import json
import os
import re
import select
import socket
import ssl
import subprocess
import sys
import time

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, Field

from .auth import require_admin
from .util import DEV, STATE_DIR

router = APIRouter(prefix="/api/logs/forward", tags=["logs"])
CONF = os.path.join(STATE_DIR, "logforward.json")
LOGDIR = os.path.join(STATE_DIR, "logs")
CURSOR = os.path.join(LOGDIR, "forward.cursor")
STATUS = os.path.join(LOGDIR, "forward-status.json")
UNIT = "cairnstone-logfwd"
DEFAULTS = {"enabled": False, "host": "", "port": 514, "protocol": "udp", "format": "rfc5424", "min_priority": 6,
            "file_access": True, "stats": True, "ca_pem": ""}
PROTOCOLS = ("udp", "tcp", "tls")
FORMATS = ("rfc5424", "rfc3164", "json")
LEVELS = ("emergency", "alert", "critical", "error", "warning", "notice", "info", "debug")
MAX_MSG = 8000                          # (UDP datagrams and most syslog servers: keep lines reasonable)
JOURNAL_SOCKET = "/run/systemd/journal/socket"


def load() -> dict:
    try:
        with open(CONF) as f:
            return {**DEFAULTS, **json.load(f)}
    except (OSError, ValueError):
        return dict(DEFAULTS)


_cached: tuple[float, dict] = (0.0, {})


def enabled() -> bool:
    """Cheap check for the writers (stats every minute): is forwarding on? (re-read every 30 s)"""
    global _cached
    if time.time() - _cached[0] > 30:
        _cached = (time.time(), load())
    return bool(_cached[1].get("enabled"))


# ---------- writing the NAS's own events into the journal ----------

def journal_send(message: str, priority: int = 6, ident: str = "cynthology", **fields) -> None:
    """One journal entry through journald's native socket (fields: KEY=value; values may hold newlines).
    Never raises: logging must not break what is being logged."""
    items = {"MESSAGE": message, "PRIORITY": str(priority), "SYSLOG_IDENTIFIER": ident,
             **{k.upper(): v for k, v in fields.items() if v is not None}}
    buf = b""
    for k, v in items.items():
        if not re.fullmatch(r"[A-Z][A-Z0-9_]*", k):
            continue
        b = (v if isinstance(v, str) else json.dumps(v)).encode("utf-8", "replace")[:60000]
        buf += k.encode() + b"\n" + len(b).to_bytes(8, "little") + b + b"\n"
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as s:
            s.sendto(buf, JOURNAL_SOCKET)
    except OSError:
        pass


def event(kind: str, message: str, data: dict, priority: int = 6) -> None:
    """A structured NAS event (stats, signin, alert, backup...) - only written while forwarding is on."""
    if enabled():
        journal_send(message, priority, "cynthology", cyn_type=kind, cyn_data=json.dumps(data, separators=(",", ":")))


def _f(v):
    return None if v is None else float(v)          # (always a float: Elasticsearch maps the field from the first value)


def stats_minute(avg: dict, volumes: list[dict]) -> None:
    """Called by the Resource Monitor sampler once a minute with the minute's averages."""
    if not enabled() or not load().get("stats", True):
        return
    event("stats", "cpu={:.1f}% mem={:.1f}% load={:.2f}".format(*(float(avg.get(k) or 0) for k in ("cpu", "mem", "load"))),
          {k: _f(avg.get(src)) for k, src in (("cpu_pct", "cpu"), ("mem_pct", "mem"), ("load1", "load"), ("temp_c", "temp"),
                                               ("net_rx_bps", "rx"), ("net_tx_bps", "tx"), ("disk_read_bps", "rd"),
                                               ("disk_write_bps", "wr")) if avg.get(src) is not None})
    for v in volumes:
        event("volume", f"volume {v['name']}: {v['used_pct']:.1f}% used",
              {"name": v["name"], "used_bytes": int(v["used"]), "size_bytes": int(v["size"]), "used_pct": float(v["used_pct"])})
    from . import connections
    c = connections.current()
    event("connections", "{total} connected device(s): {smb} SMB, {web} web, {other} other".format(**c["counts"]),
          {k: float(v) for k, v in c["counts"].items()})
    for d in c["devices"]:
        event("connection", f"{d['device']} ({d['ip']}) connected over {', '.join(d['protocols'])}",
              {"device": d["device"], "ip": d["ip"], "protocol": ", ".join(d["protocols"]), "users": d["users"],
               "new": d["new"], "outside": d["outside"]}, 4 if d["outside"] else 6)


# ---------- turning journal entries into lines (pure; unit tested) ----------

def _txt(v) -> str:
    """journalctl -o json gives a field as a string, as a list of byte values (control characters, bad UTF-8),
    or as a list of those (a field set more than once)."""
    if isinstance(v, str):
        return v
    if isinstance(v, list):
        if v and all(isinstance(x, int) for x in v):
            return bytes(x & 0xFF for x in v).decode("utf-8", "replace")
        return " ".join(_txt(x) for x in v)
    return ""


TYPES = ("stats", "volume", "connections", "connection", "signin", "alert", "backup")
OWN_UNIT = re.compile(r"^(cairnstone|cynthology|cyn)-[A-Za-z0-9@_.-]+\.(service|scope)$")


def _trusted(rec: dict) -> bool:
    """Written by root from one of Cairnstone's own services? (Fields starting with _ are set by journald
    itself from the writer's credentials - a program can't fake them.)"""
    return _txt(rec.get("_UID")) == "0" and bool(OWN_UNIT.match(_txt(rec.get("_SYSTEMD_UNIT"))))


def to_event(rec: dict) -> dict | None:
    """A journal entry (journalctl -o json) -> the fields sent (None: not sent)."""
    try:
        ts = int(rec.get("__REALTIME_TIMESTAMP") or 0) / 1e6
    except (TypeError, ValueError):
        ts = time.time()
    prio = int(rec["PRIORITY"]) if str(rec.get("PRIORITY", "")).isdigit() else 6
    app = _txt(rec.get("SYSLOG_IDENTIFIER")) or _txt(rec.get("_COMM")) or "-"
    fac = _txt(rec.get("SYSLOG_FACILITY"))
    ev = {"time": ts, "priority": min(max(prio, 0), 7), "facility": min(int(fac), 23) if fac.isdigit() else 3,
          "app": app, "pid": _txt(rec.get("_PID")) or _txt(rec.get("SYSLOG_PID")), "unit": _txt(rec.get("_SYSTEMD_UNIT")),
          "message": _txt(rec.get("MESSAGE"))[:MAX_MSG], "type": "log", "data": {}}
    kind = _txt(rec.get("CYN_TYPE"))
    if kind and kind in TYPES and _trusted(rec):
        ev["type"] = kind
        try:
            d = json.loads(_txt(rec.get("CYN_DATA")) or "{}")
            ev["data"] = d if isinstance(d, dict) else {}
        except ValueError:
            pass
    elif kind:
        ev["app"] = "untrusted:" + app                 # (looks like a NAS event but isn't: sent as a plain log line)
    elif app == "smbd_audit" and _txt(rec.get("_EXE")).endswith("/smbd"):     # (Samba itself, not a lookalike)
        from .logcenter import parse_audit
        a = parse_audit(ev["message"])
        if a:
            ev["type"], ev["data"] = "file_access", a
    return ev


def wanted(ev: dict, cfg: dict) -> bool:
    if ev["type"] == "file_access" or ev["app"] == "smbd_audit":
        return bool(cfg.get("file_access", True))
    if ev["type"] in ("stats", "volume"):
        return bool(cfg.get("stats", True))
    if ev["type"] != "log":
        return True                                   # (sign-ins, alerts, backups: always)
    return ev["priority"] <= int(cfg.get("min_priority", 6))


def _clean(s: str, n: int = 48) -> str:
    s = re.sub(r"[^\x21-\x7e]", "_", s or "-")[:n]
    return s or "-"


def format_line(ev: dict, fmt: str, host: str) -> bytes:
    pri = ev["facility"] * 8 + ev["priority"]
    msg = re.sub(r"[\x00-\x1f\x7f]+", " ", ev["message"])            # (one line, no terminal escapes)
    if fmt == "json":
        dt = datetime.datetime.fromtimestamp(ev["time"], datetime.timezone.utc)
        out = {"@timestamp": dt.isoformat(timespec="milliseconds").replace("+00:00", "Z"),
               "host": {"name": host}, "message": ev["message"][:MAX_MSG],
               "log": {"level": LEVELS[ev["priority"]], "syslog": {"priority": pri, "facility": {"code": ev["facility"]}}},
               "process": {"name": ev["app"], **({"pid": int(ev["pid"])} if ev["pid"].isdigit() else {})},
               "event": {"dataset": f"cynthology.{ev['type']}"}, "cynthology": {"type": ev["type"]}}
        if ev["unit"]:
            out["service"] = {"name": ev["unit"]}
        d = ev["data"]
        if ev["type"] == "signin":
            out["user"] = {"name": d.get("user", "")}
            if d.get("ip"):
                out["source"] = {"ip": d["ip"]}
            out["event"].update(action=d.get("event", ""), outcome="success" if d.get("event") in ("login", "logout") else "failure")
        elif ev["type"] == "file_access":
            out["user"] = {"name": d.get("user", "")}
            if d.get("ip"):
                out["source"] = {"ip": d["ip"]}
            out["file"] = {"path": d.get("path", "")}
            out["event"]["action"] = d.get("action", "")
        out["cynthology"][ev["type"]] = {k: v for k, v in d.items() if k not in ("user", "ip")} if ev["type"] in ("signin", "file_access") else d
        return (json.dumps(out, separators=(",", ":"), default=str) + "\n").encode()
    if fmt == "rfc3164":
        t = datetime.datetime.fromtimestamp(ev["time"])
        stamp = t.strftime("%b ") + f"{t.day:>2}" + t.strftime(" %H:%M:%S")
        tag = _clean(ev["app"], 32) + (f"[{ev['pid']}]" if ev["pid"].isdigit() else "")
        line = f"<{pri}>{stamp} {_clean(host, 255)} {tag}: {msg}"
    else:
        dt = datetime.datetime.fromtimestamp(ev["time"], datetime.timezone.utc)
        stamp = dt.isoformat(timespec="milliseconds").replace("+00:00", "Z")
        line = f"<{pri}>1 {stamp} {_clean(host, 255)} {_clean(ev['app'])} {_clean(ev['pid'] or '-', 128)} - - {msg}"
    return (line.encode("utf-8", "replace")[:MAX_MSG] + b"\n")


# ---------- connecting ----------

def _ssl_context(cfg: dict) -> ssl.SSLContext:
    ctx = ssl.create_default_context()                  # (certificate and name always checked)
    if cfg.get("ca_pem"):
        ctx.load_verify_locations(cadata=cfg["ca_pem"])
    return ctx


class Sender:
    def __init__(self, cfg: dict, timeout: float = 10):
        self.cfg = cfg
        host, port = cfg["host"], int(cfg["port"])
        if cfg["protocol"] == "udp":
            info = socket.getaddrinfo(host, port, type=socket.SOCK_DGRAM)[0]
            self.sock = socket.socket(info[0], socket.SOCK_DGRAM)
            self.sock.connect(info[4])
        else:
            s = socket.create_connection((host, port), timeout=timeout)
            if cfg["protocol"] == "tls":
                try:
                    s = _ssl_context(cfg).wrap_socket(s, server_hostname=host)
                except BaseException:
                    s.close()
                    raise
            s.settimeout(60)
            self.sock = s

    def _closed(self) -> bool:
        """Has the server hung up? (A log server never sends anything back - so readable means closed or
        a TLS goodbye. Checked before each line: after a hang-up the first send still "succeeds" and the line
        would be lost.)"""
        if not select.select([self.sock], [], [], 0)[0]:
            return False
        self.sock.settimeout(0)
        try:
            return self.sock.recv(4096) == b""
        except ssl.SSLWantReadError:
            return False
        except (BlockingIOError, InterruptedError):
            return False
        except (OSError, ssl.SSLError):
            return True
        finally:
            self.sock.settimeout(60)

    def send(self, data: bytes) -> None:
        if self.cfg["protocol"] == "udp":
            self.sock.send(data.rstrip(b"\n") if self.cfg["format"] != "json" else data)
            return
        if self._closed():
            raise ConnectionError("the log server closed the connection")       # (reconnect; the line goes again)
        self.sock.sendall(data)

    def close(self) -> None:
        try:
            self.sock.close()
        except OSError:
            pass


def _write_status(**v) -> None:
    os.makedirs(LOGDIR, mode=0o700, exist_ok=True)
    try:
        with open(STATUS) as f:
            st = json.load(f)
    except (OSError, ValueError):
        st = {}
    st.update(v)
    tmp = STATUS + ".tmp"
    with open(tmp, "w") as f:
        json.dump(st, f)
    os.replace(tmp, STATUS)


def _read_cursor() -> str:
    try:
        with open(CURSOR) as f:
            return f.read().strip()
    except OSError:
        return ""


def _save_cursor(c: str) -> None:
    tmp = CURSOR + ".tmp"
    with open(tmp, "w") as f:
        f.write(c)
    os.replace(tmp, CURSOR)


def journal_lines(cursor: str):
    """journalctl -f from just after cursor (or from now)."""
    cmd = ["journalctl", "-o", "json", "--all", "-f", "--no-pager"]       # (--all: long fields too, not null) + (["--after-cursor", cursor] if cursor else ["-n", "0"])
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, errors="replace")
    try:
        for line in p.stdout:
            yield line
    finally:
        p.kill()
        p.wait()


def pump(lines, cfg: dict, sender, host: str, cursor_cb, stop=lambda: False) -> int:
    """Send journal lines; cursor_cb(cursor) after each line the server took. Returns how many were sent."""
    sent = 0
    for line in lines:
        if stop():
            break
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        ev = to_event(rec)
        if ev and wanted(ev, cfg):
            sender.send(format_line(ev, cfg["format"], host))
            sent += 1
        if rec.get("__CURSOR"):
            cursor_cb(rec["__CURSOR"], sent)
    return sent


def _saver(last: dict):
    def cursor_cb(c: str, n: int) -> None:
        last["c"] = c
        if time.time() - last["t"] > 2:
            _save_cursor(c)
            _write_status(last_sent=int(time.time()), sent_since_start=n)
            last["t"] = time.time()
    return cursor_cb


def run() -> None:
    """The service: follow the journal, send, remember where it got to; on errors wait and continue."""
    host = socket.gethostname()
    delay = 5
    while True:
        cfg = load()
        if not cfg["enabled"] or not cfg["host"]:
            _write_status(state="off")
            return
        sender = None
        try:
            sender = Sender(cfg)
            _write_status(state="sending", error=None, connected=int(time.time()))
            delay = 5
            last = {"t": 0.0, "c": "", "n": 0}
            cursor_cb = _saver(last)
            try:
                pump(journal_lines(_read_cursor()), cfg, sender, host, cursor_cb)
            finally:
                if last["c"]:
                    _save_cursor(last["c"])
        except Exception as e:  # noqa: BLE001 - the server is away, the name doesn't resolve...: wait, retry
            _write_status(state="error", error=str(e)[:300], error_at=int(time.time()))
        finally:
            if sender:
                sender.close()
        time.sleep(delay)
        delay = min(delay * 2, 300)


# ---------- API ----------

class Forward(BaseModel):
    enabled: bool = False
    host: str = Field("", max_length=253)
    port: int = Field(514, ge=1, le=65535)
    protocol: str = "udp"
    format: str = "rfc5424"
    min_priority: int = Field(6, ge=0, le=7)
    file_access: bool = True
    stats: bool = True
    ca_pem: str = Field("", max_length=20000)


def _check(body: Forward) -> dict:
    cfg = body.model_dump()
    cfg["host"] = cfg["host"].strip()
    if cfg["protocol"] not in PROTOCOLS or cfg["format"] not in FORMATS:
        raise HTTPException(400, "choose UDP, TCP or TLS and a format")
    if cfg["host"]:
        try:
            ipaddress.ip_address(cfg["host"])
        except ValueError:
            if not re.fullmatch(r"(?=.{1,253}$)([A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)*[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?", cfg["host"]):
                raise HTTPException(400, "the server must be a host name or an IP address")
    elif cfg["enabled"]:
        raise HTTPException(400, "enter the server's address")
    cfg["ca_pem"] = cfg["ca_pem"].strip()
    if cfg["ca_pem"]:
        try:
            ssl.create_default_context().load_verify_locations(cadata=cfg["ca_pem"])
        except (ssl.SSLError, ValueError):
            raise HTTPException(400, "the CA certificate isn't a PEM certificate (-----BEGIN CERTIFICATE-----...)")
    if cfg["format"] == "json" and cfg["protocol"] == "udp":
        pass                                          # (works with Logstash's udp input + json codec)
    return cfg


def _service(on: bool) -> None:
    global _cached
    _cached = (0.0, {})
    if DEV:
        return
    subprocess.run(["systemctl", "enable" if on else "disable", "--now", UNIT], capture_output=True, timeout=30)
    if on:
        subprocess.run(["systemctl", "restart", UNIT], capture_output=True, timeout=30)


@router.get("")
def get_forward(_=Depends(require_admin)):
    cfg = load()
    try:
        with open(STATUS) as f:
            st = json.load(f)
    except (OSError, ValueError):
        st = {}
    return {**cfg, "status": st if cfg["enabled"] else {"state": "off"}, "hostname": socket.gethostname()}


@router.put("")
def put_forward(body: Forward, _=Depends(require_admin)):
    cfg = _check(body)
    old = load()
    if (old["host"], old["port"], old["protocol"]) != (cfg["host"], cfg["port"], cfg["protocol"]):
        try:
            os.unlink(CURSOR)                          # (a new server starts from now, not with a backlog)
        except OSError:
            pass
    os.makedirs(os.path.dirname(CONF), exist_ok=True)
    tmp = CONF + ".tmp"
    with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
        json.dump(cfg, f, indent=1)
    os.replace(tmp, CONF)
    _write_status(state="starting" if cfg["enabled"] else "off", error=None)
    _service(cfg["enabled"])
    return get_forward()


@router.post("/test")
def test_forward(body: Forward, _=Depends(require_admin)):
    """Send one test line straight to the server with these (unsaved) settings."""
    cfg = _check(body)
    if not cfg["host"]:
        raise HTTPException(400, "enter the server's address")
    host = socket.gethostname()
    ev = {"time": time.time(), "priority": 5, "facility": 1, "app": "cynthology", "pid": str(os.getpid()), "unit": "",
          "message": f"Test message from {host} (Cairnstone Log Center)", "type": "test", "data": {}}
    try:
        s = Sender(cfg)
        try:
            s.send(format_line(ev, cfg["format"], host))
        finally:
            s.close()
    except ssl.SSLCertVerificationError as e:
        raise HTTPException(502, f"the server's certificate isn't trusted ({e.verify_message}) - paste the CA certificate that signed it")
    except (OSError, ssl.SSLError) as e:
        raise HTTPException(502, f"couldn't reach {cfg['host']}:{cfg['port']} over {cfg['protocol'].upper()}: {e}")
    return {"ok": True, "note": "Sent. Over UDP there is no way to tell whether it arrived - look for it on the server."
            if cfg["protocol"] == "udp" else "Sent and accepted by the server."}


@router.get("/kibana")
def kibana(_=Depends(require_admin)):
    from . import kibana as kb
    return Response(kb.saved_objects(), media_type="application/x-ndjson",
                    headers={"Content-Disposition": "attachment; filename=cairnstone-kibana-dashboards.ndjson"})


@router.get("/logstash")
def logstash(port: int = 5514, _=Depends(require_admin)):
    from . import kibana as kb
    return Response(kb.logstash_pipeline(max(1, min(port, 65535))), media_type="text/plain",
                    headers={"Content-Disposition": "attachment; filename=cairnstone.conf"})


if __name__ == "__main__":
    if sys.argv[1:] == ["run"]:
        run()
