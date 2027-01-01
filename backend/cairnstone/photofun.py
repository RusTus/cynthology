"""Have fun with a photo: change it by saying what to do ("put a cowboy hat on him", "make it snow", "restore this old
photo") or make a picture from words - with free AI models running in the Image generator app (ComfyUI), on this NAS.

- The photo never leaves the NAS. ComfyUI gets a copy for the moment it works on it; that copy, the picture it makes
  and ComfyUI's note of the job are deleted as soon as the picture is back.
- The original is never changed: the result is a new picture next to it ("<name> - <what was asked>.png").
- One picture at a time (one graphics card); everyone's requests wait their turn.
- Many at once: the same change on a set of photos (into a new folder, same names), or on a video frame by frame -
  split at the frames-a-second asked for, each frame changed (the same way: one seed for all), and put back together
  with its sound. Stopped halfway? The same request again carries on: what's already made is kept.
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
from fastapi.responses import Response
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
MAX_BATCH = 5000                      # photos in one go
MAX_FRAMES = 20000                    # frames of one video
VIDEO_EXT = (".mp4", ".m4v", ".mov", ".mkv", ".avi", ".webm", ".mpg", ".mpeg", ".ts", ".mts", ".m2ts", ".wmv", ".flv", ".3gp")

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

# The video model ("Film"): Wan 2.1 VACE 1.3B sees about 5 seconds at a time, so the frames match each other.
WAN = f"{HF}/Comfy-Org/Wan_2.1_ComfyUI_repackaged/resolve/main/split_files"
VIDEO_MODELS = {
    "vace": {
        "name": "Wan 2.1 VACE 1.3B", "licence": "Apache 2.0 (any use)", "card_gb": 8, "seconds": {"gpu": 150, "cpu": 14400},
        "what": "A video model: changes about 5 seconds at a time, so frames match and nothing flickers. 16 frames a second, smoothed back to the video's own.",
        "files": [
            ("diffusion_models", "wan2.1_vace_1.3B_fp16.safetensors", f"{WAN}/diffusion_models/wan2.1_vace_1.3B_fp16.safetensors"),
            ("loras", "Wan21_CausVid_bidirect2_T2V_1_3B_lora_rank32.safetensors",
             f"{HF}/Kijai/WanVideo_comfy/resolve/main/Wan21_CausVid_bidirect2_T2V_1_3B_lora_rank32.safetensors"),
            ("text_encoders", "umt5_xxl_fp8_e4m3fn_scaled.safetensors", f"{WAN}/text_encoders/umt5_xxl_fp8_e4m3fn_scaled.safetensors"),
            ("vae", "wan_2.1_vae.safetensors", f"{WAN}/vae/wan_2.1_vae.safetensors"),
        ],
        "gb": 11.1,
    },
}
FILM_FPS = 16                         # (Wan's own rate)
CLIP = 81                             # frames it makes at once (4n+1): about 5 seconds
OVERLAP = 8                           # each clip starts with the last frames of the one before, so they join up
MAX_FILM_FRAMES = FILM_FPS * 3 * 3600  # (3 hours of tape)
WAN_NEG = ("overexposed, static, blurry details, subtitles, still picture, worst quality, low quality, JPEG artifacts, ugly, "
           "deformed, disfigured, extra fingers, poorly drawn hands, poorly drawn faces, fused fingers, messy background, "
           "three legs, many people in the background, walking backwards")


def _all_models() -> dict:
    return {**MODELS, **VIDEO_MODELS}


def film_size(aspect: float) -> tuple[int, int]:
    """The size the video model works at (pure; unit tested): about 832x480 (its 480p), the video's shape, multiples of 16."""
    aspect = min(max(aspect or 4 / 3, 0.5), 2.4)
    area = 832 * 480
    h = (area / aspect) ** 0.5
    w = h * aspect
    return max(16, round(w / 16) * 16), max(16, round(h / 16) * 16)


def film_clips(n: int) -> list[tuple[int, int, int, int]]:
    """Which frames each clip makes (pure; unit tested): (its first frame, how many frames it's given, how many of those at
    the start are already made, how many new ones it makes).
    After the first, each clip starts with OVERLAP frames already made; lengths are 4n+1 as the model needs."""
    out, start = [], 0
    while start < n:
        lead = OVERLAP if out else 0
        new = min(CLIP - lead, n - start)
        length = lead + new
        length += (1 - length) % 4                          # (up to the next 4n+1: the extra frames are thrown away)
        out.append((start - lead, length, lead, new))
        start += new
    return out


# "Finest" for videos: the 8-step Lightning add-on (twice the steps of the usual 4: cleaner fine detail). Fetched the first
# time someone picks Finest.
FINEST = ("loras", "Qwen-Image-Edit-2511-Lightning-8steps-V1.0-bf16.safetensors",
          f"{HF}/lightx2v/Qwen-Image-Edit-2511-Lightning/resolve/main/Qwen-Image-Edit-2511-Lightning-8steps-V1.0-bf16.safetensors")
FINEST_GB = 0.85
SPEEDS = ("finest", "standard", "faster")
FASTER_MP = 0.4                       # "Faster" paints at about this many megapixels (VHS is 0.35): about the tape's own size


def speed_factor(speed: str, steady: bool = False) -> float:
    """How much longer (or shorter) one frame takes than a usual picture (pure; unit tested)."""
    f = {"finest": 1.9, "faster": 0.45}.get(speed, 1.0)
    return round(f * (1.3 if steady else 1.0), 3)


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
    return bool(root) and all(os.path.isfile(os.path.join(root, "models", sub, name)) for sub, name, _u in _all_models()[key]["files"])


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
        files_ = [(s, n, u) for s, n, u in _all_models()[key]["files"] if not os.path.isfile(os.path.join(root, "models", s, n))]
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
    if key not in _all_models():
        raise HTTPException(404, "no such model")
    if not comfy_root():
        raise HTTPException(409, "install the Image generator app (ComfyUI) in Package Center first")
    with _dl_lock:
        if _dl.get(key, {}).get("busy"):
            return {"ok": True}
        _dl[key] = {"done": 0, "total": int(_all_models()[key]["gb"] * 1e9), "error": "", "busy": True}
    if DEV:
        _dl[key].update(busy=False, done=_dl[key]["total"])
        for sub, name, _u in _all_models()[key]["files"]:
            os.makedirs(os.path.join(comfy_root(), "models", sub), exist_ok=True)
            open(os.path.join(comfy_root(), "models", sub, name), "a").close()
        return {"ok": True}
    threading.Thread(target=download, args=(key,), name=f"photofun-{key}", daemon=True).start()
    return {"ok": True}


# ---------- the pictures ComfyUI is asked to make (its "API format": node id -> class and inputs) ----------

def graph_klein(prompt: str, images: list[str], seed: int, size: tuple[int, int] | None = None, mp: float = 1.0, change: float = 1.0) -> dict:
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
                              "inputs": {"image": [f"load{i}", 0], "upscale_method": "lanczos", "megapixels": mp, "resolution_steps": 1}}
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
    sigmas, start = ["sigmas", 0], ["empty", 0]
    if images and change < 1:          # (start from the photo itself, only partly repainted: shapes stay where they are)
        g["split"] = {"class_type": "SplitSigmasDenoise", "inputs": {"sigmas": ["sigmas", 0], "denoise": change}}
        sigmas, start = ["split", 1], ["lat0", 0]
    g["guider"] = {"class_type": "CFGGuider", "inputs": {"model": ["unet", 0], "positive": pos, "negative": neg, "cfg": 1.0}}
    g["sample"] = {"class_type": "SamplerCustomAdvanced", "inputs": {"noise": ["noise", 0], "guider": ["guider", 0], "sampler": ["sampler", 0],
                                                                     "sigmas": sigmas, "latent_image": start}}
    g["decode"] = {"class_type": "VAEDecode", "inputs": {"samples": ["sample", 0], "vae": ["vae", 0]}}
    g["save"] = {"class_type": "SaveImage", "inputs": {"images": ["decode", 0], "filename_prefix": "cyn-fun/out"}}
    return g


def graph_qwen(prompt: str, images: list[str], seed: int, steps: int = 4, mp: float = 0, change: float = 1.0) -> dict:
    """Qwen-Image-Edit 2511 with its Lightning add-on (4 steps, or 8 for Finest), as in ComfyUI's own template.
    mp: paint the first picture at about this many megapixels (0: the usual, about 1)."""
    lora = FINEST[1] if steps == 8 else "Qwen-Image-Edit-2511-Lightning-4steps-V1.0-bf16.safetensors"
    g = {
        "unet": {"class_type": "UNETLoader", "inputs": {"unet_name": "qwen_image_edit_2511_fp8mixed.safetensors", "weight_dtype": "default"}},
        "shift": {"class_type": "ModelSamplingAuraFlow", "inputs": {"model": ["unet", 0], "shift": 3.1}},
        "norm": {"class_type": "CFGNorm", "inputs": {"model": ["shift", 0], "strength": 1.0}},
        "lora": {"class_type": "LoraLoaderModelOnly", "inputs": {"model": ["norm", 0], "strength_model": 1.0,
                                                                 "lora_name": lora}},
        "clip": {"class_type": "CLIPLoader", "inputs": {"clip_name": "qwen_2.5_vl_7b_fp8_scaled.safetensors", "type": "qwen_image", "device": "default"}},
        "vae": {"class_type": "VAELoader", "inputs": {"vae_name": "qwen_image_vae.safetensors"}},
    }
    enc_pos = {"clip": ["clip", 0], "vae": ["vae", 0], "prompt": prompt}
    enc_neg = {"clip": ["clip", 0], "vae": ["vae", 0], "prompt": ""}
    for i, name in enumerate(images[:3]):
        g[f"load{i}"] = {"class_type": "LoadImage", "inputs": {"image": name}}
        g[f"scale{i}"] = {"class_type": "FluxKontextImageScale", "inputs": {"image": [f"load{i}", 0]}}
        if i == 0 and mp:
            g["scale0"] = {"class_type": "ImageScaleToTotalPixels",
                           "inputs": {"image": ["load0", 0], "upscale_method": "lanczos", "megapixels": mp, "resolution_steps": 16}}
        enc_pos[f"image{i + 1}"] = enc_neg[f"image{i + 1}"] = [f"scale{i}", 0]
    g["pos"] = {"class_type": "TextEncodeQwenImageEditPlus", "inputs": enc_pos}
    g["neg"] = {"class_type": "TextEncodeQwenImageEditPlus", "inputs": enc_neg}
    g["mpos"] = {"class_type": "FluxKontextMultiReferenceLatentMethod", "inputs": {"conditioning": ["pos", 0], "reference_latents_method": "index_timestep_zero"}}
    g["mneg"] = {"class_type": "FluxKontextMultiReferenceLatentMethod", "inputs": {"conditioning": ["neg", 0], "reference_latents_method": "index_timestep_zero"}}
    g["latent"] = {"class_type": "VAEEncode", "inputs": {"pixels": ["scale0", 0], "vae": ["vae", 0]}}
    g["sample"] = {"class_type": "KSampler", "inputs": {"model": ["lora", 0], "seed": seed, "steps": steps, "cfg": 1.0, "sampler_name": "euler",
                                                        "scheduler": "simple", "positive": ["mpos", 0], "negative": ["mneg", 0],
                                                        "latent_image": ["latent", 0], "denoise": change}}
    g["decode"] = {"class_type": "VAEDecode", "inputs": {"samples": ["sample", 0], "vae": ["vae", 0]}}
    g["save"] = {"class_type": "SaveImage", "inputs": {"images": ["decode", 0], "filename_prefix": "cyn-fun/out"}}
    return g


def graph_vace(prompt: str, control: str, style: str, before: list[str], seed: int, w: int, h: int, length: int,
               change: float = 1.0) -> dict:
    """Wan 2.1 VACE 1.3B (with the CausVid add-on: 4 steps), as in ComfyUI's own video-to-video template: the clip's outlines
    (edges) steer the motion, style (a frame already changed by the photo model; "" for none) the look, and before (frames
    already made) are kept as they are at the start - so the clip carries straight on from the last one.
    change < 1: start from the real video instead of from noise - its frames (after the ones already made) are only
    partly repainted, so faces, places and colours stay the real ones and it comes out cleaner, not redrawn."""
    k = len(before)
    g = {
        "unet": {"class_type": "UNETLoader", "inputs": {"unet_name": "wan2.1_vace_1.3B_fp16.safetensors", "weight_dtype": "default"}},
        "lora": {"class_type": "LoraLoaderModelOnly", "inputs": {"model": ["unet", 0], "strength_model": 0.7,
                                                                 "lora_name": "Wan21_CausVid_bidirect2_T2V_1_3B_lora_rank32.safetensors"}},
        "shift": {"class_type": "ModelSamplingSD3", "inputs": {"model": ["lora", 0], "shift": 8.0}},
        "clip": {"class_type": "CLIPLoader", "inputs": {"clip_name": "umt5_xxl_fp8_e4m3fn_scaled.safetensors", "type": "wan", "device": "default"}},
        "vae": {"class_type": "VAELoader", "inputs": {"vae_name": "wan_2.1_vae.safetensors"}},
        "pos": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt, "clip": ["clip", 0]}},
        "neg": {"class_type": "CLIPTextEncode", "inputs": {"text": WAN_NEG, "clip": ["clip", 0]}},
        "video": {"class_type": "LoadVideo", "inputs": {"file": control}},
        "parts": {"class_type": "GetVideoComponents", "inputs": {"video": ["video", 0]}},
        "fit": {"class_type": "ImageScale", "inputs": {"image": ["parts", 0], "upscale_method": "lanczos", "width": w, "height": h, "crop": "center"}},
        "blur": {"class_type": "ImageBlur", "inputs": {"image": ["fit", 0], "blur_radius": 2, "sigma": 1.0}},      # (tape noise isn't an edge)
        # (staying closer: fainter outlines count too, so more of the original's shapes are held on to)
        "edges": {"class_type": "Canny", "inputs": {"image": ["blur", 0], "low_threshold": round(0.1 + 0.1 * change, 3),
                                                    "high_threshold": round(0.3 + 0.2 * change, 3)}},
    }
    vace = {"positive": ["pos", 0], "negative": ["neg", 0], "vae": ["vae", 0], "width": w, "height": h, "length": length,
            "batch_size": 1, "strength": 1.0, "control_video": ["edges", 0]}
    if k:
        # the frames already made, then the outlines of the rest; the mask says which is which (0: keep, 1: make)
        for i, name in enumerate(before):
            g[f"b{i}"] = {"class_type": "LoadImage", "inputs": {"image": name}}
            g[f"bb{i}"] = {"class_type": "ImageBatch", "inputs": {"image1": [f"bb{i - 1}" if i > 1 else "b0", 0], "image2": [f"b{i}", 0]}} if i else None
        g = {n: v for n, v in g.items() if v}
        last = f"bb{k - 1}" if k > 1 else "b0"
        g["rest"] = {"class_type": "ImageFromBatch", "inputs": {"image": ["edges", 0], "batch_index": k, "length": length - k}}
        g["control"] = {"class_type": "ImageBatch", "inputs": {"image1": [last, 0], "image2": ["rest", 0]}}
        g["m0"] = {"class_type": "SolidMask", "inputs": {"value": 0.0, "width": w, "height": h}}
        g["m1"] = {"class_type": "SolidMask", "inputs": {"value": 1.0, "width": w, "height": h}}
        g["i0"] = {"class_type": "MaskToImage", "inputs": {"mask": ["m0", 0]}}
        g["i1"] = {"class_type": "MaskToImage", "inputs": {"mask": ["m1", 0]}}
        g["r0"] = {"class_type": "RepeatImageBatch", "inputs": {"image": ["i0", 0], "amount": k}}
        g["r1"] = {"class_type": "RepeatImageBatch", "inputs": {"image": ["i1", 0], "amount": length - k}}
        g["masks"] = {"class_type": "ImageBatch", "inputs": {"image1": ["r0", 0], "image2": ["r1", 0]}}
        g["mask"] = {"class_type": "ImageToMask", "inputs": {"image": ["masks", 0], "channel": "red"}}
        vace.update(control_video=["control", 0], control_masks=["mask", 0])
    real = change < 1
    if style and not real:              # (from the real video: its own frames are the look; a reference frame would
        g["style"] = {"class_type": "LoadImage", "inputs": {"image": style}}      #  add a latent frame they don't have)
        vace["reference_image"] = ["style", 0]
    g["vace"] = {"class_type": "WanVaceToVideo", "inputs": vace}
    latent = ["vace", 2]
    if real:
        if k:
            g["realrest"] = {"class_type": "ImageFromBatch", "inputs": {"image": ["fit", 0], "batch_index": k, "length": length - k}}
            g["real"] = {"class_type": "ImageBatch", "inputs": {"image1": [f"bb{k - 1}" if k > 1 else "b0", 0], "image2": ["realrest", 0]}}
        g["start"] = {"class_type": "VAEEncode", "inputs": {"pixels": ["real" if k else "fit", 0], "vae": ["vae", 0]}}
        latent = ["start", 0]
    g["sample"] = {"class_type": "KSampler", "inputs": {"model": ["shift", 0], "seed": seed, "steps": 4, "cfg": 1.0, "sampler_name": "uni_pc",
                                                        "scheduler": "simple", "positive": ["vace", 0], "negative": ["vace", 1],
                                                        "latent_image": latent, "denoise": round(change, 2) if real else 1.0}}
    g["trim"] = {"class_type": "TrimVideoLatent", "inputs": {"samples": ["sample", 0], "trim_amount": ["vace", 3]}}
    g["decode"] = {"class_type": "VAEDecode", "inputs": {"samples": ["trim", 0], "vae": ["vae", 0]}}
    g["save"] = {"class_type": "SaveImage", "inputs": {"images": ["decode", 0], "filename_prefix": "cyn-fun/film"}}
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


def _upload(data: bytes, name: str, subfolder: str = "cyn-fun") -> str:
    boundary = secrets.token_hex(16)
    body = b"".join([
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"image\"; filename=\"{name}\"\r\nContent-Type: application/octet-stream\r\n\r\n".encode(),
        data, f"\r\n--{boundary}\r\nContent-Disposition: form-data; name=\"subfolder\"\r\n\r\n{subfolder}".encode(),
        f"\r\n--{boundary}\r\nContent-Disposition: form-data; name=\"overwrite\"\r\n\r\ntrue\r\n--{boundary}--\r\n".encode()])
    r = json.loads(_call("/upload/image", body, f"multipart/form-data; boundary={boundary}"))
    return (r.get("subfolder") + "/" if r.get("subfolder") else "") + r["name"]


# ---------- the queue ----------

_jobs: dict[str, dict] = {}
_order: list[str] = []
_cv = threading.Condition()
_worker_started = False


def _public(j: dict) -> dict:
    keys = ("id", "state", "prompt", "model", "error", "result", "added", "started", "finished", "source_name", "estimate",
            "kind", "done", "total", "skipped", "failed_n", "out", "fps", "step", "speed", "got", "get_total", "seed")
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


def _tidy_comfy(uploaded: list[str], outs: list[dict], pid: str) -> None:
    """ComfyUI's copies of the photo and of the results, and its note of the job: gone."""
    root = comfy_root()
    paths = [os.path.join(root, "input", u) for u in uploaded]
    for out in outs:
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


def _edit(j: dict, sources: list[tuple[bytes, str]], seed: int) -> bytes:
    """One picture from the Image generator: the photos in, the new picture's bytes out (ComfyUI's copies: gone)."""
    if DEV:
        return _dev_edit(j, sources)
    uploaded: list[str] = []
    try:
        for data, ext in sources:
            uploaded.append(_upload(data, f"{secrets.token_hex(8)}{ext}"))
        prompt, speed = j["prompt"], j.get("speed", "standard")
        if len(uploaded) > 1 and j.get("steady"):
            prompt += " Keep it consistent with the second picture: the same colours, style and details."
        model = j.get("photo_model") or j["model"]
        if model == "qwen":
            graph = graph_qwen(prompt, uploaded, seed, 8 if speed == "finest" else 4, FASTER_MP if speed == "faster" else 0, j.get("change", 1.0))
        else:
            graph = graph_klein(prompt, uploaded, seed, j.get("size"), FASTER_MP if speed == "faster" else 1.0, j.get("change", 1.0))
    except BaseException:
        _tidy_comfy(uploaded, [], "")
        raise
    return _run_graph(j, graph, uploaded)[0]


def _run_graph(j: dict, graph: dict, uploaded: list[str]) -> list[bytes]:
    """Hand ComfyUI a graph and wait: every picture it saved, in order (ComfyUI's copies, and the uploads: gone)."""
    outs: list[dict] = []
    pid = ""
    try:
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
                    outs = imgs
                    break
                if status.get("completed"):
                    raise RuntimeError("the Image generator finished without a picture")
            if time.time() > deadline:
                raise RuntimeError("it took more than 3 hours - stopped")
            time.sleep(2)
        got = []
        for out in outs:
            q = urllib.parse.urlencode({"filename": out["filename"], "subfolder": out.get("subfolder", ""), "type": out.get("type", "output")})
            got.append(_call(f"/view?{q}", timeout=120))
        return got
    finally:
        _tidy_comfy(uploaded, outs, pid)


def run_job(j: dict) -> None:
    try:
        if j.get("kind") == "batch":
            _run_batch(j)
        elif j.get("kind") == "video" and j.get("speed") == "film":
            _run_film(j)
        elif j.get("kind") == "video":
            _run_video(j)
        elif j.get("kind") == "test":
            _run_test(j)
        else:
            data = _edit(j, [_read_photo(root, full) for root, full in j["sources"]], secrets.randbelow(2**48))
            j["result"] = j["folder_path"].rstrip("/") + "/" + _save(j, data)
            j["state"] = "done"
    except InterruptedError:
        j["state"] = "cancelled"
    except Exception as e:  # noqa: BLE001
        j.update(state="failed", error=str(e)[:500])
    finally:
        j["finished"] = time.time()
        for k in ("sources",):
            j.pop(k, None)


# ---------- many at once: photos into a new folder, a video frame by frame ----------

def frame_count(duration: float, fps: float, start: float = 0.0, length: float = 0.0) -> int:
    """How many frames a video gives at fps (from start, for length seconds; 0: to the end) (pure; unit tested)."""
    left = max(0.0, duration - start)
    if length > 0:
        left = min(left, length)
    return max(0, int(left * fps + 1e-6))


def frame_name(i: int) -> str:
    return f"frame_{i + 1:05d}.png"


def _out_dir(j: dict) -> int:
    """The folder the pictures go into (made when it isn't there yet, owned by whoever asked)."""
    pfd = safepath.open_dir(j["root"], j["folder"])
    try:
        try:
            os.mkdir(j["out_name"], 0o775, dir_fd=pfd)
            files._own_at(pfd, j["out_name"], j["user"])
        except FileExistsError:
            pass
        return os.open(j["out_name"], os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=pfd)
    finally:
        os.close(pfd)


def _exists_at(dfd: int, name: str) -> bool:
    try:
        return stat.S_ISREG(os.stat(name, dir_fd=dfd, follow_symlinks=False).st_mode)
    except OSError:
        return False


def _write_at(dfd: int, name: str, data: bytes, user: dict) -> None:
    tmp = safepath.tmp_name("fun")
    try:
        f = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o664, dir_fd=dfd)
        with os.fdopen(f, "wb") as out:
            out.write(data)
        files._own_at(dfd, tmp, user)
        safepath.publish(dfd, tmp, dfd, name, unique=False)
    except FileExistsError:
        pass                                    # (made meanwhile: keep that one)
    finally:
        try:
            os.unlink(tmp, dir_fd=dfd)
        except OSError:
            pass


def _many(j: dict, names: list[str], make) -> int:
    """Each name not already in the folder: make(i, folder fd) -> picture bytes. Several failing in a row: stop."""
    dfd = _out_dir(j)
    try:
        j.update(total=len(names), done=0, skipped=0, failed_n=0)
        row = 0
        for i, name in enumerate(names):
            if j.get("cancel"):
                raise InterruptedError
            if _exists_at(dfd, name):
                j["skipped"] += 1
                j["done"] += 1
                continue
            try:
                _write_at(dfd, name, make(i, dfd), j["user"])
                row = 0
            except InterruptedError:
                raise
            except Exception as e:  # noqa: BLE001
                j["failed_n"] += 1
                j["error"] = f"{name}: {e}"[:500]
                row += 1
                if row >= 3:
                    raise RuntimeError(f"stopped after 3 failures in a row - {j['error']}")
            j["done"] += 1
        return dfd
    except BaseException:
        os.close(dfd)
        raise


def _run_batch(j: dict) -> None:
    seed = j.get("seed") or secrets.randbelow(2**48)
    srcs = j["sources"]
    names = [os.path.splitext(os.path.basename(full))[0] + ".png" for _r, full in srcs]
    dfd = _many(j, names, lambda i, _d: _edit(j, [_read_photo(*srcs[i])], seed))
    os.close(dfd)
    j["result"] = j["out"]
    j["state"] = "done"


def _probe(fd: int) -> tuple[float, bool]:
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration:stream=codec_type", "-of", "json",
                        f"/proc/self/fd/{fd}"], capture_output=True, text=True, timeout=120, pass_fds=(fd,))
    try:
        js = json.loads(r.stdout or "{}")
        return float(js.get("format", {}).get("duration") or 0), any(x.get("codec_type") == "audio" for x in js.get("streams", []))
    except ValueError:
        return 0.0, False


def _src_fps(fd: int) -> float:
    """The video's own frame rate (0: not known)."""
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=avg_frame_rate,r_frame_rate",
                        "-of", "json", f"/proc/self/fd/{fd}"], capture_output=True, text=True, timeout=120, pass_fds=(fd,))
    try:
        st = (json.loads(r.stdout or "{}").get("streams") or [{}])[0]
    except ValueError:
        return 0.0
    return rate_of(st.get("avg_frame_rate", "")) or rate_of(st.get("r_frame_rate", ""))


def rate_of(text: str) -> float:
    """ "30000/1001" -> 29.97; "0/0", "" -> 0 (pure; unit tested)."""
    try:
        a, _, b = (text or "").partition("/")
        v = float(a) / float(b or 1)
    except (ValueError, ZeroDivisionError):
        return 0.0
    return round(v, 3) if 0 < v <= 240 else 0.0


def _frame_at(fd: int, t: float) -> tuple[bytes, str]:
    r = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-ss", f"{t:.4f}", "-i", f"/proc/self/fd/{fd}",
                        "-frames:v", "1", "-f", "image2pipe", "-vcodec", "png", "-"], capture_output=True, timeout=300, pass_fds=(fd,))
    if r.returncode != 0 or not r.stdout:
        raise RuntimeError("couldn't take the frame out (" + (r.stderr.decode("utf-8", "replace").strip()[-120:] or "no picture there") + ")")
    return r.stdout, ".png"


def assemble_args(frames_dir: str, fps: float, video: str, start: float, length: float, audio: bool, out: str,
                  deflicker: bool = False, smooth_to: float = 0) -> list[str]:
    """The changed frames back into a video, with the original's sound for the same stretch (pure; unit tested).
    deflicker: even out what changes from frame to frame (brightness, then small details that come and go);
    smooth_to: make the in-between frames up to this rate (the video's own), so motion is smooth again."""
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-y", "-framerate", f"{fps:g}",
           "-i", os.path.join(frames_dir, "frame_%05d.png")]
    if audio:
        cmd += ["-ss", f"{start:g}", *(["-t", f"{length:g}"] if length > 0 else []), "-i", video, "-map", "0:v", "-map", "1:a:0",
                "-c:a", "aac", "-b:a", "192k", "-shortest"]
    vf, rate = [], fps
    if deflicker:
        vf += ["deflicker=size=5:mode=pm", "atadenoise=s=5"]
    if smooth_to > fps:
        vf.append(f"minterpolate=fps={smooth_to:g}:mi_mode=mci:mc_mode=obmc:me_mode=bidir")
        rate = smooth_to
    vf += ["scale=trunc(iw/2)*2:trunc(ih/2)*2", "format=yuv420p"]
    return cmd + ["-vf", ",".join(vf), "-c:v", "libx264", "-crf", "18", "-preset", "medium",
                  "-r", f"{rate:g}", "-movflags", "+faststart", "-f", "mp4", out]


def _read_at(dfd: int, name: str) -> bytes:
    try:
        f = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=dfd)
    except OSError:
        return b""
    with os.fdopen(f, "rb") as fh:
        return fh.read(MAX_SOURCE)


def _get_finest(j: dict) -> None:
    """The 8-step add-on, the first time Finest is used (0.85 GB)."""
    root = comfy_root()
    sub, name, url = FINEST
    dest = os.path.join(root, "models", sub, name)
    if DEV or os.path.isfile(dest):
        return
    j["step"] = "getting"
    os.makedirs(os.path.dirname(dest), exist_ok=True)

    def progress(done, total):
        j["got"], j["get_total"] = done, total
    _fetch(url, dest, progress)


def _run_video(j: dict) -> None:
    root, full = j["sources"][0]
    vfd = safepath.open_file(root, full, os.O_RDONLY | os.O_NONBLOCK)
    dfd = -1
    try:
        dur, audio = _probe(vfd)
        if dur <= 0:
            raise RuntimeError("couldn't read the video")
        fps, start, length = j["fps"], j.get("start", 0.0), j.get("length", 0.0)
        n = frame_count(dur, fps, start, length)
        if n < 1:
            raise RuntimeError("there are no frames in that part of the video")
        seed = j.get("seed") or secrets.randbelow(2**48)
        if j.get("speed") == "finest" and j["model"] == "qwen":
            _get_finest(j)
        j["step"] = "frames"

        def frame(i: int, d: int) -> bytes:
            srcs = [_frame_at(vfd, start + i / fps)]
            if j.get("steady") and i > 0:
                prev = _read_at(d, frame_name(i - 1))         # (the one just made: "keep it like this")
                if prev:
                    srcs.append((prev, ".png"))
            return _edit(j, srcs, seed)
        dfd = _many(j, [frame_name(i) for i in range(n)], frame)
        if j["failed_n"]:
            raise RuntimeError(f"{j['failed_n']} frame(s) didn't work out - start it again with the same words to make just those")
        _assemble(j, dfd, vfd, fps, start, length, audio)
    finally:
        os.close(vfd)
        if dfd >= 0:
            os.close(dfd)


def _assemble(j: dict, dfd: int, vfd: int, fps: float, start: float, length: float, audio: bool) -> None:
    """The frames in dfd back into "<video> - <what>.mp4" next to the video, with its sound."""
    j["step"] = "video"
    pfd = safepath.open_dir(j["root"], j["folder"])
    tmp = safepath.tmp_name("fun") + ".mp4"
    try:
        smooth_to = _src_fps(vfd) if j.get("smooth") else 0
        r = subprocess.run(assemble_args(f"/proc/self/fd/{dfd}", fps, f"/proc/self/fd/{vfd}", start, length, audio,
                                         f"/proc/self/fd/{pfd}/{tmp}", j.get("deflicker", False), smooth_to),
                           capture_output=True, text=True, timeout=24 * 3600,
                           pass_fds=(dfd, vfd, pfd))
        if r.returncode != 0:
            raise RuntimeError("couldn't put the video together: " + (r.stderr.strip()[-200:] or "ffmpeg failed"))
        files._own_at(pfd, tmp, j["user"])
        name = safepath.publish(pfd, tmp, pfd, f"{j['stem']} - {_slug(j['prompt'])}.mp4")
    finally:
        try:
            os.unlink(tmp, dir_fd=pfd)
        except OSError:
            pass
        os.close(pfd)
    j["result"] = j["folder_path"].rstrip("/") + "/" + name
    j["state"] = "done"


def _src_aspect(fd: int) -> float:
    """The shape the video is shown at (width / height, with non-square pixels - VHS - taken into account)."""
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height,sample_aspect_ratio",
                        "-of", "json", f"/proc/self/fd/{fd}"], capture_output=True, text=True, timeout=120, pass_fds=(fd,))
    try:
        st = (json.loads(r.stdout or "{}").get("streams") or [{}])[0]
        a, _, b = (st.get("sample_aspect_ratio") or "1:1").partition(":")
        sar = float(a) / float(b) if float(a) > 0 and float(b or 0) > 0 else 1.0
        return st["width"] * sar / st["height"]
    except (ValueError, KeyError, ZeroDivisionError, TypeError):
        return 4 / 3


def _film_clip(vfd: int, t: float, frames: int) -> bytes:
    """frames frames of the video from t at the model's 16 a second (an mp4 to hand to ComfyUI); past the end: the last
    frame held."""
    r = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-ss", f"{t:.4f}", "-i", f"/proc/self/fd/{vfd}",
                        "-an", "-vf", f"fps={FILM_FPS},tpad=stop_mode=clone:stop={CLIP}", "-frames:v", str(frames),
                        "-c:v", "libx264", "-crf", "12", "-preset", "veryfast", "-pix_fmt", "yuv420p",
                        "-movflags", "frag_keyframe+empty_moov", "-f", "mp4", "-"], capture_output=True, timeout=600, pass_fds=(vfd,))
    if r.returncode != 0 or not r.stdout:
        raise RuntimeError("couldn't take that part of the video out (" + (r.stderr.decode("utf-8", "replace").strip()[-120:] or "nothing there") + ")")
    return r.stdout


def _run_film(j: dict) -> None:
    """Film: the video model, about 5 seconds at a time. Each clip is given the outlines of what happens, a frame changed by
    the photo model for the look (when there is one), and the last frames of the clip before, so it carries straight on."""
    root, full = j["sources"][0]
    vfd = safepath.open_file(root, full, os.O_RDONLY | os.O_NONBLOCK)
    dfd = -1
    try:
        dur, audio = _probe(vfd)
        if dur <= 0:
            raise RuntimeError("couldn't read the video")
        start, length = j.get("start", 0.0), j.get("length", 0.0)
        n = frame_count(dur, FILM_FPS, start, length)
        if n < 1:
            raise RuntimeError("there are no frames in that part of the video")
        w, h = film_size(_src_aspect(vfd))
        seed = j.get("seed") or secrets.randbelow(2**48)
        dfd = _out_dir(j)
        j.update(total=n, done=0, skipped=0, failed_n=0)
        style = _read_at(dfd, "style.png")
        if j.get("photo_model") and not style and j.get("change", 1.0) >= 1:   # (below 100 %: it starts from the real frames)
            j["step"] = "style"                                 # (the look: the first frame, changed by the photo model)
            style = _edit(j, [_frame_at(vfd, start)], seed)
            _write_at(dfd, "style.png", style, j["user"])
        j["step"] = "frames"
        for first, frames, lead, new in film_clips(n):
            if j.get("cancel"):
                raise InterruptedError
            names = [frame_name(first + lead + i) for i in range(new)]
            if all(_exists_at(dfd, x) for x in names):
                j["skipped"] += new
                j["done"] += new
                continue
            before = [_read_at(dfd, frame_name(first + i)) for i in range(lead)]
            if not all(before):
                raise RuntimeError("frames from the clip before are missing - delete the frames folder to start again")
            uploaded: list[str] = []
            try:
                uploaded.append(_upload(_film_clip(vfd, start + first / FILM_FPS, frames), f"cyn-film-{secrets.token_hex(8)}.mp4", ""))
                before_names = [_upload(b, f"{secrets.token_hex(8)}.png") for b in before]
                uploaded += before_names
                style_name = ""
                if style:
                    style_name = _upload(style, f"{secrets.token_hex(8)}.png")
                    uploaded.append(style_name)
            except BaseException:
                _tidy_comfy(uploaded, [], "")
                raise
            j["state"] = "working"
            outs = _run_graph(j, graph_vace(j["prompt"], uploaded[0], style_name, before_names, seed, w, h, frames, j.get("change", 1.0)), uploaded)
            if len(outs) < lead + new:
                raise RuntimeError(f"the video model gave {len(outs)} frames, not {lead + new}")
            for name, data in zip(names, outs[lead:lead + new]):
                _write_at(dfd, name, data, j["user"])
            j["done"] += new
        _assemble(j, dfd, vfd, FILM_FPS, start, length, audio)
    finally:
        os.close(vfd)
        if dfd >= 0:
            os.close(dfd)


def _dev_edit(j: dict, sources: list[tuple[bytes, str]]) -> bytes:
    """(development) No ComfyUI: a moment's wait and a recoloured copy (or a fractal, from words)."""
    j["state"] = "working"
    for _ in range(int(os.environ.get("CYN_DEV_FUN_SECONDS", "6" if j.get("kind") not in ("batch", "video") else "1"))):
        if j.get("cancel"):
            raise InterruptedError
        time.sleep(1)
    if sources:
        return subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-i", "-", "-frames:v", "1", "-vf",
                               "scale=1024:-2,hue=h=40:s=1.4,eq=contrast=1.1", "-f", "image2pipe", "-vcodec", "png", "-"],
                              input=sources[0][0], capture_output=True).stdout
    return subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", "mandelbrot=s=1024x768", "-frames:v", "1",
                           "-f", "image2pipe", "-vcodec", "png", "-"], capture_output=True).stdout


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
    change: float = Field(1.0, ge=0.3, le=1.0)      # how much of each picture is repainted (less: stays closer to the original)


class MakeBody(BaseModel):
    folder: str = Field(..., max_length=4096)
    prompt: str = Field(..., min_length=2, max_length=1000)
    shape: str = Field("landscape", pattern=r"^(square|landscape|portrait)$")


class ManyBody(BaseModel):
    paths: list[str] = Field(default_factory=list, max_length=MAX_BATCH)    # photos, all in one folder
    folder: str = Field("", max_length=4096)                                 # or: every photo in this folder
    prompt: str = Field(..., min_length=2, max_length=1000)
    model: str = Field("", pattern=r"^(klein|qwen)?$")
    change: float = Field(1.0, ge=0.3, le=1.0)      # how much of each picture is repainted (less: stays closer to the original)


class VideoBody(BaseModel):
    path: str = Field(..., max_length=4096)
    prompt: str = Field(..., min_length=2, max_length=1000)
    fps: float = Field(8, ge=0.5, le=60)
    start: float = Field(0, ge=0)
    length: float = Field(0, ge=0)                  # (0: to the end)
    model: str = Field("", pattern=r"^(klein|qwen)?$")
    speed: str = Field("standard", pattern=r"^(finest|standard|faster|film)$")     # (film: the video model)
    steady: bool = False                            # show it the frame it just made, so the next one matches
    deflicker: bool = False
    smooth: bool = False                            # in-between frames up to the video's own rate
    change: float = Field(1.0, ge=0.3, le=1.0)      # how much of each picture is repainted (less: stays closer to the original)
    test_at: float = Field(-1, ge=-1)               # >= 0: just the frame at this second, to look at before doing them all
    seed: int = Field(0, ge=0, lt=2**48)            # (0: a new one; a test's seed again: the frames come out like the test)


SHAPES = {"square": (1024, 1024), "landscape": (1216, 832), "portrait": (832, 1216)}


@router.get("")
def overview(user=Depends(FILES_USER)):
    root = comfy_root()
    card = graphics_card()
    have = {k: have_model(k, root) for k in MODELS}
    models = {k: {"name": m["name"], "what": m["what"], "licence": m["licence"], "gb": m["gb"], "card_gb": m["card_gb"], "seconds": m["seconds"],
                  "have": have[k], "download": {x: y for x, y in _dl.get(k, {}).items()}} for k, m in MODELS.items()}
    with _cv:
        mine = [_public(_jobs[i]) for i in _order if _jobs[i]["owner"] == user["user"] and _jobs[i].get("kind") != "test"]
    video = {k: {"name": m["name"], "what": m["what"], "licence": m["licence"], "gb": m["gb"], "card_gb": m["card_gb"], "seconds": m["seconds"],
                 "have": have_model(k, root), "download": {x: y for x, y in _dl.get(k, {}).items()}} for k, m in VIDEO_MODELS.items()}
    return {"installed": bool(root), "running": bool(root) and comfy_up(), "card": card, "models": models, "video_models": video,
            "film": {"fps": FILM_FPS, "clip": CLIP, "overlap": OVERLAP},
            "suggested": suggest(card, have), "ideas": IDEAS, "jobs": mine[-20:], "admin": bool(user.get("admin"))}


def _job_base(user: dict, model: str, prompt: str, share: dict, folder: str, folder_path: str, stem: str) -> dict:
    m = _all_models()[model]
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
    j.update(sources=sources, source_name=name, change=body.change)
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


def out_name(prompt: str) -> str:
    """The new folder's name: the same words give the same folder, so asking again carries on (pure; unit tested)."""
    return f"{_slug(prompt)} (AI)"


@router.post("/many")
def have_fun_many(body: ManyBody, user=Depends(FILES_USER)):
    """The same change on many photos: into a new folder next to them ("<what was asked> (AI)"), same names, as PNG."""
    model = _ready_model(body.model)
    if body.folder:
        share, folder = files.resolve(user, body.folder)
        if not os.path.isdir(folder):
            raise HTTPException(404, "no such folder")
        folder_path = body.folder.rstrip("/")
        fd = safepath.open_dir(os.path.realpath(share["path"]), folder)
        try:
            found = sorted(n for n in os.listdir(fd) if n.lower().endswith(PHOTO_EXT) and not n.startswith(".")
                           and stat.S_ISREG(os.stat(n, dir_fd=fd, follow_symlinks=False).st_mode))
        finally:
            os.close(fd)
        fulls = [os.path.join(folder, n) for n in found]
    else:
        if not body.paths:
            raise HTTPException(400, "no photos picked")
        folder_path = body.paths[0].rsplit("/", 1)[0]
        if any(p.rsplit("/", 1)[0] != folder_path for p in body.paths):
            raise HTTPException(400, "pick photos from one folder")
        share, folder = files.resolve(user, folder_path)
        fulls = []
        for p in body.paths:
            _s, full = files.resolve(user, p)
            if not full.lower().endswith(PHOTO_EXT) or not os.path.isfile(full):
                raise HTTPException(415, f"{p.rsplit('/', 1)[-1]} isn't a photo")
            fulls.append(full)
    if not fulls:
        raise HTTPException(404, "no photos in that folder")
    if len(fulls) > MAX_BATCH:
        raise HTTPException(413, f"{len(fulls)} photos - {MAX_BATCH} at most in one go")
    stems = [os.path.splitext(os.path.basename(f))[0].lower() for f in fulls]
    if len(set(stems)) != len(stems):
        raise HTTPException(409, "two photos have the same name with a different ending (e.g. .jpg and .png) - "
                                 "they'd make the same picture; pick one of them")
    files.resolve(user, folder_path, write=True)                       # (the new folder goes next to them)
    root = os.path.realpath(share["path"])
    j = _job_base(user, model, body.prompt, share, folder, folder_path, "")
    name = out_name(body.prompt)
    j.update(kind="batch", sources=[(root, f) for f in fulls], source_name=f"{len(fulls)}", out_name=name,
             out=f"{folder_path}/{name}", total=len(fulls), done=0, change=body.change)
    return _add(j)


@router.get("/video-info")
def video_info(path: str, user=Depends(FILES_USER)):
    """How long a video is (to work out how many frames, and how long they'd take)."""
    share, full = files.resolve(user, path)
    if not full.lower().endswith(VIDEO_EXT) or not os.path.isfile(full):
        raise HTTPException(415, "that isn't a video")
    if DEV:
        return {"duration": 60.0, "audio": True, "fps": 29.97}
    fd = safepath.open_file(os.path.realpath(share["path"]), full, os.O_RDONLY | os.O_NONBLOCK)
    try:
        dur, audio = _probe(fd)
        fps = _src_fps(fd)
    finally:
        os.close(fd)
    return {"duration": dur, "audio": audio, "fps": fps}


@router.post("/video")
def have_fun_video(body: VideoBody, user=Depends(FILES_USER)):
    """A video, frame by frame: split at fps, each frame changed the same way (into "<video> - <what> (frames, 8 fps)/"),
    then put back together with the sound ("<video> - <what>.mp4", next to it). speed "film": the video model instead,
    about 5 seconds at a time at 16 frames a second (its look from a frame changed by the photo model, when there is one)."""
    film = body.speed == "film"
    if film:
        if not comfy_root():
            raise HTTPException(409, "install the Image generator app (ComfyUI) in Package Center first")
        if not have_model("vace"):
            raise HTTPException(409, f"{VIDEO_MODELS['vace']['name']} isn't on the NAS yet")
        have = {k: have_model(k) for k in MODELS}
        photo_model = body.model if body.model and have.get(body.model) else suggest(graphics_card(), have)
        model, body.fps = "vace", float(FILM_FPS)
    else:
        model = _ready_model(body.model)
    share, full = files.resolve(user, body.path)
    if not full.lower().endswith(VIDEO_EXT) or not os.path.isfile(full):
        raise HTTPException(415, "that isn't a video")
    if body.test_at >= 0:
        return _add_test(user, body, share, full, photo_model if film else model)
    folder_path = body.path.rsplit("/", 1)[0]
    files.resolve(user, folder_path, write=True)
    root = os.path.realpath(share["path"])
    fd = safepath.open_file(root, full, os.O_RDONLY | os.O_NONBLOCK)
    try:
        dur, _a = (60.0, True) if DEV else _probe(fd)
    finally:
        os.close(fd)
    if dur <= 0:
        raise HTTPException(415, "couldn't read that video")
    n = frame_count(dur, body.fps, body.start, body.length)
    if n < 1:
        raise HTTPException(400, "there are no frames in that part of the video")
    if n > (MAX_FILM_FRAMES if film else MAX_FRAMES):
        if film:
            raise HTTPException(413, "that's more than 3 hours - pick a shorter part")
        raise HTTPException(413, f"that's {n} frames - {MAX_FRAMES} at most: pick fewer frames a second, or a shorter part")
    stem = os.path.splitext(os.path.basename(full))[0]
    speed = body.speed if (body.speed != "finest" or model == "qwen") else "standard"
    j = _job_base(user, model, body.prompt, share, os.path.dirname(full), folder_path, stem)
    if film:            # (estimate: per frame - a clip makes CLIP - OVERLAP new ones)
        j.update(estimate=max(1, round(j["estimate"] / (CLIP - OVERLAP))), photo_model=photo_model, steady=False)
    else:
        j["estimate"] = round(j["estimate"] * speed_factor(speed, body.steady))
    # (Finest and Faster paint differently - other sizes, other detail: their frames get a folder of their own)
    tag = f" [{speed}]" if speed != "standard" else ""
    name = f"{stem} - {_slug(body.prompt)}{tag} (frames, {body.fps:g} fps)"   # (the rate on the folder: Make a video reads it back)
    if not tag and os.path.isdir(os.path.join(os.path.dirname(full), f"{stem} - {_slug(body.prompt)} (frames)")):
        name = f"{stem} - {_slug(body.prompt)} (frames)"                    # (one started before the rate was on the name: carry on in it)
    if body.seed:
        j["seed"] = body.seed
    j.update(kind="video", sources=[(root, full)], source_name=os.path.basename(full), out_name=name, out=f"{folder_path}/{name}",
             fps=body.fps, start=body.start, length=body.length, total=n, done=0, step="frames",
             speed=speed, steady=body.steady and not film, deflicker=body.deflicker, smooth=body.smooth, change=body.change)
    return _add(j)


def _add_test(user: dict, body: VideoBody, share: dict, full: str, model: str) -> dict:
    """One frame with these settings, kept in memory (nothing is written next to the video): to look at before doing them all.
    Film: the frame the video model takes its look from (the photo model's)."""
    with _cv:      # (only the newest test of each person keeps its pictures)
        for o in _jobs.values():
            if o["owner"] == user["user"] and o.get("kind") == "test":
                o.pop("preview", None), o.pop("original", None)
    speed = body.speed if body.speed in ("finest", "faster") and (body.speed != "finest" or model == "qwen") else "standard"
    j = _job_base(user, model, body.prompt, share, os.path.dirname(full), body.path.rsplit("/", 1)[0], "test")
    j.update(kind="test", sources=[(os.path.realpath(share["path"]), full)], source_name=os.path.basename(full), at=body.test_at,
             speed=speed, change=body.change, seed=body.seed or secrets.randbelow(2**48) or 1, total=1, done=0,
             estimate=round(j["estimate"] * speed_factor(speed, False)))
    return _add(j)


def _run_test(j: dict) -> None:
    root, full = j["sources"][0]
    if DEV:
        src = (subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc2=size=720x480", "-frames:v", "1",
                               "-f", "image2pipe", "-vcodec", "png", "-"], capture_output=True).stdout, ".png")
    else:
        vfd = safepath.open_file(root, full, os.O_RDONLY | os.O_NONBLOCK)
        try:
            src = _frame_at(vfd, j["at"])
        finally:
            os.close(vfd)
    if j.get("speed") == "finest" and j["model"] == "qwen":
        _get_finest(j)
    j["preview"] = _edit(j, [src], j["seed"])
    j["original"] = src[0]
    j["done"] = 1
    j["state"] = "done"


@router.get("/jobs/{jid}/picture")
def test_picture(jid: str, which: str = "after", user=Depends(FILES_USER)):
    """A test frame: as it is in the video (before) or changed (after)."""
    j = _jobs.get(jid)
    if not j or j["owner"] != user["user"] or j.get("kind") != "test":
        raise HTTPException(404, "no such picture")
    data = j.get("original" if which == "before" else "preview")
    if not data:
        raise HTTPException(404, "that test picture is gone - test again")
    return Response(data, media_type="image/png", headers={"Cache-Control": "no-store"})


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
