"""Protection overview: for every shared folder, at one glance, what would save its data - snapshots on this NAS,
backups (and whether one is outside this building), replicas on another NAS - and what is missing.

  exposed   - no copy anywhere else: a dead pool, a fire or a theft loses it
  partial   - copied, but with a gap: the backup is overdue, there are no snapshots to undo a mistake or
              ransomware quickly, or every copy is in the same building (a USB drive next to the NAS)
  good      - snapshots, and a recent copy away from this NAS

  copy      - the folder is where backups are kept (a backup task, Microsoft 365, VMware or Proxmox Backup writes
              into it): it is itself a copy of something else, so it isn't counted as unprotected
  skipped   - the administrator marked it "no backup needed" (downloads, scratch space, a backup target of
              another product), with the reason they gave

Two-way Cloud Sync is listed but never counted as a copy: it passes deletions and encryption by ransomware on.
"""
import json
import os
import time

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from .auth import require_admin
from .util import STATE_DIR, write_json

router = APIRouter(prefix="/api/protection", tags=["protection"])
OFFSITE = ("vault", "sftp", "s3", "rest")
EXEMPT = os.path.join(STATE_DIR, "protection-exempt.json")
COUNTED = ("exposed", "partial", "good")      # (copy and skipped are listed, but don't count for or against)


def exempt() -> dict[str, dict]:
    try:
        with open(EXEMPT) as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _inside(path: str, root: str) -> bool:
    path, root = os.path.realpath(path), os.path.realpath(root)
    return path == root or path.startswith(root.rstrip("/") + "/")


def destinations(shares: list[dict], tasks: list[dict], products: dict[str, str]) -> dict[str, list[str]]:
    """{share: [what keeps its backups there]} - backup tasks to a folder on this NAS, and the backup products
    (Microsoft 365, VMware, Proxmox Backup) whose store is in a shared folder ({product: share name})."""
    out: dict[str, list[str]] = {}
    for t in tasks:
        d = t.get("dest") or {}
        if d.get("type") != "local" or d.get("uuid") or not d.get("path"):
            continue                                  # (USB drives and remote places aren't shared folders here)
        for s in shares:
            if s.get("path") and _inside("/" + d["path"].strip("/"), s["path"]):
                out.setdefault(s["name"], []).append(f"backup task {t.get('name')}")
    for what, name in products.items():
        if name and any(s["name"] == name for s in shares):
            out.setdefault(name, []).append(what)
    return out


def _products() -> dict[str, str]:
    out = {}
    for label, mod in (("Microsoft 365 Backup", "m365"), ("VMware Backup", "vmware"), ("Proxmox Backup Server", "pbs")):
        try:
            m = __import__(f"cynthology.{mod}", fromlist=["config"])
            out[label] = m.config().get("share") or ""
        except Exception:  # noqa: BLE001
            pass
    return out


def _backup_rows(tasks: list[dict], read_status, gap_days) -> dict[str, list[dict]]:
    by: dict[str, list[dict]] = {}
    now = time.time()
    for t in tasks:
        st = read_status(t["id"])
        ok_at = st.get("succeeded") or (st.get("finished") if st.get("state") in ("success", "warning") else None)
        sch = t.get("schedule") or {}
        allowed = (gap_days(sch.get("days", [])) + 2) * 86400 if sch.get("enabled") else 8 * 86400
        dest = t.get("dest") or {}
        row = {"id": t["id"], "name": t["name"], "state": st.get("state") or "never", "last_success": ok_at,
               "overdue": not ok_at or now - ok_at > allowed, "scheduled": bool(sch.get("enabled")),
               "offsite": dest.get("type") in OFFSITE or bool(dest.get("buddy")), "dest": dest.get("type")}
        for src in t.get("sources", []):
            by.setdefault(src, []).append(row)
    return by


def assess(share: dict, snaps: dict, backups: list[dict], replicas: list[dict], cloud: list[dict]) -> tuple[str, list[str]]:
    """(level, reasons) for one shared folder (pure; unit tested)."""
    reasons = []
    good_backups = [b for b in backups if not b["overdue"]]
    good_replicas = [r for r in replicas if r.get("state") == "success"]
    copies = good_backups + good_replicas
    if not backups and not replicas:
        reasons.append("No backup: this data exists only on this NAS.")
        return "exposed", reasons
    if not copies:
        reasons.append("Every backup of it is failing or overdue.")
        return "exposed", reasons
    if any(b["overdue"] for b in backups):
        reasons.append("A backup is overdue: " + ", ".join(b["name"] for b in backups if b["overdue"]) + ".")
    if not any(b["offsite"] for b in good_backups) and not good_replicas:
        reasons.append("Every copy is in the same place as the NAS (a USB drive or folder here): a fire or theft takes both.")
    if not snaps.get("supported"):
        pass                                            # (encrypted or ext4: snapshots aren't possible - not a gap)
    elif snaps.get("schedule", "off") == "off":
        reasons.append("No scheduled snapshots: a mistake or ransomware can only be undone from the backup.")
    if any(c.get("direction") == "both" for c in cloud) and not copies:
        reasons.append("Two-way Cloud Sync is not a backup: deletions are copied too.")
    return ("good" if not reasons else "partial"), reasons


def fixes(level: str, reasons: list[str], snaps: dict) -> list[str]:
    """What the page offers to do about it: backup (a new task for this folder), offsite (a new task to
    somewhere else), snapshots (switch them on), overdue (open the backup tasks)."""
    out = []
    if level == "skipped":
        return ["unexempt"]
    if level == "exposed":
        out += ["backup", "exempt"]
    if any("same place" in r for r in reasons):
        out.append("offsite")
    if any("overdue" in r for r in reasons):
        out.append("overdue")
    if snaps.get("supported") and snaps.get("schedule", "off") == "off":
        out.append("snapshots")
    return out


def overview() -> list[dict]:
    from . import backup, cloudsync, repl, snapshots
    from . import shares as shares_mod
    by_backup = _backup_rows(backup.load_tasks(), backup.read_status, backup._gap_days)
    rep: dict[str, list[dict]] = {}
    for t in repl.load_tasks():
        if t.get("share"):
            st = repl.read_status(t["id"])
            rep.setdefault(t["share"], []).append({"name": f"Replica on {t.get('host') or 'another NAS'}", "state": st.get("state") or "never",
                                                   "last": st.get("finished")})
    cs: dict[str, list[dict]] = {}
    for t in cloudsync.load_tasks():
        cs.setdefault(t.get("share"), []).append({"name": t.get("name"), "direction": t.get("direction"),
                                                  "state": cloudsync.read_status(t["id"]).get("state") or "never"})
    out = []
    all_shares = [s for s in shares_mod.load() if not s.get("usb")]
    dests = destinations(all_shares, backup.load_tasks(), _products())
    skip = exempt()
    for s in all_shares:
        try:
            sup = snapshots.supported(s)
            lst = snapshots.list_snaps(s) if sup else []
        except Exception:  # noqa: BLE001
            sup, lst = False, []
        snaps = {"supported": sup, "schedule": s.get("snap_schedule") or "off", "count": len(lst),
                 "latest": int(snapshots.snap_time(lst[-1]).timestamp()) if lst else None,
                 "lock_days": int(s.get("snap_lock_days") or 0)}
        b, r, c = by_backup.get(s["name"], []), rep.get(s["name"], []), cs.get(s["name"], [])
        level, reasons = assess(s, snaps, b, r, c)
        held = dests.get(s["name"], [])
        if s["name"] in skip:
            x = skip[s["name"]]
            level, reasons = "skipped", ["Marked as not needing a backup" + (f": {x['reason']}" if x.get("reason") else ".")]
        elif held and level == "exposed":
            level, reasons = "copy", ["Holds backups (" + ", ".join(held) + "): it is itself a copy, so it isn't counted. "
                                      "For a second copy of those backups, back this folder up too."]
        out.append({"destination_of": held, "share": s["name"], "encrypted": bool(s.get("encrypted")), "recycle_bin": bool(s.get("recycle_bin", True)),
                    "snapshots": snaps, "backups": b, "replicas": r, "cloud": c, "level": level, "reasons": reasons, "fixes": fixes(level, reasons, snaps)})
    order = {"exposed": 0, "partial": 1, "good": 2, "copy": 3, "skipped": 4}
    return sorted(out, key=lambda x: (order[x["level"]], x["share"].lower()))


@router.get("")
def get_overview(_=Depends(require_admin)):
    return overview()


class Exempt(BaseModel):
    exempt: bool
    reason: str = Field("", max_length=200)


@router.put("/{share}/exempt")
def put_exempt(share: str, body: Exempt, _=Depends(require_admin)):
    from . import shares as shares_mod
    if not any(s["name"] == share for s in shares_mod.load()):
        raise HTTPException(404, "no such shared folder")
    d = exempt()
    if body.exempt:
        d[share] = {"reason": body.reason.strip(), "t": int(time.time())}
    else:
        d.pop(share, None)
    write_json(EXEMPT, d)
    return {"ok": True}
