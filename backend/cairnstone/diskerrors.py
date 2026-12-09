"""Disk errors that don't announce themselves: Btrfs's own error counters, what the last data scrub found, and
I/O errors the kernel logged. Each feeds the health checks (alerts) and Storage Manager.

Btrfs counts read/write/flush errors, checksum mismatches (corruption) and stale writes (generation) per drive,
for the life of the file system. The counters are never reset here (they're the drive's history); an alert is
raised when one is higher than when the administrator last looked at it ("Mark as seen" keeps a baseline).
"""
import json
import os
import re
import subprocess
import time

from fastapi import APIRouter, Depends, HTTPException

from .auth import current_user, require_admin
from .util import DEV, STATE_DIR, read_only, write_json

router = APIRouter(prefix="/api/storage", tags=["storage"])
BASELINE = os.path.join(STATE_DIR, "btrfs-error-baseline.json")
KERNEL = os.path.join(STATE_DIR, "kernel-errors.json")
KEEP_S = 24 * 3600                # a kernel I/O error stays an alert for a day
COUNTERS = ("write_io_errs", "read_io_errs", "flush_io_errs", "corruption_errs", "generation_errs")
SERIOUS = ("write_io_errs", "corruption_errs", "generation_errs")
LABEL = {"write_io_errs": "write errors", "read_io_errs": "read errors", "flush_io_errs": "flush errors",
         "corruption_errs": "checksum errors (corrupted data)", "generation_errs": "lost writes"}


def _read(path: str, default):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


# ---------- Btrfs device stats ----------

def parse_stats(out: str) -> dict[str, dict[str, int]]:
    """`btrfs device stats <mount>` -> {device: {counter: n}}."""
    stats: dict[str, dict[str, int]] = {}
    for line in out.splitlines():
        m = re.match(r"^\[(?P<dev>[^\]]+)\]\.(?P<k>\w+)\s+(?P<n>\d+)\s*$", line.strip())
        if m and m["k"] in COUNTERS:
            stats.setdefault(m["dev"], {})[m["k"]] = int(m["n"])
    return stats


def device_stats(pool: dict) -> dict[str, dict[str, int]]:
    if pool.get("fs", "btrfs") != "btrfs":
        return {}
    if DEV:
        return {f"/dev/md{n}": dict.fromkeys(COUNTERS, 0) for n in (2, 3)}
    try:
        return parse_stats(read_only(["btrfs", "device", "stats", pool["mount"]]))
    except Exception:  # noqa: BLE001
        return {}


def new_errors(stats: dict, base: dict) -> dict[str, dict[str, int]]:
    """Counters higher than the baseline: {device: {counter: increase}}."""
    out = {}
    for dev, c in stats.items():
        up = {k: n - (base.get(dev) or {}).get(k, 0) for k, n in c.items() if n > (base.get(dev) or {}).get(k, 0)}
        if up:
            out[dev] = up
    return out


def pool_issues(pool: dict, stats: dict | None = None, baseline: dict | None = None) -> dict:
    stats = device_stats(pool) if stats is None else stats
    base = (_read(BASELINE, {}) if baseline is None else baseline).get(str(pool["id"]), {})
    new = new_errors(stats, base)
    if not new:
        return {}
    serious = any(k in SERIOUS for c in new.values() for k in c)
    parts = [f"{os.path.basename(dev)}: " + ", ".join(f"{n} {LABEL[k]}" for k, n in c.items()) for dev, c in new.items()]
    return {f"pool-{pool['id']}-fs-errors": {
        "level": "critical" if serious else "warning", "title": f"{pool['label']} reported disk errors",
        "detail": "Btrfs counted new errors: " + "; ".join(parts) + ". With RAID or Btrfs checksums most are repaired "
                  "from the other copy, but they mean a drive, cable or controller is in trouble. Check the drives' "
                  "health, run Data scrubbing, and make sure your backups are current. Storage Manager > the pool > "
                  "Disk errors > Mark as seen clears this alert until the next new error."}}


# ---------- scrub results ----------

def scrub_issues(pool: dict, st: dict) -> dict:
    """What the last finished data scrub found (stays until the next scrub comes back clean)."""
    if st.get("state") != "finished":
        return {}
    unc, cor = st.get("uncorrectable") or 0, st.get("corrected") or 0
    if not unc and not cor and "no errors" in (st.get("errors") or "no errors").lower():
        return {}
    when = st.get("started") or ""
    if unc:
        return {f"pool-{pool['id']}-scrub-errors": {
            "level": "critical", "title": f"Data scrubbing found damaged data on {pool['label']}",
            "detail": f"The scrub started {when} found {unc} block(s) it could not repair ({st.get('errors')}). The "
                      "affected files are named in Log Center (kernel messages, 'checksum error ... path'). Restore them "
                      "from a backup or snapshot, then check the drives."}}
    return {f"pool-{pool['id']}-scrub-errors": {
        "level": "warning", "title": f"Data scrubbing repaired errors on {pool['label']}",
        "detail": f"The scrub started {when} found and repaired {cor or 'some'} bad block(s) ({st.get('errors')}). "
                  "Nothing was lost, but a drive is returning bad data: check its health (SMART) and cable."}}


# ---------- kernel log ----------

KERNEL_RES = [
    re.compile(r"I/O error, dev (?P<dev>[\w-]+)"),
    re.compile(r"Buffer I/O error on dev(?:ice)? (?P<dev>[\w-]+)"),
    re.compile(r"BTRFS (?:error|warning) \(device (?P<dev>[\w-]+)\).*(?:csum failed|checksum error|bdev .* errs|corrupt|unable to fixup)"),
    re.compile(r"md/raid\S*:(?P<dev>md\d+): Disk failure on (?P<part>[\w-]+)"),
    re.compile(r"(?P<dev>ata\d+(?:\.\d+)?): (?:failed command|exception Emask .* frozen)"),
    re.compile(r"nvme (?P<dev>nvme\d+): (?:I/O \d+ .*timeout|controller is down|Removing after probe failure)"),
]


IGNORE_DEV = re.compile(r"^(sr|fd|loop|nbd|zram|ram)\d")


def parse_kernel(lines: list[tuple[float, str]]) -> list[dict]:
    out = []
    for ts, line in lines:
        for rx in KERNEL_RES:
            m = rx.search(line)
            if m:
                dev = m.groupdict().get("part") or m["dev"]
                if not IGNORE_DEV.match(dev):     # (an empty optical drive, a floppy, a loop or network device)
                    out.append({"t": ts, "dev": dev, "line": line.strip()[:300]})
                break
    return out


def _journal(since: float) -> list[tuple[float, str]]:
    r = subprocess.run(["journalctl", "-k", "--no-pager", "-o", "short-unix", "--since", f"@{int(since)}"],
                       capture_output=True, text=True, timeout=60)
    out = []
    for ln in r.stdout.splitlines():
        ts, _, rest = ln.partition(" ")
        try:
            out.append((float(ts), rest))
        except ValueError:
            continue
    return out


def kernel_issues(now: float | None = None, journal=None) -> dict:
    now = now or time.time()
    st = _read(KERNEL, {"checked": now - 3600, "hits": []})
    if not DEV or journal:
        try:
            new = parse_kernel((journal or _journal)(max(st.get("checked") or 0, now - KEEP_S)))
        except Exception:  # noqa: BLE001
            new = []
        seen = {(h["t"], h["line"]) for h in st["hits"]}
        st["hits"] = [h for h in st["hits"] + [h for h in new if (h["t"], h["line"]) not in seen] if h["t"] > now - KEEP_S][-500:]
        st["checked"] = now
        try:
            write_json(KERNEL, st)
        except OSError:
            pass
    hits = st["hits"]
    if not hits:
        return {}
    devs: dict[str, int] = {}
    for h in hits:
        devs[h["dev"]] = devs.get(h["dev"], 0) + 1
    try:
        from . import myhw
        named = {d: myhw.where(d) for d in devs}
    except Exception:  # noqa: BLE001
        named = {d: d for d in devs}
    drives = sorted({re.sub(r"(?<=[a-z])\d+$|(?<=\d)p\d+$", "", d) for d in devs if not d.startswith("ata")})
    return {"kernel-io-errors": {
        "level": "warning", "title": "The kernel reported disk I/O errors", "drives": drives,
        "detail": f"{len(hits)} error(s) in the last 24 hours on " + ", ".join(f"{named[d]}: {n}" for d, n in devs.items()) +
                  f". Latest: {hits[-1]['line']}. Usually a failing drive or a loose cable: check the drive's health and "
                  "the pool's status, and make sure your backups are current."}}


def health_issues() -> dict:
    from . import storage
    issues = {}
    base = _read(BASELINE, {})
    for p in storage.pools():
        if p.get("status") == "not available" or p.get("fs", "btrfs") != "btrfs":
            continue
        try:
            issues.update(pool_issues(p, baseline=base))
        except Exception:  # noqa: BLE001
            pass
        try:
            issues.update(scrub_issues(p, storage.scrub_status(p)))
        except Exception:  # noqa: BLE001
            pass
    try:
        issues.update(kernel_issues())
    except Exception:  # noqa: BLE001
        pass
    return issues


# ---------- API ----------

def _pool(pool_id: int) -> dict:
    from . import storage
    p = next((p for p in storage.pools() if p["id"] == pool_id), None)
    if not p:
        raise HTTPException(404, "no such pool")
    return p


@router.get("/pools/{pool_id}/errors")
def get_errors(pool_id: int, _=Depends(current_user)):
    p = _pool(pool_id)
    stats = device_stats(p)
    base = _read(BASELINE, {}).get(str(pool_id), {})
    return {"supported": p.get("fs", "btrfs") == "btrfs", "devices": stats, "new": new_errors(stats, base),
            "kernel": [h for h in _read(KERNEL, {}).get("hits", [])][-20:]}


@router.post("/pools/{pool_id}/errors/seen")
def mark_seen(pool_id: int, _=Depends(require_admin)):
    """Keep today's counters as the baseline: only errors after this alert again. (The counters themselves stay.)"""
    p = _pool(pool_id)
    base = _read(BASELINE, {})
    base[str(pool_id)] = device_stats(p)
    write_json(BASELINE, base)
    k = _read(KERNEL, {})
    if k.get("hits"):                            # (the kernel's messages were looked at too)
        write_json(KERNEL, {**k, "hits": []})
    return {"ok": True}
