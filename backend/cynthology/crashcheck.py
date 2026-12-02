"""Signs that the hardware is misbehaving, for System Health: the NAS crashed before its last restart
(a kernel error), programs crashing in bulk, or the CPU reporting a hardware error.

On home-built hardware the usual cause is faulty memory - often an XMP/overclock setting, sometimes a
bad stick - and the symptoms look like software bugs: random programs crashing, a frozen system.
Saying so early (and pointing at the memory test) saves hours of looking in the wrong place.

The previous start-up is read once per boot (the result is kept for this boot in /run); the current
one is checked over the last hour, which is a quick journal read."""
from __future__ import annotations

import json
import os
import re
import subprocess

from .util import DEV

CACHE = "/run/cynthology/crashcheck.json"

KERNEL_CRASH = re.compile(r"Oops:|BUG: |Kernel panic|general protection fault, |Corrupted page table|"
                          r"rcu_preempt detected stalls|watchdog: BUG: soft lockup|hard LOCKUP")
HW_ERROR = re.compile(r"\[Hardware Error\]|Machine check events logged|EDAC .*(UE|CE) ")
APP_CRASH = re.compile(r"segfault at |traps: .* general protection|traps: .* invalid opcode")
SUPPRESSED = re.compile(r"show_signal: (\d+) callbacks suppressed")
SATA_EVENT = re.compile(r"\b(ata\d+)(?:\.\d+)?: exception Emask")
BURST = 20                                       # program crashes in an hour that point at the hardware


def _journal(*args: str) -> str:
    if DEV:
        return ""
    try:
        return subprocess.run(["journalctl", "-k", "--no-pager", "-o", "short-iso", *args],
                              capture_output=True, text=True, timeout=20).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def analyse(log: str) -> dict:
    """Counts in a kernel log (pure; unit tested)."""
    out = {"kernel": None, "hardware": None, "apps": 0}
    for ln in log.splitlines():
        if out["kernel"] is None and KERNEL_CRASH.search(ln):
            out["kernel"] = ln.split(" ", 1)[0]              # (its time)
        if out["hardware"] is None and HW_ERROR.search(ln):
            out["hardware"] = ln.split(" ", 1)[0]
        if APP_CRASH.search(ln):
            out["apps"] += 1
        m = SUPPRESSED.search(ln)
        if m:
            out["apps"] += int(m.group(1))
    return out


def sata_events(log: str) -> dict[str, int]:
    """'ata1' -> how many link errors (pure; unit tested)."""
    out: dict[str, int] = {}
    for ln in log.splitlines():
        m = SATA_EVENT.search(ln)
        if m:
            out[m.group(1)] = out.get(m.group(1), 0) + 1
    return out


def ata_disks() -> dict[str, str]:
    """'ata1' -> 'sda' (from /dev/disk/by-path: ...-ata-1 or ...-ata-1.0)."""
    out = {}
    d = "/dev/disk/by-path"
    for n in (os.listdir(d) if os.path.isdir(d) else []):
        m = re.search(r"-ata-(\d+)(?:\.\d+)?$", n)
        if m:
            out[f"ata{m.group(1)}"] = os.path.basename(os.path.realpath(os.path.join(d, n)))
    return out


def sata_issues(events: dict[str, int] | None = None, disks: dict[str, str] | None = None) -> dict:
    events = sata_events(_journal("--since", "-24h")) if events is None else events
    if not events:
        return {}
    disks = ata_disks() if disks is None else disks
    out = {}
    for port, n in sorted(events.items()):
        disk = disks.get(port)
        name = f"Drive {disk}" if disk else f"The drive on SATA port {port[3:]}"
        out[f"sata-{port}"] = {
            "level": "warning", "title": f"{name}: connection errors ({n} in the last 24 hours)",
            "detail": (f"The SATA link to {disk or port} dropped and was reset {n} time(s); the commands in flight were retried. "
                       "Usually the cable or the power plug (reseat both, or use another cable / port), sometimes the drive: "
                       "check its SMART values in Storage Manager > Drives (UDMA CRC errors point at the cable, reallocated "
                       "or pending sectors at the drive).")}
    return out


def _boot_id() -> str:
    try:
        return open("/proc/sys/kernel/random/boot_id").read().strip()
    except OSError:
        return ""


def previous_boot() -> dict:
    """What the start-up before this one went through (read once per boot)."""
    bid = _boot_id()
    try:
        with open(CACHE) as f:
            c = json.load(f)
        if c.get("boot") == bid:
            return c["result"]
    except (OSError, ValueError, KeyError):
        pass
    r = analyse(_journal("-b", "-1"))
    try:
        os.makedirs(os.path.dirname(CACHE), exist_ok=True)
        with open(CACHE, "w") as f:
            json.dump({"boot": bid, "result": r}, f)
    except OSError:
        pass
    return r


def issues(prev: dict | None = None, now: dict | None = None) -> dict:
    prev = previous_boot() if prev is None else prev
    now = analyse(_journal("-b", "0", "--since", "-1h")) if now is None else now
    hint = ("Faulty memory is the most common cause on home-built hardware (often an XMP / memory overclock setting): "
            "test it with Control Panel > Hardware & Power > Test memory, and run the memory at its standard speed.")
    out = {}
    if now["hardware"] or prev["hardware"]:
        out["hw-error"] = {"level": "critical", "title": "The processor reported a hardware error",
                           "detail": "The CPU's own error checking (machine check) logged a hardware error. " + hint}
    if now["kernel"]:
        out["kernel-crash"] = {"level": "critical", "title": "The system has hit a serious error and may be unstable",
                               "detail": f"A kernel error was logged at {now['kernel']}. Restart the NAS. " + hint}
    elif prev["kernel"]:
        out["kernel-crash"] = {"level": "warning", "title": "The NAS crashed before its last restart",
                               "detail": f"A kernel error was logged at {prev['kernel']}, before the last restart. " + hint}
    out.update(sata_issues())
    if now["apps"] >= BURST:
        out["app-crashes"] = {"level": "warning", "title": f"Programs are crashing ({now['apps']} in the last hour)",
                              "detail": "Many programs crashing at random is rarely software - " + hint[0].lower() + hint[1:]}
    return out
