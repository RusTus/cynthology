"""Control Panel > Indexing Service: when the background indexers (Universal Search, Photos) may run.

Both indexers are started hourly by their timers. With an indexing window set (e.g. 01:00-06:00), a timer
run outside the window does nothing - the NAS stays quiet during the day. Anything started by hand
(Re-index, Photos' refresh, changed settings) runs right away: those call request_now() first.
"""
import datetime
import os
import time

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from . import settings
from .auth import require_admin
from .util import STATE_DIR

router = APIRouter(prefix="/api/indexing", tags=["indexing"])
NOW_FILE = os.path.join(STATE_DIR, "index-now")
MANUAL_GRACE = 15 * 60          # a start asked for in the last 15 minutes counts as by hand


def window() -> dict:
    w = settings.get("index_window") or {}
    return {"enabled": bool(w.get("enabled")), "start": w.get("start", "01:00"), "end": w.get("end", "06:00")}


def in_window(now: datetime.time, start: str, end: str) -> bool:
    """now within [start, end) - a window may run past midnight, e.g. 22:00-06:00 (pure; unit tested)."""
    s = datetime.time.fromisoformat(start)
    e = datetime.time.fromisoformat(end)
    if s == e:
        return True
    return s <= now < e if s < e else (now >= s or now < e)


def request_now() -> None:
    """The next index run was asked for by someone: it runs even outside the window."""
    with open(NOW_FILE, "w") as f:
        f.write(str(int(time.time())))


def may_run(now: datetime.datetime | None = None) -> bool:
    """Called by the indexers when they start."""
    w = window()
    if not w["enabled"]:
        return True
    try:
        if time.time() - os.path.getmtime(NOW_FILE) < MANUAL_GRACE:
            return True
    except OSError:
        pass
    now = now or datetime.datetime.now()
    return in_window(now.time(), w["start"], w["end"])


class Window(BaseModel):
    enabled: bool = False
    start: str = "01:00"
    end: str = "06:00"


@router.get("")
def get_indexing(_=Depends(require_admin)):
    return {"window": window()}


@router.put("")
def put_indexing(body: Window, _=Depends(require_admin)):
    for t in (body.start, body.end):
        try:
            datetime.time.fromisoformat(t)
        except ValueError:
            raise HTTPException(400, "times look like 01:00")
    if len(body.start) != 5 or len(body.end) != 5:
        raise HTTPException(400, "times look like 01:00")
    settings.update(index_window=body.model_dump())
    return {"window": window()}
