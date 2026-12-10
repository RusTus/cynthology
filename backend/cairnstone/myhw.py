"""My hardware (Info Center): the owner's own photos of the case, the motherboard and the drive bays, with pins
placed on them - a pin per SATA port, fan or sensor - that show live values and light up when something is wrong.

A white-box PC has no bay lights, so when "SATA 9" reports errors the alert can point at the owner's photo and the
pin they put on that port. The photos are the owner's (we can't ship makers' pictures); they stay on the NAS.
"""
import json
import os
import re
import secrets
import time

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from .auth import require_admin
from .util import STATE_DIR, write_json

router = APIRouter(prefix="/api/myhardware", tags=["myhardware"])
DIR = os.path.join(STATE_DIR, "myhardware")
CFG = os.path.join(DIR, "pins.json")
PHOTOS = {"board": "Motherboard", "case": "Case", "bays": "Drive bays"}
MAX_PHOTO = 20 * 1024 * 1024
KINDS = ("sata", "card", "nvme", "fan", "temp", "note")
MAGIC = {b"\xff\xd8\xff": "jpg", b"\x89PNG\r\n\x1a\n": "png", b"RIFF": "webp"}
TYPES = {"jpg": "image/jpeg", "png": "image/png", "webp": "image/webp"}


def load() -> dict:
    try:
        cfg = json.load(open(CFG))
    except (OSError, ValueError):
        cfg = {}
    return {"photos": cfg.get("photos") or {}}


def save(cfg: dict) -> None:
    os.makedirs(DIR, exist_ok=True)
    write_json(CFG, cfg)


def sniff(head: bytes) -> str | None:
    for m, ext in MAGIC.items():
        if head.startswith(m) and (ext != "webp" or head[8:12] == b"WEBP"):
            return ext
    return None


def port_key(port: dict | None) -> str | None:
    """A drive's port as a pin binds to it: sata:9, card:3, nvme:1."""
    if not port or port.get("n") is None:
        return None
    kind = {"sata": "sata", "sas": "card", "scsi": "card", "nvme": "nvme"}.get(port.get("kind"))
    return f"{kind}:{port['n']}" if kind else None


def short(key: str) -> str:
    kind, _, n = key.partition(":")
    return {"sata": f"SATA {n}", "card": f"Card {n}", "nvme": f"M.2 {n}"}.get(kind, key)


def pins() -> list[dict]:
    """Every pin on every photo, with the photo it's on."""
    return [{**p, "photo": ph} for ph, v in load()["photos"].items() for p in v.get("pins", [])]


def pin_for(port: dict | None) -> dict | None:
    k = port_key(port)
    return next((p for p in pins() if k and p.get("bind") == k), None)


def where(name: str, port: dict | None = None) -> str:
    """'sdf (SATA 9)': the drive with the port it's plugged into."""
    from . import storage
    m = re.match(r"ata(\d+)", name)                 # (the kernel's own name for a SATA port: ata9.00)
    if m:
        return f"{name} (SATA {m[1]})"
    if port:
        k = port_key(port)
        return f"{name} ({short(k)})" if k else name
    base = re.sub(r"(?<=[a-z])\d+$|(?<=\d)p\d+$", "", name)      # sdf1 -> sdf, nvme0n1p2 -> nvme0n1
    try:
        d = next((d for d in storage.list_disks() if d["name"] == base), None)
    except Exception:  # noqa: BLE001
        d = None
    k = port_key(d and d.get("port"))
    return f"{name} ({short(k)})" if k else name


def hint(port: dict | None) -> str:
    p = pin_for(port)
    if not p:
        return ""
    return f" On your photo in Info Center > My hardware it's the pin \"{p.get('label') or short(p['bind'])}\"" \
           f" on the {PHOTOS.get(p['photo'], p['photo']).lower()}."


def _issues() -> dict:
    from .health import STATE_FILE
    try:
        return json.load(open(STATE_FILE))
    except (OSError, ValueError):
        return {}


def live() -> dict:
    """What the pins show: each port's drive (or empty), its alerts and temperature; fan speeds; CPU temperature."""
    from . import fans, storage
    issues = _issues()
    bad: dict[str, str] = {}
    for v in issues.values():
        for dn in v.get("drives") or ([v["drive"]] if v.get("drive") else []):
            lv = v.get("level", "warning")
            if bad.get(dn) != "critical":
                bad[dn] = lv
    ports = {}
    try:
        disks = storage.list_disks()
    except Exception:  # noqa: BLE001
        disks = []
    try:
        dt = fans.drive_temps()
    except Exception:  # noqa: BLE001
        dt = {}
    for d in disks:
        k = port_key(d.get("port"))
        if not k:
            continue
        t = dt.get(d["name"])
        ports[k] = {"drive": d["name"], "model": d.get("model"), "size": d.get("size"), "system": d.get("system"),
                    "port": (d.get("port") or {}).get("label"), "temp": t if isinstance(t, (int, float)) else None,
                    "asleep": d["name"] in dt and dt[d["name"]] is None,
                    "status": {"critical": "bad", "warning": "warn"}.get(bad.get(d["name"]), "ok"),
                    "alerts": [v["title"] for v in issues.values() if d["name"] in (v.get("drives") or [v.get("drive")])]}
    fl = {}
    try:
        for f in fans.fan_inputs():           # (every fan with a speed reading - controllable or not)
            fl[f["id"]] = {"label": f["label"], "rpm": fans.rpm(f["path"])}
    except Exception:  # noqa: BLE001
        pass
    try:
        tp = fans.temps(dt)
    except Exception:  # noqa: BLE001
        tp = {}
    return {"ports": ports, "fans": fl, "temps": {"cpu": tp.get("cpu"), "drive": tp.get("drive")}, "time": int(time.time())}


def _photo_path(pid: str) -> str | None:
    for ext in TYPES:
        p = os.path.join(DIR, f"{pid}.{ext}")
        if os.path.exists(p):
            return p
    return None


# ---------- API ----------

def _check(pid: str) -> None:
    if pid not in PHOTOS:
        raise HTTPException(404, "no such photo")


@router.get("")
def get_all(_=Depends(require_admin)):
    from . import sysinfo
    cfg = load()
    dmi = lambda k: (sysinfo._read(f"/sys/class/dmi/id/{k}") or "").strip()     # noqa: E731
    board = " ".join(x for x in (dmi("board_vendor"), dmi("board_name")) if x)
    case = " ".join(x for x in (dmi("sys_vendor"), dmi("product_name")) if x and "To be filled" not in x and "System" not in x)
    return {"photos": [{"id": k, "name": v, "has": bool(_photo_path(k)), "v": int(os.path.getmtime(_photo_path(k))) if _photo_path(k) else 0,
                        "pins": cfg["photos"].get(k, {}).get("pins", [])} for k, v in PHOTOS.items()],
            "board": board, "system": case, "live": live()}


@router.get("/live")
def get_live(_=Depends(require_admin)):
    return live()


@router.get("/photos/{pid}")
def get_photo(pid: str, _=Depends(require_admin)):
    _check(pid)
    p = _photo_path(pid)
    if not p:
        raise HTTPException(404, "no photo yet")
    return FileResponse(p, media_type=TYPES[p.rsplit(".", 1)[1]], headers={"Cache-Control": "private, max-age=300"})


@router.put("/photos/{pid}")
async def put_photo(pid: str, request: Request, _=Depends(require_admin)):
    """The photo as the raw request body (JPEG, PNG or WebP, up to 20 MB). Pins stay where they were."""
    _check(pid)
    os.makedirs(DIR, exist_ok=True)
    tmp = os.path.join(DIR, f".{pid}.{secrets.token_hex(4)}")
    size = 0
    try:
        with open(tmp, "wb") as f:
            async for chunk in request.stream():
                size += len(chunk)
                if size > MAX_PHOTO:
                    raise HTTPException(413, "the photo is bigger than 20 MB - a smaller one will do")
                f.write(chunk)
        with open(tmp, "rb") as f:
            ext = sniff(f.read(16))
        if not ext:
            raise HTTPException(400, "that isn't a JPEG, PNG or WebP picture")
        old = _photo_path(pid)
        os.replace(tmp, os.path.join(DIR, f"{pid}.{ext}"))
        if old and not old.endswith("." + ext):
            os.remove(old)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
    return {"ok": True}


@router.delete("/photos/{pid}")
def delete_photo(pid: str, _=Depends(require_admin)):
    _check(pid)
    p = _photo_path(pid)
    if p:
        os.remove(p)
    cfg = load()
    cfg["photos"].pop(pid, None)
    save(cfg)
    return {"ok": True}


class Pin(BaseModel):
    id: str = Field("", max_length=16)
    x: float = Field(ge=0, le=1)
    y: float = Field(ge=0, le=1)
    kind: str = Field(pattern="^(" + "|".join(KINDS) + ")$")
    bind: str = Field("", max_length=80)          # sata:9 / card:3 / nvme:1 / a fan id / cpu
    label: str = Field("", max_length=40)


class Pins(BaseModel):
    pins: list[Pin] = Field(max_length=64)


@router.put("/photos/{pid}/pins")
def put_pins(pid: str, body: Pins, _=Depends(require_admin)):
    _check(pid)
    out = []
    for p in body.pins:
        if p.kind in ("sata", "card", "nvme") and not re.fullmatch(rf"{p.kind}:\d{{1,3}}", p.bind):
            raise HTTPException(400, f"a {p.kind} pin needs a port number")
        out.append({**p.model_dump(), "id": p.id if re.fullmatch(r"[a-z0-9]{1,16}", p.id or "") else secrets.token_hex(4)})
    cfg = load()
    cfg["photos"].setdefault(pid, {})["pins"] = out
    save(cfg)
    return {"ok": True, "pins": out}
