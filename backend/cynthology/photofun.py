"""Have fun with a photo: change it by saying what to do ("put a cowboy hat on him", "make it snow", "restore this old
photo") or make a picture from words - with free AI models running in the Image generator app (ComfyUI), on this NAS.

- The photo never leaves the NAS. ComfyUI gets a copy for the moment it works on it; that copy, the picture it makes
  and ComfyUI's note of the job are deleted as soon as the picture is back.
- The original is never changed: the result is a new picture next to it ("<name> - <what was asked>.png").
- One picture at a time (one graphics card); everyone's requests wait their turn.
- The models are fetched by Cairnstone the first time (from Hugging Face, the usual home of open AI models), into the
  Image generator app's folder: FLUX.2 klein 4B (Apache 2.0, ~12 GB: runs on a 6 GB card, or slowly without one) and,
  optionally, Qwen-Image-Edit 2511 (Apache 2.0, ~31 GB: the best edits; wants a 16 GB card and 32 GB of memory).
"""
import json
import os
import re
import secrets
import shutil
import stat
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from . import files, safepath
from .auth import require_admin
from .privileges import require_app
from .util import DEV

router = APIRouter(prefix="/api/photofun", tags=["photofun"])
FILES_USER = require_app("files")
COMFY = os.environ.get("CYN_COMFY", "http://127.0.0.1:8188")
HF = "https://huggingface.co"
PHOTO_EXT = (".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff", ".heic", ".heif")
MAX_SOURCE = 80 << 20
MAX_WAITING = 3                       # (per person)

# folder under ComfyUI/models, file name, where from, bytes (to check the download)
MODELS = {
    "klein": {
        "name": "FLUX.2 klein 4B", "licence": "Apache 2.0 (any use)", "card_gb": 6, "seconds": {"gpu": 20, "cpu": 600},
        "what": "Quick and good: changes photos and makes pictures from words. Fine on a 6 GB graphics card.",
        "files": [
            ("diffusion_models", "flux-2-klein-4b-fp8.safetensors",
             f"{HF}/black-forest-labs/FLUX.2-klein-4b-fp8/resolve/main/flux-2-klein-4b-fp8.safetensors"),
            ("text_encoders", "qwen_3_4b.safetensors",
             f"{HF}/Comfy-Org/z_image_turbo/resolve/main/split_files/text_encoders/qwen_3_4b.safetensors"),
            ("vae", "flux2-vae.safetensors", f"{HF}/Comfy-Org/flux2-klein-4B/resolve/main/split_files/vae/flux2-vae.safetensors"),
        ],
        "gb": 11.6,
    },
    "qwen": {
        "name": "Qwen-Image-Edit 2511", "licence": "Apache 2.0 (any use)", "card_gb": 16, "seconds": {"gpu": 60, "cpu": 3600},
        "what": "The best at changing photos (people stay themselves; good with two photos). Wants a 16 GB graphics card and 32 GB of memory.",
        "files": [
            ("diffusion_models", "qwen_image_edit_2511_fp8mixed.safetensors",
             f"{HF}/Comfy-Org/Qwen-Image-Edit_ComfyUI/resolve/main/split_files/diffusion_models/qwen_image_edit_2511_fp8mixed.safetensors"),
            ("text_encoders", "qwen_2.5_vl_7b_fp8_scaled.safetensors",
             f"{HF}/Comfy-Org/Qwen-Image_ComfyUI/resolve/main/split_files/text_encoders/qwen_2.5_vl_7b_fp8_scaled.safetensors"),
            ("vae", "qwen_image_vae.safetensors", f"{HF}/Comfy-Org/Qwen-Image_ComfyUI/resolve/main/split_files/vae/qwen_image_vae.safetensors"),
            ("loras", "Qwen-Image-Edit-2511-Lightning-4steps-V1.0-bf16.safetensors",
             f"{HF}/lightx2v/Qwen-Image-Edit-2511-Lightning/resolve/main/Qwen-Image-Edit-2511-Lightning-4steps-V1.0-bf16.safetensors"),
        ],
        "gb": 31.0,
    },
}

IDEAS = [
    "Put a cowboy hat on him",
    "Make it look like a watercolour painting",
    "Turn it into an old 1950s postcard",
    "Make it snow",
    "Restore this old photo: remove the scratches and dust, fix the faded colours",
    "Colourise this black and white photo",
    "Make it look like a 3D cartoon",
    "Put us on a tropical beach at sunset",
    "Make it look like a painting by Van Gogh",
    "Turn it into a comic book drawing",
]


# ---------- where things are ----------

def comfy_root() -> str:
    """The Image generator app's ComfyUI folder ("" when it isn't installed)."""
    if DEV:
        return os.path.abspath("./.cyn-state/comfyui/ComfyUI")
    from . import apps
    if apps._install_meta("comfyui") is None:
        return ""
    return os.path.join(apps._app_dir("comfyui"), "storage", "ComfyUI")


def have_model(key: str, root: str | None = None) -> bool:
    root = comfy_root() if root is None else root
    return bool(root) and all(os.path.isfile(os.path.join(root, "models", sub, name)) for sub, name, _u in MODELS[key]["files"])


def graphics_card() -> dict:
    """{"name", "gb"} of the NVIDIA card ({} without one, or without its driver)."""
    if DEV:
        return {"name": "NVIDIA GeForce RTX 2060", "gb": 6}
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=10).stdout.strip().splitlines()
        name, mb = out[0].rsplit(",", 1)
        return {"name": name.strip(), "gb": round(int(mb) / 1024)}
    except (OSError, IndexError, ValueError, subprocess.SubprocessError):
        return {}


def suggest(card: dict, have: dict) -> str:
    """Which model to use (pure; unit tested): the best one there is that suits the card."""
    if have.get("qwen") and card.get("gb", 0) >= MODELS["qwen"]["card_gb"]:
        return "qwen"
    if have.get("klein"):
        return "klein"
    return "qwen" if have.get("qwen") else ""


# ---------- getting the models ----------

_dl: dict = {}            # key -> {"done": bytes, "total": bytes, "error": "", "busy": bool}
_dl_lock = threading.Lock()


def _fetch(url: str, dest: str, progress) -> None:
    """Download url to dest (via dest.part, carrying on where an earlier try stopped)."""
    part = dest + ".part"
    have = os.path.getsize(part) if os.path.exists(part) else 0
    req = urllib.request.Request(url, headers={"Range": f"bytes={have}-"} if have else {})
    with urllib.request.urlopen(req, timeout=60) as r:
        if have and r.status != 206:
            have = 0                                   # (no resuming: from the start)
        total = have + int(r.headers.get("Content-Length") or 0)
        progress(have, total)
        with open(part, "ab" if have else "wb") as f:
            while True:
                chunk = r.read(1 << 20)
                if not chunk:
                    break
                f.write(chunk)
                have += len(chunk)
                progress(have, total)
    if total and os.path.getsize(part) != total:
        raise RuntimeError("the download was cut short - try again")
    os.replace(part, dest)


def download(key: str) -> None:
    root = comfy_root()
    st = _dl[key]
    try:
        files_ = [(s, n, u) for s, n, u in MODELS[key]["files"] if not os.path.isfile(os.path.join(root, "models", s, n))]
        sizes: dict = {}
        for sub, name, url in files_:
            d = os.path.join(root, "models", sub)
            os.makedirs(d, exist_ok=True)

            def progress(done, total, name=name):
                sizes[name] = (done, total)
                st["done"] = sum(a for a, _b in sizes.values())
                st["total"] = max(st["total"], sum(b for _a, b in sizes.values()))
            _fetch(url, os.path.join(d, name), progress)
        st["error"] = ""
    except Exception as e:  # noqa: BLE001
        st["error"] = str(e)[:300]
    finally:
        st["busy"] = False


@router.post("/models/{key}")
def get_model(key: str, _=Depends(require_admin)):
    if key not in MODELS:
        raise HTTPException(404, "no such model")
    if not comfy_root():
        raise HTTPException(409, "install the Image generator app (ComfyUI) in Package Center first")
    with _dl_lock:
        if _dl.get(key, {}).get("busy"):
            return {"ok": True}
        _dl[key] = {"done": 0, "total": int(MODELS[key]["gb"] * 1e9), "error": "", "busy": True}
    if DEV:
        _dl[key].update(busy=False, done=_dl[key]["total"])
        for sub, name, _u in MODELS[key]["files"]:
            os.makedirs(os.path.join(comfy_root(), "models", sub), exist_ok=True)
            open(os.path.join(comfy_root(), "models", sub, name), "a").close()
        return {"ok": True}
    threading.Thread(target=download, args=(key,), name=f"photofun-{key}", daemon=True).start()
    return {"ok": True}


# ---------- the pictures ComfyUI is asked to make (its "API format": node id -> class and inputs) ----------

def graph_klein(prompt: str, images: list[str], seed: int, size: tuple[int, int] | None = None) -> dict:
    """FLUX.2 klein 4B (distilled: 4 steps). images: the uploaded photos (none: a picture from words, size w x h)."""
    g = {
        "unet": {"class_type": "UNETLoader", "inputs": {"unet_name": "flux-2-klein-4b-fp8.safetensors", "weight_dtype": "default"}},
        "clip": {"class_type": "CLIPLoader", "inputs": {"clip_name": "qwen_3_4b.safetensors", "type": "flux2", "device": "default"}},
        "vae": {"class_type": "VAELoader", "inputs": {"vae_name": "flux2-vae.safetensors"}},
        "pos": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt, "clip": ["clip", 0]}},
        "neg": {"class_type": "ConditioningZeroOut", "inputs": {"conditioning": ["pos", 0]}},
        "noise": {"class_type": "RandomNoise", "inputs": {"noise_seed": seed}},
        "sampler": {"class_type": "KSamplerSelect", "inputs": {"sampler_name": "euler"}},
    }
    pos, neg = ["pos", 0], ["neg", 0]
    if images:
        for i, name in enumerate(images):
            g[f"load{i}"] = {"class_type": "LoadImage", "inputs": {"image": name}}
            g[f"scale{i}"] = {"class_type": "ImageScaleToTotalPixels",
                              "inputs": {"image": [f"load{i}", 0], "upscale_method": "lanczos", "megapixels": 1.0, "resolution_steps": 1}}
            g[f"lat{i}"] = {"class_type": "VAEEncode", "inputs": {"pixels": [f"scale{i}", 0], "vae": ["vae", 0]}}
            g[f"rpos{i}"] = {"class_type": "ReferenceLatent", "inputs": {"conditioning": pos, "latent": [f"lat{i}", 0]}}
            g[f"rneg{i}"] = {"class_type": "ReferenceLatent", "inputs": {"conditioning": neg, "latent": [f"lat{i}", 0]}}
            pos, neg = [f"rpos{i}", 0], [f"rneg{i}", 0]
        g["size"] = {"class_type": "GetImageSize", "inputs": {"image": ["scale0", 0]}}
        w, h = ["size", 0], ["size", 1]
    else:
        w, h = size or (1024, 1024)
    g["sigmas"] = {"class_type": "Flux2Scheduler", "inputs": {"steps": 4, "width": w, "height": h}}
    g["empty"] = {"class_type": "EmptyFlux2LatentImage", "inputs": {"width": w, "height": h, "batch_size": 1}}
    g["guider"] = {"class_type": "CFGGuider", "inputs": {"model": ["unet", 0], "positive": pos, "negative": neg, "cfg": 1.0}}
    g["sample"] = {"class_type": "SamplerCustomAdvanced", "inputs": {"noise": ["noise", 0], "guider": ["guider", 0], "sampler": ["sampler", 0],
                                                                     "sigmas": ["sigmas", 0], "latent_image": ["empty", 0]}}
    g["decode"] = {"class_type": "VAEDecode", "inputs": {"samples": ["sample", 0], "vae": ["vae", 0]}}
    g["save"] = {"class_type": "SaveImage", "inputs": {"images": ["decode", 0], "filename_prefix": "cyn-fun/out"}}
    return g


def graph_qwen(prompt: str, images: list[str], seed: int) -> dict:
    """Qwen-Image-Edit 2511 with its Lightning add-on (4 steps), as in ComfyUI's own template."""
    g = {
        "unet": {"class_type": "UNETLoader", "inputs": {"unet_name": "qwen_image_edit_2511_fp8mixed.safetensors", "weight_dtype": "default"}},
        "shift": {"class_type": "ModelSamplingAuraFlow", "inputs": {"model": ["unet", 0], "shift": 3.1}},
        "norm": {"class_type": "CFGNorm", "inputs": {"model": ["shift", 0], "strength": 1.0}},
        "lora": {"class_type": "LoraLoaderModelOnly", "inputs": {"model": ["norm", 0], "strength_model": 1.0,
                                                                 "lora_name": "Qwen-Image-Edit-2511-Lightning-4steps-V1.0-bf16.safetensors"}},
        "clip": {"class_type": "CLIPLoader", "inputs": {"clip_name": "qwen_2.5_vl_7b_fp8_scaled.safetensors", "type": "qwen_image", "device": "default"}},
        "vae": {"class_type": "VAELoader", "inputs": {"vae_name": "qwen_image_vae.safetensors"}},
    }
    enc_pos = {"clip": ["clip", 0], "vae": ["vae", 0], "prompt": prompt}
    enc_neg = {"clip": ["clip", 0], "vae": ["vae", 0], "prompt": ""}
    for i, name in enumerate(images[:3]):
        g[f"load{i}"] = {"class_type": "LoadImage", "inputs": {"image": name}}
        g[f"scale{i}"] = {"class_type": "FluxKontextImageScale", "inputs": {"image": [f"load{i}", 0]}}
        enc_pos[f"image{i + 1}"] = enc_neg[f"image{i + 1}"] = [f"scale{i}", 0]
    g["pos"] = {"class_type": "TextEncodeQwenImageEditPlus", "inputs": enc_pos}
    g["neg"] = {"class_type": "TextEncodeQwenImageEditPlus", "inputs": enc_neg}
    g["mpos"] = {"class_type": "FluxKontextMultiReferenceLatentMethod", "inputs": {"conditioning": ["pos", 0], "reference_latents_method": "index_timestep_zero"}}
    g["mneg"] = {"class_type": "FluxKontextMultiReferenceLatentMethod", "inputs": {"conditioning": ["neg", 0], "reference_latents_method": "index_timestep_zero"}}
    g["latent"] = {"class_type": "VAEEncode", "inputs": {"pixels": ["scale0", 0], "vae": ["vae", 0]}}
    g["sample"] = {"class_type": "KSampler", "inputs": {"model": ["lora", 0], "seed": seed, "steps": 4, "cfg": 1.0, "sampler_name": "euler",
                                                        "scheduler": "simple", "positive": ["mpos", 0], "negative": ["mneg", 0],
                                                        "latent_image": ["latent", 0], "denoise": 1.0}}
    g["decode"] = {"class_type": "VAEDecode", "inputs": {"samples": ["sample", 0], "vae": ["vae", 0]}}
    g["save"] = {"class_type": "SaveImage", "inputs": {"images": ["decode", 0], "filename_prefix": "cyn-fun/out"}}
    return g


# ---------- talking to ComfyUI (on this NAS: never through a proxy) ----------

_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _call(path: str, data: bytes | None = None, ctype: str = "application/json", timeout: float = 30) -> bytes:
    req = urllib.request.Request(COMFY + path, data=data, headers={"Content-Type": ctype} if data is not None else {},
                                 method="POST" if data is not None else "GET")
    try:
        with _opener.open(req, timeout=timeout) as r:
            return r.read(200 << 20)
    except urllib.error.HTTPError as e:
        body = e.read(20000).decode("utf-8", "replace")
        try:
            j = json.loads(body)
            msg = (j.get("error") or {}).get("message") or ""
            details = [f"{v.get('class_type', '')}: {x.get('message', '')} {x.get('details', '')}".strip()
                       for v in (j.get("node_errors") or {}).values() for x in v.get("errors", [])]
            body = "; ".join([msg] + details) if msg or details else body
        except ValueError:
            pass
        raise RuntimeError(f"the Image generator said: {body[:400]}") from None


def comfy_up() -> bool:
    if DEV:
        return True
    try:
        _call("/system_stats", timeout=3)
        return True
    except Exception:  # noqa: BLE001
        return False


def _upload(data: bytes, name: str) -> str:
    boundary = secrets.token_hex(16)
    body = b"".join([
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"image\"; filename=\"{name}\"\r\nContent-Type: application/octet-stream\r\n\r\n".encode(),
        data, f"\r\n--{boundary}\r\nContent-Disposition: form-data; name=\"subfolder\"\r\n\r\ncyn-fun".encode(),
        f"\r\n--{boundary}\r\nContent-Disposition: form-data; name=\"overwrite\"\r\n\r\ntrue\r\n--{boundary}--\r\n".encode()])
    r = json.loads(_call("/upload/image", body, f"multipart/form-data; boundary={boundary}"))
    return (r.get("subfolder") + "/" if r.get("subfolder") else "") + r["name"]


# ---------- the queue ----------

_jobs: dict[str, dict] = {}
_order: list[str] = []
_cv = threading.Condition()
_worker_started = False


def _public(j: dict) -> dict:
    keys = ("id", "state", "prompt", "model", "error", "result", "added", "started", "finished", "source_name", "estimate")
    out = {k: j.get(k) for k in keys}
    out["ahead"] = sum(1 for i in _order if _jobs[i]["state"] == "waiting" and _jobs[i]["added"] < j["added"]) if j["state"] == "waiting" else 0
    return out


def _slug(prompt: str) -> str:
    s = re.sub(r"[\\/:*?\"<>|\x00-\x1f]+", " ", prompt).strip().rstrip(".")
    s = re.sub(r"\s+", " ", s)
    return (s[:48].rsplit(" ", 1)[0] if len(s) > 48 else s) or "AI"


def _read_photo(root: str, full: str) -> tuple[bytes, str]:
    """The photo's bytes, as something ComfyUI reads (HEIC and TIFF become PNG)."""
    fd = safepath.open_file(root, full, os.O_RDONLY | os.O_NONBLOCK)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_size > MAX_SOURCE:
            raise RuntimeError("that photo is too big (80 MB at most)")
        ext = os.path.splitext(full)[1].lower()
        if ext in (".jpg", ".jpeg", ".png", ".webp", ".bmp"):
            with os.fdopen(os.dup(fd), "rb") as f:
                return f.read(), ext
        r = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-i", f"/proc/self/fd/{fd}", "-frames:v", "1",
                            "-f", "image2pipe", "-vcodec", "png", "-"], capture_output=True, timeout=120, pass_fds=(fd,))
        if r.returncode != 0 or not r.stdout:
            raise RuntimeError("couldn't read that photo (" + (r.stderr.decode("utf-8", "replace").strip()[-120:] or "unknown format") + ")")
        return r.stdout, ".png"
    finally:
        os.close(fd)


def _save(j: dict, data: bytes) -> str:
    """The new picture, next to the original (never replacing anything), owned by whoever asked for it."""
    fd = safepath.open_dir(j["root"], j["folder"])
    tmp = safepath.tmp_name("fun")
    try:
        f = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o664, dir_fd=fd)
        with os.fdopen(f, "wb") as out:
            out.write(data)
        files._own_at(fd, tmp, j["user"])
        return safepath.publish(fd, tmp, fd, f"{j['stem']} - {_slug(j['prompt'])}.png")
    except BaseException:
        try:
            os.unlink(tmp, dir_fd=fd)
        except OSError:
            pass
        raise
    finally:
        os.close(fd)


def _tidy_comfy(uploaded: list[str], out: dict | None, pid: str) -> None:
    """ComfyUI's copies of the photo and of the result, and its note of the job: gone."""
    root = comfy_root()
    paths = [os.path.join(root, "input", u) for u in uploaded]
    if out:
        paths.append(os.path.join(root, "output", out.get("subfolder") or "", out.get("filename") or ""))
    for p in paths:
        if root and os.path.basename(p) and os.path.realpath(p).startswith(os.path.realpath(root) + os.sep):
            try:
                os.unlink(p)
            except OSError:
                pass
    if pid:
        try:
            _call("/history", json.dumps({"delete": [pid]}).encode())
        except Exception:  # noqa: BLE001
            pass


def run_job(j: dict) -> None:
    uploaded: list[str] = []
    out = None
    pid = ""
    try:
        if DEV:
            return _dev_run(j)
        names = []
        for root, full in j["sources"]:
            data, ext = _read_photo(root, full)
            name = _upload(data, f"{secrets.token_hex(8)}{ext}")
            uploaded.append(name)
            names.append(name)
        seed = secrets.randbelow(2**48)
        if j["model"] == "qwen":
            graph = graph_qwen(j["prompt"], names, seed)
        else:
            graph = graph_klein(j["prompt"], names, seed, j.get("size"))
        pid = json.loads(_call("/prompt", json.dumps({"prompt": graph, "client_id": "cynthology"}).encode()))["prompt_id"]
        j["state"] = "working"
        deadline = time.time() + 3 * 3600
        while True:
            if j.get("cancel"):
                try:
                    _call("/queue", json.dumps({"delete": [pid]}).encode())
                    _call("/interrupt", json.dumps({"prompt_id": pid}).encode())
                except Exception:  # noqa: BLE001
                    pass
                raise InterruptedError
            h = json.loads(_call(f"/history/{pid}")).get(pid)
            if h:
                status = h.get("status") or {}
                if status.get("status_str") == "error":
                    msgs = [m[1].get("exception_message", "") for m in status.get("messages", []) if m[0] == "execution_error"]
                    raise RuntimeError("the Image generator failed: " + ("; ".join(msgs)[:300] or "no reason given"))
                imgs = (h.get("outputs", {}).get("save") or {}).get("images") or []
                if imgs:
                    out = imgs[0]
                    break
                if status.get("completed"):
                    raise RuntimeError("the Image generator finished without a picture")
            if time.time() > deadline:
                raise RuntimeError("it took more than 3 hours - stopped")
            time.sleep(2)
        q = urllib.parse.urlencode({"filename": out["filename"], "subfolder": out.get("subfolder", ""), "type": out.get("type", "output")})
        data = _call(f"/view?{q}", timeout=120)
        j["result"] = j["folder_path"].rstrip("/") + "/" + _save(j, data)
        j["state"] = "done"
    except InterruptedError:
        j["state"] = "cancelled"
    except Exception as e:  # noqa: BLE001
        j.update(state="failed", error=str(e)[:500])
    finally:
        if not DEV:
            _tidy_comfy(uploaded, out, pid)
        j["finished"] = time.time()
        for k in ("sources",):
            j.pop(k, None)


def _dev_run(j: dict) -> None:
    """(development) No ComfyUI: wait a bit and 'make' a recoloured copy."""
    j["state"] = "working"
    for _ in range(int(os.environ.get("CYN_DEV_FUN_SECONDS", "6"))):
        if j.get("cancel"):
            j["state"] = "cancelled"
            return
        time.sleep(1)
    root, full = j["sources"][0] if j["sources"] else (j["root"], "")
    if full:
        r = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-i", full, "-frames:v", "1", "-vf",
                            "scale=1024:-2,hue=h=40:s=1.4,eq=contrast=1.1", "-f", "image2pipe", "-vcodec", "png", "-"], capture_output=True)
        data = r.stdout
    else:
        data = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", "mandelbrot=s=1024x768", "-frames:v", "1",
                               "-f", "image2pipe", "-vcodec", "png", "-"], capture_output=True).stdout
    j["result"] = j["folder_path"].rstrip("/") + "/" + _save(j, data)
    j["state"] = "done"


def _worker() -> None:
    while True:
        with _cv:
            while not (nxt := next((_jobs[i] for i in _order if _jobs[i]["state"] == "waiting"), None)):
                _cv.wait(30)
            nxt["state"], nxt["started"] = "starting", time.time()
        run_job(nxt)
        with _cv:
            done = [i for i in _order if _jobs[i]["state"] in ("done", "failed", "cancelled")]
            for i in done[:-50]:                       # (keep the last 50 finished ones to show)
                _order.remove(i)
                _jobs.pop(i, None)


def _start_worker() -> None:
    global _worker_started
    with _cv:
        if not _worker_started:
            _worker_started = True
            threading.Thread(target=_worker, name="photofun", daemon=True).start()


def _add(j: dict) -> dict:
    with _cv:
        mine = [i for i in _order if _jobs[i]["owner"] == j["owner"] and _jobs[i]["state"] in ("waiting", "starting", "working")]
        if len(mine) >= MAX_WAITING:
            raise HTTPException(429, f"you already have {len(mine)} pictures on the way - wait for one to finish")
        _jobs[j["id"]] = j
        _order.append(j["id"])
        _cv.notify_all()
    _start_worker()
    return _public(j)


def _ready_model(want: str) -> str:
    if not comfy_root():
        raise HTTPException(409, "install the Image generator app (ComfyUI) in Package Center first")
    have = {k: have_model(k) for k in MODELS}
    if want:
        if want not in MODELS or not have[want]:
            raise HTTPException(409, f"{MODELS.get(want, {}).get('name', want)} isn't on the NAS yet")
        return want
    key = suggest(graphics_card(), have)
    if not key:
        raise HTTPException(409, "the AI model isn't on the NAS yet - an administrator can get it here (one download)")
    return key


# ---------- API ----------

class FunBody(BaseModel):
    path: str = Field(..., max_length=4096)
    prompt: str = Field(..., min_length=2, max_length=1000)
    path2: str = Field("", max_length=4096)          # (another photo to take something from: "put the dog from picture 2 in")
    model: str = Field("", pattern=r"^(klein|qwen)?$")


class MakeBody(BaseModel):
    folder: str = Field(..., max_length=4096)
    prompt: str = Field(..., min_length=2, max_length=1000)
    shape: str = Field("landscape", pattern=r"^(square|landscape|portrait)$")


SHAPES = {"square": (1024, 1024), "landscape": (1216, 832), "portrait": (832, 1216)}


@router.get("")
def overview(user=Depends(FILES_USER)):
    root = comfy_root()
    card = graphics_card()
    have = {k: have_model(k, root) for k in MODELS}
    models = {k: {"name": m["name"], "what": m["what"], "licence": m["licence"], "gb": m["gb"], "card_gb": m["card_gb"], "seconds": m["seconds"],
                  "have": have[k], "download": {x: y for x, y in _dl.get(k, {}).items()}} for k, m in MODELS.items()}
    with _cv:
        mine = [_public(_jobs[i]) for i in _order if _jobs[i]["owner"] == user["user"]]
    return {"installed": bool(root), "running": bool(root) and comfy_up(), "card": card, "models": models,
            "suggested": suggest(card, have), "ideas": IDEAS, "jobs": mine[-20:], "admin": bool(user.get("admin"))}


def _job_base(user: dict, model: str, prompt: str, share: dict, folder: str, folder_path: str, stem: str) -> dict:
    m = MODELS[model]
    return {"id": secrets.token_hex(6), "owner": user["user"], "user": user, "state": "waiting", "prompt": prompt.strip(),
            "model": model, "error": "", "result": "", "added": time.time(), "started": 0, "finished": 0,
            "root": os.path.realpath(share["path"]), "folder": folder, "folder_path": folder_path, "stem": stem,
            "estimate": estimate(m, graphics_card())}


def estimate(m: dict, card: dict) -> int:
    """About how long one picture takes (seconds): a card too small for the model works, but much slower."""
    if not card:
        return m["seconds"]["cpu"]
    return m["seconds"]["gpu"] * (1 if card.get("gb", 0) >= m["card_gb"] else 4)


@router.post("")
def have_fun(body: FunBody, user=Depends(FILES_USER)):
    """Change a photo: the result is a new picture next to it."""
    model = _ready_model(body.model)
    share, full = files.resolve(user, body.path)
    if not full.lower().endswith(PHOTO_EXT) or not os.path.isfile(full):
        raise HTTPException(415, "that isn't a photo")
    files.resolve(user, body.path.rsplit("/", 1)[0], write=True)          # (the new picture goes next to it)
    sources = [(os.path.realpath(share["path"]), full)]
    if body.path2:
        share2, full2 = files.resolve(user, body.path2)
        if not full2.lower().endswith(PHOTO_EXT) or not os.path.isfile(full2):
            raise HTTPException(415, "the second one isn't a photo")
        sources.append((os.path.realpath(share2["path"]), full2))
    name = os.path.basename(full)
    j = _job_base(user, model, body.prompt, share, os.path.dirname(full), body.path.rsplit("/", 1)[0], os.path.splitext(name)[0])
    j.update(sources=sources, source_name=name)
    return _add(j)


@router.post("/make")
def make_picture(body: MakeBody, user=Depends(FILES_USER)):
    """A picture from words, saved in the folder (FLUX.2 klein)."""
    if not have_model("klein"):
        raise HTTPException(409, "making pictures from words needs FLUX.2 klein on the NAS (one download)")
    _ready_model("klein")
    share, folder = files.resolve(user, body.folder, write=True)
    if not os.path.isdir(folder):
        raise HTTPException(404, "no such folder")
    j = _job_base(user, "klein", body.prompt, share, folder, body.folder, "Picture")
    j.update(sources=[], size=SHAPES[body.shape], source_name="")
    return _add(j)


@router.get("/jobs/{jid}")
def job(jid: str, user=Depends(FILES_USER)):
    j = _jobs.get(jid)
    if not j or j["owner"] != user["user"]:
        raise HTTPException(404, "no such picture")
    return _public(j)


@router.delete("/jobs/{jid}")
def cancel(jid: str, user=Depends(FILES_USER)):
    j = _jobs.get(jid)
    if not j or j["owner"] != user["user"]:
        raise HTTPException(404, "no such picture")
    with _cv:
        if j["state"] == "waiting":
            j.update(state="cancelled", finished=time.time())
            j.pop("sources", None)
        elif j["state"] in ("starting", "working"):
            j["cancel"] = True
    return {"ok": True}


def disk_free_gb() -> float:
    root = comfy_root()
    try:
        return shutil.disk_usage(root if root and os.path.isdir(root) else "/").free / 1e9
    except OSError:
        return 0.0
