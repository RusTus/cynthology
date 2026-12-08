"""Cairnstone Assistant: a chat about the NAS and your files, answered by a model running on this NAS (Ollama -
installed with the "Open WebUI + Ollama" app, listening on 127.0.0.1:11434 only). Nothing leaves the NAS.

The model never touches the system itself: it can only ask for read-only tools, each run here as the signed-in
user - search the files they may open, read one of them, list a folder, see the NAS's state (admins see health,
storage and drives; others see what they need). It can't change settings, delete, or run commands. For
administrators it can also *propose* one of a few safe changes (assistactions.py): shown as a card, carried out
only when they click Confirm, recorded in Settings History and undoable. The chat itself lives in the browser;
the NAS keeps no transcript.
"""
import json
import os
import socket
import time
import urllib.error
import urllib.request

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from . import assistactions, settings
from .auth import current_user, require_admin

router = APIRouter(prefix="/api/assistant", tags=["assistant"])
OLLAMA = os.environ.get("CYN_OLLAMA", "http://127.0.0.1:11434")
MAX_STEPS = 6
MAX_READ = 12_000              # characters of one file the model gets
PREFERRED = ("qwen2.5", "llama3.1", "llama3.2", "gemma2", "mistral")


def _ollama(path: str, body: dict | None = None, timeout: int = 15) -> dict:
    req = urllib.request.Request(OLLAMA + path, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json"}, method="POST" if body is not None else "GET")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read() or b"{}")


def models() -> list[str]:
    try:
        return sorted(m["name"] for m in _ollama("/api/tags").get("models", []) if "embed" not in m["name"])
    except (urllib.error.URLError, OSError, ValueError, TimeoutError):
        return []


def config() -> dict:
    c = settings.get("assistant") or {}
    return {"enabled": c.get("enabled", True), "model": c.get("model", ""), "everyone": c.get("everyone", True)}


def pick_model(available: list[str], wanted: str) -> str:
    """The chosen model if it's there, else the first of the preferred families, else any (pure; unit tested)."""
    if wanted in available:
        return wanted
    for fam in PREFERRED:
        for m in available:
            if m.startswith(fam):
                return m
    return available[0] if available else ""


# ---------- tools (each runs as the signed-in user) ----------

TOOLS = [
    {"type": "function", "function": {
        "name": "search_files", "description": "Search the user's files by name and content (documents' text is indexed). Returns paths with a snippet.",
        "parameters": {"type": "object", "properties": {"query": {"type": "string", "description": "words to look for"},
                                                        "kind": {"type": "string", "enum": ["", "document", "image", "video", "audio", "folder"]}},
                       "required": ["query"]}}},
    {"type": "function", "function": {
        "name": "read_file", "description": "Read the text of one file (documents, PDF, Office, text) by its path like 'Documents/lease.pdf'.",
        "parameters": {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]}}},
    {"type": "function", "function": {
        "name": "list_folder", "description": "List what is in a folder, e.g. 'Documents' or 'Documents/Taxes'. Use '' for the list of shared folders.",
        "parameters": {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]}}},
    {"type": "function", "function": {
        "name": "nas_status", "description": "The NAS's current state: health problems, storage pools (RAID, status, free space), drives, CPU, memory, uptime, software version.",
        "parameters": {"type": "object", "properties": {}}}},
]


def _tool_search(user: dict, query: str, kind: str = "") -> dict:
    from . import search
    try:
        r = search.search(q=query, type=kind or "", share="", limit=15, user=user)
    except HTTPException as e:
        return {"error": e.detail}
    if not r.get("indexed"):
        return {"error": "the search index isn't built yet (Control Panel > Indexing Service)"}
    return {"results": [{"path": x["path"], "size": x["size"], "modified": time.strftime("%Y-%m-%d", time.localtime(x["mtime"])),
                         "folder": x["dir"], "snippet": (x.get("snippet") or "").replace("[[", "").replace("]]", "")[:300]}
                        for x in r["results"]]}


def _tool_read(user: dict, path: str) -> dict:
    from . import files, safepath, search
    share, full = files.resolve(user, path)
    pfd, name = safepath.open_parent(os.path.realpath(share["path"]), full)
    try:
        st = safepath.lstat_at(pfd, name)
        if st is None or not __import__("stat").S_ISREG(st.st_mode):
            return {"error": "not a file"}
        text = search.extract(pfd, name, os.path.splitext(name)[1].lower(), st.st_size, 50)
    finally:
        os.close(pfd)
    if not text:
        return {"error": "no text could be read from this file (images, videos and very large files aren't read)"}
    return {"path": path, "text": text[:MAX_READ], "truncated": len(text) > MAX_READ}


def _tool_list(user: dict, path: str) -> dict:
    from . import files, safepath, shares
    import stat
    if not path.strip("/"):
        out = [{"name": s["name"], "access": files.access(user, s)} for s in shares.load() if not s.get("usb") and files.access(user, s)]
        if shares.home_path(user["user"]):
            out.append({"name": "home", "access": "rw"})
        return {"shared_folders": out}
    share, full = files.resolve(user, path)
    fd = safepath.open_dir(os.path.realpath(share["path"]), full)
    try:
        items = []
        for n in sorted(safepath.listdir_now(fd))[:200]:
            if n.startswith(("#recycle", "@eaDir", ".")):
                continue
            s = safepath.lstat_at(fd, n)
            if s is not None:
                items.append({"name": n, "folder": stat.S_ISDIR(s.st_mode), "size": s.st_size if stat.S_ISREG(s.st_mode) else None,
                              "modified": time.strftime("%Y-%m-%d", time.localtime(s.st_mtime))})
    finally:
        os.close(fd)
    return {"path": path, "items": items}


def _tool_status(user: dict) -> dict:
    import psutil
    from . import health, storage
    out = {"name": socket.gethostname(), "version": _version(),
           "uptime_hours": round((time.time() - psutil.boot_time()) / 3600, 1),
           "cpu_percent": psutil.cpu_percent(interval=0.3), "memory_percent": psutil.virtual_memory().percent}
    try:
        out["storage_pools"] = [{"name": p["label"], "raid": p["raid"], "status": p["status"],
                                 "used_gb": round(p["used"] / 1e9), "total_gb": round(p["total"] / 1e9)} for p in storage.pools(_=None)]
    except Exception:  # noqa: BLE001
        pass
    if user.get("admin"):
        try:
            out["health_problems"] = [{"level": i["level"], "title": i["title"], "detail": i["detail"]} for i in health.collect().values()]
        except Exception:  # noqa: BLE001
            pass
        try:
            out["drives"] = [{k: d.get(k) for k in ("name", "model", "size", "temp", "smart", "system")} for d in storage.list_disks()]
        except Exception:  # noqa: BLE001
            pass
    return out


def _version() -> str:
    try:
        return open("/etc/cynthology-release").read().strip()
    except OSError:
        return "dev"


def run_tool(user: dict, name: str, args: dict) -> dict:
    try:
        if name == "search_files":
            return _tool_search(user, str(args.get("query", ""))[:200], str(args.get("kind", ""))[:20])
        if name == "read_file":
            return _tool_read(user, str(args.get("path", ""))[:1000])
        if name == "list_folder":
            return _tool_list(user, str(args.get("path", ""))[:1000])
        if name == "nas_status":
            return _tool_status(user)
        return {"error": f"unknown tool {name}"}
    except HTTPException as e:
        return {"error": e.detail}
    except OSError as e:
        return {"error": str(e)}


def system_prompt(user: dict) -> str:
    who = "an administrator" if user.get("admin") else "a user"
    return (f"You are the assistant built into Cairnstone, the operating system of the NAS '{socket.gethostname()}'. "
            f"You are talking with {user['user']}, {who} of this NAS. Today is {time.strftime('%A %Y-%m-%d')}.\n"
            "Answer from facts: use the tools to look things up - files with search_files / list_folder / read_file, "
            "the NAS itself with nas_status - rather than guessing. Mention the paths of files you used. "
            "If something isn't found, say so. You can't change settings, move or delete files, or run anything yourself"
            + (". You may suggest ONE fitting change with propose_action when it would really help (e.g. a pool without "
               "snapshots, a backup that failed): the user sees a Confirm button - never say you did it, say you've "
               "suggested it. Only suggest what the facts you looked up support. For anything else"
               if user.get("admin") else "") +
            " - say what the user could do instead (e.g. which Control Panel page). "
            "Be brief and plain. Answer in the language the user writes in.")


# ---------- API ----------

class Msg(BaseModel):
    role: str = Field(pattern="^(user|assistant)$")
    content: str = Field(max_length=20_000)


class Chat(BaseModel):
    messages: list[Msg] = Field(min_length=1, max_length=40)


@router.get("")
def get_status(user=Depends(current_user)):
    c = config()
    avail = models()
    return {"enabled": c["enabled"] and (c["everyone"] or user.get("admin")), "admin": bool(user.get("admin")),
            "ollama": bool(avail) or _ollama_up(), "models": avail, "model": pick_model(avail, c["model"]),
            "everyone": c["everyone"], "switched_on": c["enabled"]}


def _ollama_up() -> bool:
    try:
        _ollama("/api/version", timeout=3)
        return True
    except (urllib.error.URLError, OSError, ValueError, TimeoutError):
        return False


class Settings(BaseModel):
    enabled: bool
    model: str = Field("", max_length=100)
    everyone: bool = True


@router.put("/settings")
def put_settings(body: Settings, _=Depends(require_admin)):
    settings.update(assistant=body.model_dump())
    return {"ok": True}


@router.post("/chat")
def chat(body: Chat, user=Depends(current_user)):
    c = config()
    if not c["enabled"] or not (c["everyone"] or user.get("admin")):
        raise HTTPException(403, "the assistant is switched off (Control Panel > Assistant)")
    model = pick_model(models(), c["model"])
    if not model:
        raise HTTPException(409, "no AI model is installed yet - install 'Open WebUI + Ollama' in Package Center > Apps")
    msgs = [{"role": "system", "content": system_prompt(user)}] + [m.model_dump() for m in body.messages[-20:]]
    used, proposals = [], []
    tools = TOOLS + ([assistactions.TOOL] if user.get("admin") else [])
    for _ in range(MAX_STEPS):
        try:
            r = _ollama("/api/chat", {"model": model, "messages": msgs, "tools": tools, "stream": False,
                                      "options": {"num_ctx": 16384, "temperature": 0.3}}, timeout=900)
        except (urllib.error.URLError, OSError, TimeoutError) as e:
            raise HTTPException(502, f"the AI model didn't answer: {getattr(e, 'reason', e)}")
        m = r.get("message") or {}
        calls = m.get("tool_calls") or []
        if not calls:
            return {"reply": (m.get("content") or "").strip(), "model": model, "used": used, "proposals": proposals}
        msgs.append({"role": "assistant", "content": m.get("content") or "", "tool_calls": calls})
        for call in calls[:4]:
            fn = call.get("function") or {}
            args = fn.get("arguments") or {}
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except ValueError:
                    args = {}
            args = args if isinstance(args, dict) else {}
            if fn.get("name") == "propose_action":
                result = _propose(user, args, proposals)
            else:
                result = run_tool(user, fn.get("name", ""), args)
            used.append({"tool": fn.get("name", ""), "args": {k: str(v)[:100] for k, v in (args or {}).items()} if isinstance(args, dict) else {},
                         "ok": "error" not in result})
            msgs.append({"role": "tool", "content": json.dumps(result, default=str)[:20_000], "tool_name": fn.get("name", "")})
    return {"reply": "I looked several things up but couldn't finish - please ask a narrower question.", "model": model, "used": used,
            "proposals": proposals}


def _propose(user: dict, args: dict, proposals: list) -> dict:
    if len(proposals) >= 3:
        return {"error": "three suggestions is enough for one answer"}
    if any(p["action"] == args.get("action") and p.get("params") == args.get("params") for p in proposals):
        return {"error": "already suggested"}
    try:
        p = assistactions.propose(user, str(args.get("action", "")), args.get("params") or {}, str(args.get("why", "")))
    except HTTPException as e:
        return {"error": e.detail}
    proposals.append({**p, "params": args.get("params") or {}})
    return {"suggested": p["title"], "note": "shown to the user with a Confirm button - nothing has happened yet"}


@router.post("/actions/{pid}")
async def confirm_action(pid: str, request: Request, user=Depends(require_admin)):
    """The administrator clicked Confirm: re-check the suggestion against the NAS as it is now, then carry it out
    as their own request(s) through the normal API."""
    from starlette.concurrency import run_in_threadpool
    from . import settingshistory
    p = assistactions.take(pid, user)
    preview, reqs = await run_in_threadpool(assistactions.plan, p)
    start = time.time()
    await _send(request, reqs)
    entry = next((e for e in reversed(await run_in_threadpool(settingshistory.entries))
                  if e.get("time", 0) >= int(start) - 1 and e.get("user") == user["user"] and e.get("note")), None)
    undo = assistactions.remember(user, preview["title"], preview.get("inverse"),
                                  entry["id"] if entry and preview.get("undo") else None,
                                  assistactions.FILES.get(p["action"])) if preview.get("undo") else None
    return {"ok": True, "title": preview["title"], "undo": undo, "history": entry["id"] if entry else None}


@router.post("/undo/{uid}")
async def undo_action(uid: str, request: Request, user=Depends(require_admin)):
    """Undo a confirmed suggestion: put the earlier setting back (or undo its Settings History entry)."""
    d = assistactions.take_done(uid, user)
    if d["inverse"]:
        await _send(request, d["inverse"])
        return {"ok": True}
    body = {"files": d["files"]} if d.get("files") else {}
    return await _send(request, [("POST", f"/api/settings-history/{d['history']}/undo", body)])


async def _send(request: Request, reqs: list) -> dict:
    res = {}
    for method, path, body in reqs:
        status, res = await assistactions.call(request.app, method, path, body, request.headers.get("authorization", ""))
        if status >= 400:
            raise HTTPException(status if status < 500 else 502, res.get("detail") or f"{path}: error {status}")
    return res
