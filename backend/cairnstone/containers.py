"""Container Manager: Docker containers, images, Compose projects and registry search.

Drives the `docker` CLI (JSON output) - no extra Python dependencies. Long operations (image pulls,
`compose up`) run as background jobs whose output the UI polls. Compose projects live in the
"docker" shared folder (<volume>/docker/<project>/compose.yaml), so snapshots and backups cover them.
Folder mappings made with the Run wizard are limited to shared folders.
"""
import json
import os
import re
import secrets
import shutil
import subprocess
import threading
import time
import urllib.parse
import urllib.request

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from . import shares as shares_mod
from .auth import require_admin
from .storage import load_pools
from .util import DEV, STATE_DIR, run, write_atomic, write_json

router = APIRouter(prefix="/api/containers", tags=["containers"])
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,62}\Z")
PROJECT_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,62}\Z")
IMAGE_RE = re.compile(r"^[a-z0-9][a-z0-9._/:@-]{0,254}\Z")
RESERVED_PORTS = {22: "SSH", 139: "SMB", 445: "SMB", 2049: "NFS", 3493: "UPS server", 5000: "Cairnstone", 5001: "Cairnstone"}


def docker(*args: str, timeout: int = 60, check: bool = True) -> str:
    try:
        r = subprocess.run(["docker", *args], capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError:
        raise HTTPException(503, "Docker is not installed")
    except subprocess.TimeoutExpired:
        raise HTTPException(504, "Docker did not answer in time")
    if check and r.returncode != 0:
        msg = (r.stderr or r.stdout).strip().splitlines()
        if msg and "Cannot connect to the Docker daemon" in msg[-1]:
            raise HTTPException(503, "The container engine is not running (Control Panel → File Services → Container engine)")
        raise HTTPException(400, msg[-1] if msg else f"docker {args[0]} failed")
    return r.stdout


def jlines(out: str) -> list[dict]:
    return [json.loads(line) for line in out.splitlines() if line.strip().startswith("{")]


# ---------- background jobs (pull, compose up, ...) ----------

JOBS: dict[str, dict] = {}
JOB_DIR = os.path.join(STATE_DIR, "jobs")


def start_job(title: str, cmd: list[str], cwd: str | None = None) -> str:
    """Run a long job (image pull, compose up, app install...) in its own systemd unit, so it keeps
    going when the web interface restarts (e.g. during a Cairnstone update). Output goes to a log
    file the page follows; the job can be found again after a restart."""
    jid = secrets.token_hex(4)
    os.makedirs(JOB_DIR, mode=0o700, exist_ok=True)
    log = os.path.join(JOB_DIR, f"{jid}.log")
    meta = {"id": jid, "title": title, "started": time.time()}
    with open(os.path.join(JOB_DIR, f"{jid}.json"), "w") as f:
        json.dump(meta, f)
    open(log, "w").close()
    if DEV:
        def work():
            with open(log, "a") as lf:
                rc = subprocess.run(cmd, cwd=cwd, stdout=lf, stderr=subprocess.STDOUT).returncode
            with open(log + ".rc", "w") as f:
                f.write(str(rc))
        threading.Thread(target=work, daemon=True).start()
    else:
        # the unit writes the exit code next to the log, so the result survives too
        script = 'cd "$1" && shift; "$@" >> "$LOG" 2>&1; echo $? > "$LOG.rc"'
        run(["systemd-run", f"--unit=cyn-job-{jid}", "--collect", f"--setenv=LOG={log}", "--description", f"Cairnstone: {title}",
             "sh", "-c", script, "sh", cwd or "/", *cmd])
    _clean_jobs()
    return jid


def _clean_jobs() -> None:
    try:
        for fn in os.listdir(JOB_DIR):
            p = os.path.join(JOB_DIR, fn)
            if time.time() - os.path.getmtime(p) > 7 * 86400:
                os.remove(p)
    except OSError:
        pass


def job_state(jid: str) -> dict | None:
    if not re.fullmatch(r"[0-9a-f]{8}", jid):
        return None
    try:
        meta = json.load(open(os.path.join(JOB_DIR, f"{jid}.json")))
    except (OSError, ValueError):
        return None
    log = os.path.join(JOB_DIR, f"{jid}.log")
    try:
        lines = open(log, errors="replace").read().splitlines()[-400:]
    except OSError:
        lines = []
    try:
        rc = int(open(log + ".rc").read().strip())
        state = "done" if rc == 0 else "failed"
        finished = os.path.getmtime(log + ".rc")
    except (OSError, ValueError):
        rc, finished = None, None
        alive = DEV or subprocess.run(["systemctl", "is-active", "--quiet", f"cyn-job-{jid}"]).returncode == 0
        state = "running" if alive or time.time() - meta["started"] < 5 else "failed"
    return {**meta, "state": state, "log": [ln.rstrip() for ln in lines], **({"finished": finished} if finished else {})}


def running_jobs() -> list[dict]:
    """The jobs still at work (id, title) - e.g. an app's install still downloading its images."""
    out = []
    try:
        names = os.listdir(JOB_DIR)
    except OSError:
        return out
    for fn in names:
        if not fn.endswith(".json") or os.path.exists(os.path.join(JOB_DIR, fn[:-5] + ".log.rc")):
            continue
        j = job_state(fn[:-5])
        if j and j["state"] == "running" and time.time() - j.get("started", 0) < 12 * 3600:
            out.append({"id": j["id"], "title": j["title"]})
    return out


@router.get("/jobs/{jid}")
def job(jid: str, _=Depends(require_admin)):
    j = job_state(jid)
    if not j:
        raise HTTPException(404, "no such job")
    return j


# ---------- overview / containers ----------

@router.get("/overview")
def overview(_=Depends(require_admin)):
    info = json.loads(docker("info", "--format", "{{json .}}"))
    return {"running": info.get("ContainersRunning", 0), "stopped": info.get("ContainersStopped", 0) + info.get("ContainersPaused", 0),
            "images": info.get("Images", 0), "version": info.get("ServerVersion"), "data_root": info.get("DockerRootDir"),
            "cpus": info.get("NCPU"), "memory": info.get("MemTotal")}


def _ports(raw: str) -> list[dict]:
    """'0.0.0.0:8080->80/tcp, [::]:8080->80/tcp' -> [{host: 8080, container: 80, proto: tcp}]"""
    out, seen = [], set()
    for m in re.finditer(r"(?:[\d.:\[\]]+:)?(\d+)->(\d+)/(\w+)", raw or ""):
        key = m.groups()
        if key not in seen:
            seen.add(key)
            out.append({"host": int(m.group(1)), "container": int(m.group(2)), "proto": m.group(3)})
    return out


def _labels(raw: str) -> dict:
    return dict(kv.split("=", 1) for kv in (raw or "").split(",") if "=" in kv)


@router.get("")
def containers(_=Depends(require_admin)):
    rows = jlines(docker("ps", "-a", "--no-trunc", "--format", "{{json .}}"))
    stats = {s["Name"]: s for s in jlines(docker("stats", "--no-stream", "--format", "{{json .}}", timeout=30, check=False))}
    out = []
    for c in rows:
        name = c["Names"].split(",")[0]
        lab = _labels(c.get("Labels", ""))
        st = stats.get(name, {})
        out.append({"id": c["ID"][:12], "name": name, "image": c["Image"], "state": c["State"], "status": c["Status"],
                    "ports": _ports(c.get("Ports", "")), "project": lab.get("com.docker.compose.project"),
                    "cpu": st.get("CPUPerc"), "mem": st.get("MemUsage"), "created": c.get("CreatedAt")})
    return sorted(out, key=lambda c: (c["state"] != "running", c["name"]))


def _cid(ref: str) -> str:
    if not NAME_RE.match(ref):
        raise HTTPException(400, "bad container name")
    return ref


@router.post("/c/{ref}/{action}")
def container_action(ref: str, action: str, _=Depends(require_admin)):
    if action not in ("start", "stop", "restart"):
        raise HTTPException(400, "unknown action")
    docker(action, _cid(ref), timeout=120)
    return {"ok": True}


@router.delete("/c/{ref}")
def remove(ref: str, _=Depends(require_admin)):
    docker("rm", "-f", _cid(ref), timeout=120)
    return {"ok": True}


@router.get("/c/{ref}/logs")
def logs(ref: str, tail: int = 300, _=Depends(require_admin)):
    r = subprocess.run(["docker", "logs", "--tail", str(min(max(tail, 10), 5000)), "--timestamps", _cid(ref)],
                       capture_output=True, text=True, timeout=30)
    return {"log": (r.stdout + r.stderr)[-200000:]}


def _secret(env: str) -> bool:
    """Hide values of variables whose NAME looks secret (DB_PASSWORD, API_KEY, GITHUB_TOKEN...)."""
    return bool(re.search(r"PASS|SECRET|TOKEN|KEY|CREDENTIAL|PRIVATE", env.split("=", 1)[0], re.I))


@router.get("/c/{ref}/details")
def details(ref: str, _=Depends(require_admin)):
    d = json.loads(docker("inspect", _cid(ref)))[0]
    cfg, hc = d.get("Config", {}), d.get("HostConfig", {})
    return {"name": d["Name"].lstrip("/"), "image": cfg.get("Image"), "created": d.get("Created"),
            "state": d.get("State", {}).get("Status"), "started": d.get("State", {}).get("StartedAt"),
            "restart": hc.get("RestartPolicy", {}).get("Name"), "network": hc.get("NetworkMode"),
            "env": [e if not _secret(e) else e.split("=", 1)[0] + "=••••••" for e in cfg.get("Env", [])],
            "mounts": [{"source": m.get("Source"), "target": m.get("Destination"), "rw": m.get("RW")} for m in d.get("Mounts", [])],
            "ports": [{"container": k, "host": [b.get("HostPort") for b in (v or [])]} for k, v in (d.get("NetworkSettings", {}).get("Ports") or {}).items()],
            "command": " ".join(cfg.get("Cmd") or [])}


# ---------- run a new container ----------

class PortMap(BaseModel):
    host: int
    container: int
    proto: str = "tcp"


class VolMap(BaseModel):
    share_path: str     # "<share>/<sub/folder>" inside a shared folder
    container: str
    readonly: bool = False


class RunSpec(BaseModel):
    image: str
    name: str
    ports: list[PortMap] = []
    volumes: list[VolMap] = []
    env: dict[str, str] = {}
    restart: str = "unless-stopped"
    network: str = "bridge"           # bridge | host
    command: str = ""


def used_host_ports() -> dict[int, str]:
    used = dict(RESERVED_PORTS)
    for c in jlines(docker("ps", "-a", "--format", "{{json .}}")):
        for p in _ports(c.get("Ports", "")):
            used[p["host"]] = f"container {c['Names']}"
    return used


def share_dir(share_path: str) -> str:
    parts = [p for p in share_path.strip("/").split("/") if p]
    if not parts or ".." in parts:
        raise HTTPException(400, f"bad folder: {share_path}")
    share = next((s for s in shares_mod.load() if s["name"] == parts[0]), None)
    if not share:
        raise HTTPException(400, f"folder mappings must be inside a shared folder ({parts[0]} isn't one)")
    path = os.path.join(share["path"], *parts[1:])
    os.makedirs(path, exist_ok=True)
    return path


@router.post("/run")
def run_container(body: RunSpec, _=Depends(require_admin)):
    if not IMAGE_RE.match(body.image):
        raise HTTPException(400, "bad image name")
    _cid(body.name)
    if body.restart not in ("no", "always", "unless-stopped", "on-failure"):
        raise HTTPException(400, "bad restart policy")
    if body.network not in ("bridge", "host"):
        raise HTTPException(400, "network must be bridge or host")
    args = ["run", "-d", "--name", body.name, "--restart", body.restart]
    if body.network == "host":
        args += ["--network", "host"]
    used = used_host_ports()
    for p in body.ports:
        if not (1 <= p.host <= 65535 and 1 <= p.container <= 65535) or p.proto not in ("tcp", "udp"):
            raise HTTPException(400, "ports must be 1-65535, tcp or udp")
        if p.host in used:
            raise HTTPException(409, f"port {p.host} is already used by {used[p.host]}")
        if body.network == "bridge":
            args += ["-p", f"{p.host}:{p.container}/{p.proto}"]
    for v in body.volumes:
        if not v.container.startswith("/") or ":" in v.container:
            raise HTTPException(400, f"container path must be absolute: {v.container}")
        args += ["-v", f"{share_dir(v.share_path)}:{v.container}{':ro' if v.readonly else ''}"]
    for k, val in body.env.items():
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", k):
            raise HTTPException(400, f"bad variable name {k}")
        args += ["-e", f"{k}={val}"]
    args.append(body.image)
    if body.command.strip():
        import shlex
        args += shlex.split(body.command)
    cid = docker(*args, timeout=600).strip()
    return {"ok": True, "id": cid[:12]}


# ---------- images ----------

@router.get("/images/list")
def images(_=Depends(require_admin)):
    in_use = {c["Image"] for c in jlines(docker("ps", "-a", "--format", "{{json .}}"))}
    out = []
    for i in jlines(docker("images", "--format", "{{json .}}")):
        ref = f"{i['Repository']}:{i['Tag']}" if i["Tag"] != "<none>" else i["ID"]
        out.append({"id": i["ID"], "repository": i["Repository"], "tag": i["Tag"], "ref": ref, "size": i["Size"],
                    "created": i.get("CreatedSince"), "in_use": ref in in_use or i["Repository"] in in_use})
    return out


class Pull(BaseModel):
    image: str


@router.post("/images/pull")
def pull(body: Pull, _=Depends(require_admin)):
    img = body.image.strip()
    if not IMAGE_RE.match(img):
        raise HTTPException(400, "bad image name (e.g. nginx:latest or ghcr.io/owner/app:1.2)")
    return {"job": start_job(f"Pull {img}", ["docker", "pull", img])}


@router.delete("/images/{ref:path}")
def remove_image(ref: str, _=Depends(require_admin)):
    if not IMAGE_RE.match(ref):
        raise HTTPException(400, "bad image")
    docker("rmi", ref, timeout=120)
    return {"ok": True}


@router.get("/registry/search")
def search(q: str, _=Depends(require_admin)):
    url = "https://hub.docker.com/v2/search/repositories/?" + urllib.parse.urlencode({"query": q, "page_size": 25})
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Cairnstone"}), timeout=15) as r:
            data = json.loads(r.read())
    except Exception as e:
        raise HTTPException(502, f"Docker Hub search failed: {e}")
    return [{"name": x["repo_name"], "description": x.get("short_description", ""), "stars": x.get("star_count", 0),
             "official": x.get("is_official", False), "pulls": x.get("pull_count", 0)} for x in data.get("results", [])]


# ---------- compose projects ----------

def projects_root(create: bool = False) -> str:
    share = next((s for s in shares_mod.load() if s["name"] == "docker"), None)
    if not share:
        if not create:
            return ""
        shares_mod.ensure_share("docker", [], "Container Manager projects (compose.yaml + data)")
        share = secure_projects_share()
    return share["path"]


def secure_projects_share() -> dict | None:
    """The docker share holds compose files that run as root: administrators only.
    (Older versions created it writable by @users - this also migrates those.)"""
    shares = shares_mod.load()
    share = next((s for s in shares if s["name"] == "docker"), None)
    if not share or DEV:
        return share
    admins = ["@cairnstone-admin"]
    if share.get("write_users") != admins or share.get("read_users"):
        old = dict(share)
        share.update(read_users=[], write_users=admins)
        shares_mod.write_configs(shares)
        shares_mod.apply_acls(share["path"], old, share)
    path = share["path"]
    if os.path.isdir(path):
        run(["chgrp", "cairnstone-admin", path], check=False)
        run(["chmod", "2770", path], check=False)      # (other users: no way in, not even over NFS/SFTP)
        run(["setfacl", "-x", "g:users,d:g:users", path], check=False)
    return share


def _project_dir(name: str) -> str:
    if not PROJECT_RE.match(name):
        raise HTTPException(400, "project name: lowercase letters, digits, '-' and '_'")
    root = projects_root()
    if not root:
        raise HTTPException(404, "no projects yet")
    return os.path.join(root, name)


@router.get("/projects/list")
def projects(_=Depends(require_admin)):
    root = projects_root()
    status = {p["Name"]: p for p in json.loads(docker("compose", "ls", "-a", "--format", "json") or "[]")}
    out = []
    for name in sorted(os.listdir(root)) if root and os.path.isdir(root) else []:
        f = os.path.join(root, name, "compose.yaml")
        if PROJECT_RE.match(name) and os.path.isfile(f):
            st = status.get(name, {})
            out.append({"name": name, "path": os.path.join(root, name), "status": st.get("Status", "not started")})
    return out


@router.get("/projects/{name}")
def get_project(name: str, _=Depends(require_admin)):
    d = _project_dir(name)
    try:
        return {"name": name, "yaml": open(os.path.join(d, "compose.yaml")).read()}
    except OSError:
        raise HTTPException(404, "no such project")


class Project(BaseModel):
    name: str
    yaml: str
    start: bool = True


@router.put("/projects/save")
def save_project(body: Project, _=Depends(require_admin)):
    if not PROJECT_RE.match(body.name):
        raise HTTPException(400, "project name: lowercase letters, digits, '-' and '_'")
    d = os.path.join(projects_root(create=True), body.name)
    if _holds_data(d):
        raise HTTPException(400, f"{body.name} keeps its data inside its container; changing its compose.yaml would recreate it and erase everything.")
    os.makedirs(d, exist_ok=True)
    f = os.path.join(d, "compose.yaml")
    with open(f + ".new", "w") as fh:
        fh.write(body.yaml)
    # let compose validate before replacing the working file
    r = subprocess.run(["docker", "compose", "-f", f + ".new", "-p", body.name, "config", "-q"], capture_output=True, text=True, cwd=d)
    if r.returncode != 0:
        os.remove(f + ".new")
        raise HTTPException(400, "compose.yaml is not valid: " + (r.stderr.strip().splitlines() or ["?"])[-1])
    os.replace(f + ".new", f)
    job_id = start_job(f"Build {body.name}", ["docker", "compose", "-p", body.name, "up", "-d", "--remove-orphans"], cwd=d) if body.start else None
    return {"ok": True, "path": d, "job": job_id}


def _holds_data(d: str) -> bool:
    try:
        return bool(json.load(open(os.path.join(d, ".cairnstone-app.json"))).get("holds_data"))
    except (OSError, ValueError):
        return False


@router.post("/projects/{name}/{action}")
def project_action(name: str, action: str, _=Depends(require_admin)):
    d = _project_dir(name)
    cmds = {"up": ["up", "-d", "--remove-orphans"], "down": ["down"], "restart": ["restart"],
            "update": None}
    if action not in cmds:
        raise HTTPException(400, "unknown action")
    if _holds_data(d):   # never remove/recreate a container that holds the app's data
        if action == "update":
            raise HTTPException(400, f"{name} keeps its data inside its container; recreating it would erase everything. "
                                     "Update it from inside the app instead.")
        cmds.update(down=["stop"], up=["up", "-d", "--no-recreate"])
    base = ["docker", "compose", "-p", name]
    if action == "update":   # pull newer images, then recreate what changed
        cmd = ["sh", "-c", f"{' '.join(base)} pull && {' '.join(base)} up -d --remove-orphans"]
    else:
        cmd = base + cmds[action]
    return {"job": start_job(f"{action} {name}", cmd, cwd=d)}


@router.get("/projects/{name}/logs")
def project_logs(name: str, _=Depends(require_admin)):
    d = _project_dir(name)
    r = subprocess.run(["docker", "compose", "-p", name, "logs", "--tail", "300", "--timestamps", "--no-color"],
                       capture_output=True, text=True, timeout=30, cwd=d)
    return {"log": (r.stdout + r.stderr)[-200000:]}


@router.delete("/projects/{name}")
def delete_project(name: str, delete_files: bool = False, _=Depends(require_admin)):
    d = _project_dir(name)
    subprocess.run(["docker", "compose", "-p", name, "down"], capture_output=True, cwd=d, timeout=300)
    if delete_files:
        shutil.rmtree(d, ignore_errors=True)
    return {"ok": True}


# ---------- settings: where Docker keeps its data ----------

DAEMON_JSON = "/etc/docker/daemon.json"
MOUNT_DROPIN = "/etc/systemd/system/docker.service.d/cairnstone-data-root.conf"


class DataRoot(BaseModel):
    pool_id: int


def _read_daemon_json() -> dict:
    try:
        with open(DAEMON_JSON) as f:
            cfg = json.load(f)
        return cfg if isinstance(cfg, dict) else {}
    except (OSError, ValueError):
        return {}


def _point_docker_at(root: str | None, mount: str | None, driver: str | None = None) -> None:
    """daemon.json data-root (None: Docker's default), and Docker only starts once that pool is mounted -
    otherwise it would fill the empty mount point folder on the boot disk."""
    cfg = _read_daemon_json()
    if root:
        cfg["data-root"] = root
    else:
        cfg.pop("data-root", None)
    if driver:
        cfg["storage-driver"] = driver
    os.makedirs("/etc/docker", exist_ok=True)
    write_json(DAEMON_JSON, cfg, indent=2)
    if mount:
        os.makedirs(os.path.dirname(MOUNT_DROPIN), exist_ok=True)
        write_atomic(MOUNT_DROPIN, "[Unit]\n# Docker keeps its data on this storage pool (Container Manager > Settings)\n"
                                   f"RequiresMountsFor={mount}\n")
    elif os.path.exists(MOUNT_DROPIN):
        os.remove(MOUNT_DROPIN)
    subprocess.run(["systemctl", "daemon-reload"], capture_output=True)


@router.post("/settings/data-root")
def set_data_root(body: DataRoot, _=Depends(require_admin)):
    """Move Docker's storage (images, containers, volumes) from the boot disk to a pool. While Docker is
    empty this is instant; otherwise the data is copied in a background job (containers stop meanwhile)."""
    info = json.loads(docker("info", "--format", "{{json .}}"))
    pool = next((p for p in load_pools() if p["id"] == body.pool_id), None)
    if not pool or not pool.get("mount") or (not DEV and not os.path.ismount(pool["mount"])):
        raise HTTPException(404, "no such pool, or it isn't available")
    root = os.path.join(pool["mount"], "@docker")
    current = info.get("DockerRootDir") or "/var/lib/docker"
    if os.path.realpath(current) == os.path.realpath(root):
        raise HTTPException(409, "Docker already keeps its data there")
    if info.get("Containers") or info.get("Images"):
        jid = start_job(f"Move container data to {pool['label']}",
                        ["python3", "-m", "cairnstone.containers", "move-data-root", current, root, pool["mount"]],
                        cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        return {"job": jid}
    if not DEV:
        backup = _read_daemon_json()
        os.makedirs(root, mode=0o710, exist_ok=True)
        _point_docker_at(root, pool["mount"])
        if not _restart_docker():
            # put the old configuration back so Docker keeps working
            write_json(DAEMON_JSON, backup, indent=2)
            if os.path.exists(MOUNT_DROPIN):
                os.remove(MOUNT_DROPIN)
            subprocess.run(["systemctl", "daemon-reload"], capture_output=True)
            _restart_docker()
            raise HTTPException(500, "Docker did not start with the new location - the change was undone")
    return {"ok": True, "data_root": root}


def _tree_size(path: str) -> int:
    r = subprocess.run(["du", "-sxB1", path], capture_output=True, text=True)
    try:
        return int(r.stdout.split()[0])
    except (IndexError, ValueError):
        return 0


def move_data_root(src: str, dst: str, mount: str) -> int:
    """Background job: stop Docker, copy its data to dst, start it from there, check that every image and
    container is still there, start the containers that were running, then delete the old copy. If anything
    goes wrong, Docker is started from the old location again and nothing is deleted."""
    def say(msg):
        print(msg, flush=True)

    def counts():
        i = json.loads(subprocess.run(["docker", "info", "--format", "{{json .}}"], capture_output=True, text=True).stdout or "{}")
        return i.get("DockerRootDir"), i.get("Images"), i.get("Containers"), i.get("Driver")

    if not os.path.ismount(mount):
        say(f"{mount} is not mounted")
        return 1
    _, images, containers, driver = counts()
    running = subprocess.run(["docker", "ps", "-q", "--no-trunc"], capture_output=True, text=True).stdout.split()
    need = _tree_size(src)
    st = os.statvfs(mount)
    if need and st.f_bavail * st.f_frsize < need * 1.1 + (1 << 30):
        say(f"Not enough space: {need / 1e9:.1f} GB needed, {st.f_bavail * st.f_frsize / 1e9:.1f} GB free on {mount}")
        return 1
    say(f"{images} images, {containers} containers, {need / 1e9:.1f} GB. Stopping Docker - containers stop until the move is done.")
    subprocess.run(["systemctl", "stop", "docker.socket", "docker.service"], capture_output=True)
    os.makedirs(dst, mode=0o710, exist_ok=True)
    say(f"Copying {src} to {dst} ...")
    r = subprocess.run(["rsync", "-aHAX", "--numeric-ids", "--delete", "--info=progress2", "--no-inc-recursive",
                        src.rstrip("/") + "/", dst.rstrip("/") + "/"])
    old_cfg = _read_daemon_json()
    old_dropin = open(MOUNT_DROPIN).read() if os.path.exists(MOUNT_DROPIN) else None
    ok = r.returncode == 0
    if ok:
        _point_docker_at(dst, mount, driver)
        ok = _restart_docker()
        if ok:
            now = counts()
            ok = os.path.realpath(now[0] or "") == os.path.realpath(dst) and now[1] == images and now[2] == containers
            if not ok:
                say(f"After the move Docker reports {now[1]} images and {now[2]} containers in {now[0]} - expected {images} and {containers}")
    else:
        say(f"Copying failed (rsync exit code {r.returncode})")
    if not ok:
        say("Undoing: Docker keeps using its old location; nothing was deleted there.")
        subprocess.run(["systemctl", "stop", "docker.socket", "docker.service"], capture_output=True)
        write_json(DAEMON_JSON, old_cfg, indent=2)
        if old_dropin is not None:
            write_atomic(MOUNT_DROPIN, old_dropin)
        elif os.path.exists(MOUNT_DROPIN):
            os.remove(MOUNT_DROPIN)
        subprocess.run(["systemctl", "daemon-reload"], capture_output=True)
        _restart_docker()
        shutil.rmtree(dst, ignore_errors=True)
        return 1
    for cid in running:
        st = subprocess.run(["docker", "inspect", "-f", "{{.State.Running}}", cid], capture_output=True, text=True).stdout.strip()
        if st == "false":
            subprocess.run(["docker", "start", cid], capture_output=True)
    say(f"Docker now runs from {dst}. Removing the old copy in {src} ...")
    shutil.rmtree(src, ignore_errors=True)
    say("Done.")
    return 0


def _restart_docker() -> bool:
    # a few quick restarts in a row trip systemd's start limit; clear it first
    subprocess.run(["systemctl", "reset-failed", "docker.service", "docker.socket"], capture_output=True)
    subprocess.run(["systemctl", "restart", "docker"], capture_output=True, timeout=120)
    for _ in range(20):
        if subprocess.run(["docker", "info"], capture_output=True, timeout=10).returncode == 0:
            return True
        time.sleep(1)
    return False


if __name__ == "__main__":
    import sys
    if len(sys.argv) == 5 and sys.argv[1] == "move-data-root":
        sys.exit(move_data_root(*sys.argv[2:]))
    sys.exit("usage: python3 -m cairnstone.containers move-data-root <from> <to> <pool mount>")
