"""AI models for this NAS: a short, hand-picked list rated for this machine's graphics card and memory, with
download (progress) and delete - so nobody has to know Ollama's exact model names. Models live in Ollama (the
"Open WebUI + Ollama" app), so whatever is downloaded here shows up in Open WebUI too, and the other way round.

How a model runs depends on where it fits. Each word the model writes reads all of its (active) weights once:
the graphics card's own memory does that several times faster than system memory, so a model that fits on the
card is fast, one that spills into system memory is as slow as the part in memory - unless it is a "mixture of
experts" model, which reads only a small slice of itself per word.
"""
import json
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.request

import psutil
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from . import assistant
from .auth import require_admin

router = APIRouter(prefix="/api/assistant/library", tags=["assistant"])

# name, download GB, memory GB to run with an 8K context, share of weights read per word (MoE < 1),
# strengths, weaknesses, good for the NAS Assistant (uses its look-up tools well)
LIBRARY = [
    ("qwen2.5:3b", 1.9, 3, 1, "Small and quick - fine without a graphics card", "Simple questions only; often wrong on facts", False),
    ("qwen2.5:7b", 4.7, 6, 1, "Good all-rounder; looks things up well for the NAS Assistant", "Makes up details more than bigger models", True),
    ("llama3.1:8b", 4.9, 6, 1, "Meta's all-rounder; writes naturally and chats well", "Average at maths and logic", True),
    ("gemma3:12b", 8.1, 10, 1, "Google's model; can also look at photos you add to a chat", "Less good at using the NAS Assistant's tools", False),
    ("qwen2.5:14b", 9.0, 10.5, 1, "Noticeably smarter than the 7b and makes less up; great for the NAS Assistant", "Needs a 12 GB card to be fast", True),
    ("qwen3:8b", 5.2, 7, 1, "Good at using tools for its size: agents, the smart home, automations", "Thinks before answering, so it starts a little slower", True),
    ("qwen3:14b", 9.3, 11, 1, "Thinks before answering: good at maths, puzzles and tricky questions", "Slower to start answering", True),
    ("phi4:14b", 9.1, 10.5, 1, "Microsoft's model; strong at logic and maths", "Plain writing; weaker in languages other than English", False),
    ("qwen2.5-coder:14b", 9.0, 10.5, 1, "Writes and explains code and scripts (bash, Python, PowerShell)", "Not meant for general chat", False),
    ("gpt-oss:20b", 14, 15, 0.2, "OpenAI's open model; good reasoning, and quick for its size (mixture of experts)", "Wants a 16 GB card to be fully fast", True),
    ("qwen3:30b-a3b", 19, 20, 0.12, "30b of knowledge but reads only 3b per word: the smartest that still feels quick on a mid-size card", "19 GB download; needs plenty of memory", True),
    ("gemma3:27b", 17, 19, 1, "Writes very well and sees photos", "Slow unless it fits on the card (24 GB)", False),
    ("qwen3:32b", 20, 22, 1, "Very clever; thinks before answering", "Slow unless the card has 24 GB", True),
    ("llama3.3:70b", 43, 46, 1, "Close to the big cloud models", "Needs a 48 GB card - or lots of memory and patience", True),
    # hidden gems: less known, much liked (shown in their own section)
    ("minicpm-v", 5.5, 7, 1, "Reads photos of documents surprisingly well: receipts, screenshots, handwriting, tables", "Plain at ordinary chat", False),
    ("moondream", 1.7, 2.5, 1, "Tiny and very fast at describing photos", "Short, simple descriptions; no general chat", False),
    ("granite3.3:8b", 4.9, 6.5, 1, "Careful, businesslike: summaries and answers from documents", "Dry; not for creative writing", True),
    ("hermes3:8b", 4.7, 6, 1, "A fan favourite for stories and role-play; follows instructions closely", "Average at facts and maths", False),
    ("dolphin3:8b", 4.9, 6.5, 1, "Re-trained to refuse less and just answer", "Fewer safety brakes - judge its answers yourself", False),
    ("cogito:14b", 9.0, 10.5, 1, "Switches between quick answers and thinking first", "Less known, so fewer tips online", True),
    ("olmo2:13b", 8.4, 10, 1, "The most open model: even its training data is published", "A step behind the best at the same size", False),
    ("mistral-small3.2:24b", 15, 16.5, 1, "Often called the best mid-size all-rounder: precise, few refusals, good in European languages", "Needs a 16 GB card to be fast", True),
    ("devstral:24b", 14, 16, 1, "Built for coding agents that work through a whole project", "Meant for code only", False),
    ("command-r:35b", 19, 22, 1, "Answers from your documents with sources", "Slow without a 24 GB card", True),
]
GEMS = {"minicpm-v", "moondream", "granite3.3:8b", "hermes3:8b", "dolphin3:8b", "cogito:14b", "olmo2:13b", "mistral-small3.2:24b", "devstral:24b", "command-r:35b"}
# what each is best for, in plain words (shown as "Best for")
USES = {
    "qwen2.5:3b": "Quick questions on a NAS without a graphics card",
    "qwen2.5:7b": "Everyday questions and the NAS Assistant on a smaller card (6-8 GB)",
    "llama3.1:8b": "Chatting, emails and letters, brainstorming",
    "gemma3:12b": "\"What's in this photo?\", reading a screenshot or a scanned letter, writing",
    "qwen2.5:14b": "Everyday use and the NAS Assistant - the best first pick with a 12 GB card",
    "qwen3:8b": "Agents (Hermes), Home Assistant voice control and n8n automations on a 8-12 GB card",
    "qwen3:14b": "Homework, maths, planning, \"think this through with me\"",
    "phi4:14b": "Logic puzzles, maths and science questions",
    "qwen2.5-coder:14b": "Scripts for the NAS, Excel formulas, fixing or explaining code",
    "gpt-oss:20b": "Harder questions and longer reasoning when you can wait a little",
    "qwen3:30b-a3b": "The clever one: tricky questions, long documents, careful answers - while still quick",
    "gemma3:27b": "Polished writing (stories, letters, reports) and photos, when speed doesn't matter",
    "qwen3:32b": "The hardest questions, when you can wait",
    "llama3.3:70b": "Experiments on very large machines",
    "minicpm-v": "\"What's the total on this receipt?\", reading screenshots, forms and handwriting",
    "moondream": "Quickly describing or tagging lots of photos",
    "granite3.3:8b": "Work documents: summaries, answers from your files, emails",
    "hermes3:8b": "Stories, role-play and characters",
    "dolphin3:8b": "Tinkering, when other models are too cautious",
    "cogito:14b": "Mixed use: quick chats and the occasional hard question",
    "olmo2:13b": "Curiosity: a fully transparent model",
    "mistral-small3.2:24b": "Everyday use when you want a notch better answers, also in French, German or Spanish",
    "devstral:24b": "Bigger programming jobs",
    "command-r:35b": "Asking questions about many documents (Open WebUI Knowledge)",
}
# who makes each family, and the chat app people may know it from (smaller open relatives, not the app's own model)
MAKERS = {
    "qwen": "Alibaba - the company behind the Qwen Chat app",
    "llama": "Meta - the family behind Meta AI in Facebook, WhatsApp and Instagram",
    "gemma": "Google - an open, smaller sibling of Gemini",
    "phi": "Microsoft",
    "gpt-oss": "OpenAI - the makers of ChatGPT (their open model, a step below the ChatGPT app)",
    "deepseek": "DeepSeek - the company behind the DeepSeek app",
    "mistral": "Mistral AI - the company behind the Le Chat app",
    "devstral": "Mistral AI - the company behind the Le Chat app",
    "minicpm": "OpenBMB - a lab from Tsinghua University and ModelBest (China)",
    "moondream": "Moondream - a small startup",
    "granite": "IBM",
    "hermes": "Nous Research - a community research lab",
    "dolphin": "Eric Hartford - one person, re-training other models",
    "cogito": "Deep Cogito - a startup",
    "olmo": "Allen Institute for AI - a non-profit",
    "command-r": "Cohere - a Canadian company making AI for businesses",
}


# Our own rating out of 5: how good its answers are at what it's made for (an opinion from using them and
# from what people report - not a benchmark, and not speed: the fit badge says how fast it runs here).
SCORES = {
    "qwen2.5:3b": 2.6, "qwen2.5:7b": 3.4, "llama3.1:8b": 3.3, "gemma3:12b": 3.8, "qwen2.5:14b": 3.9, "qwen3:8b": 3.7, "qwen3:14b": 4.1,
    "phi4:14b": 3.9, "qwen2.5-coder:14b": 4.0, "gpt-oss:20b": 4.3, "qwen3:30b-a3b": 4.4, "gemma3:27b": 4.3,
    "qwen3:32b": 4.5, "llama3.3:70b": 4.6,
    "minicpm-v": 3.8, "moondream": 2.8, "granite3.3:8b": 3.4, "hermes3:8b": 3.4, "dolphin3:8b": 3.2, "cogito:14b": 4.0,
    "olmo2:13b": 3.5, "mistral-small3.2:24b": 4.4, "devstral:24b": 4.2, "command-r:35b": 3.9,
}


def maker(name: str) -> str:
    return next((v for k, v in MAKERS.items() if name.startswith(k)), "")


# "I want to..." -> which model (first one that runs well here is suggested)
TASKS = [
    ("Ask everyday questions, write emails", ["qwen2.5:14b", "qwen2.5:7b", "llama3.1:8b", "qwen2.5:3b"]),
    ("Use the NAS Assistant (drives, storage, my files)", ["qwen2.5:14b", "qwen2.5:7b", "llama3.1:8b"]),
    ("Ask about a photo or a scanned letter", ["gemma3:12b", "minicpm-v", "gemma3:27b"]),
    ("Get help with maths, homework or planning", ["qwen3:14b", "phi4:14b", "qwen2.5:7b"]),
    ("Write a script, formula or code", ["qwen2.5-coder:14b", "qwen2.5:7b"]),
    ("Tricky questions and long documents (the clever one)", ["qwen3:30b-a3b", "gpt-oss:20b", "qwen3:14b"]),
    ("Polished stories, letters and reports", ["gemma3:27b", "gemma3:12b", "llama3.1:8b"]),
]
NAMES = {m[0] for m in LIBRARY}
_pulls: dict[str, dict] = {}          # name -> {"done": bytes, "total": bytes, "status": str, "error": str}
_lock = threading.Lock()


def card_memory_gb() -> float:
    """The NVIDIA card's own memory, 0 without one (or without its driver)."""
    if not shutil.which("nvidia-smi"):
        return 0.0
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=memory.total", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=10).stdout
        return round(max(int(x) for x in out.split()) / 1024, 1)
    except (OSError, ValueError, subprocess.SubprocessError):
        return 0.0


def rate(need: float, active: float, card: float, memory: float) -> str:
    """Where a model would run here (pure; unit tested):
    card  - all on the graphics card: fast
    split - partly in system memory, but a mixture of experts, so still fairly quick
    slow  - a big share in system memory (or no card at all): works, a few words a second
    no    - doesn't fit (leaves the NAS too little memory for its own work)"""
    spare = memory * 0.75 - 4               # what system memory can lend without starving the NAS
    if card and need <= card - 0.5:
        return "card"
    if need > card + spare:
        return "no"
    in_memory = need - card if card else need
    if active < 0.5 and card:
        return "split"
    if not card:
        return "slow" if need <= 12 else "no"
    return "split" if in_memory <= need * 0.15 else "slow"


def installed() -> dict[str, int]:
    try:
        return {m["name"]: int(m.get("size", 0)) for m in assistant._ollama("/api/tags").get("models", [])}
    except (urllib.error.URLError, OSError, ValueError, TimeoutError):
        return {}


@router.get("")
def library(_=Depends(require_admin)):
    card, memory = card_memory_gb(), round(psutil.virtual_memory().total / 1024 ** 3, 1)
    have = installed()
    with _lock:
        pulls = {k: dict(v) for k, v in _pulls.items()}
    rows = [{"name": n, "download_gb": dl, "fit": rate(need, act, card, memory), "good": good, "bad": bad, "assistant": tools, "use": USES.get(n, ""), "maker": maker(n), "gem": n in GEMS, "score": SCORES.get(n),
             "installed": n in have, "size": have.get(n, 0), "pull": pulls.get(n)} for n, dl, need, act, good, bad, tools in LIBRARY]
    fits = {r["name"]: r["fit"] for r in rows}
    tasks = [{"task": task, "model": next((m for m in ms if fits.get(m) in ("card", "split")),
                                          next((m for m in ms if fits.get(m) == "slow"), ""))} for task, ms in TASKS]
    others = [{"name": n, "size": s, "installed": True, "maker": maker(n)} for n, s in sorted(have.items()) if n not in NAMES]
    return {"card_gb": card, "memory_gb": memory, "ollama": bool(have) or assistant._ollama_up(),
            "models": rows, "tasks": tasks, "others": others, "pulls": pulls}


def _pull(name: str) -> None:
    req = urllib.request.Request(assistant.OLLAMA + "/api/pull", data=json.dumps({"model": name, "stream": True}).encode(),
                                 headers={"Content-Type": "application/json"}, method="POST")
    st = _pulls[name]
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            for line in r:
                try:
                    ev = json.loads(line)
                except ValueError:
                    continue
                with _lock:
                    if ev.get("error"):
                        st["error"] = ev["error"]
                    st["status"] = ev.get("status", st["status"])
                    if ev.get("total"):
                        st["total"], st["done"] = int(ev["total"]), int(ev.get("completed", 0))
        with _lock:
            if not st["error"]:
                st["status"], st["finished"] = "success", True
    except (urllib.error.URLError, OSError, TimeoutError) as e:
        with _lock:
            st["error"] = str(getattr(e, "reason", e))
    finally:
        with _lock:
            st["running"] = False
            st["ended"] = time.time()


class Pull(BaseModel):
    name: str = Field(min_length=1, max_length=100, pattern=r"^[a-z0-9][a-z0-9._-]{0,60}(:[a-z0-9][a-z0-9._-]{0,40})?$")


@router.post("/pull")
def pull(body: Pull, _=Depends(require_admin)):
    if not assistant._ollama_up():
        raise HTTPException(409, "The AI engine isn't running - install the 'Open WebUI + Ollama' app first.")
    with _lock:
        if (_pulls.get(body.name) or {}).get("running"):
            return {"ok": True, "already": True}
        _pulls[body.name] = {"done": 0, "total": 0, "status": "starting", "error": "", "running": True, "finished": False}
    threading.Thread(target=_pull, args=(body.name,), daemon=True).start()
    return {"ok": True}


@router.delete("/{name}")
def delete(name: str, _=Depends(require_admin)):
    if name not in installed():
        raise HTTPException(404, "no such model on this NAS")
    req = urllib.request.Request(assistant.OLLAMA + "/api/delete", data=json.dumps({"model": name}).encode(),
                                 headers={"Content-Type": "application/json"}, method="DELETE")
    try:
        urllib.request.urlopen(req, timeout=60).read()
    except (urllib.error.URLError, OSError) as e:
        raise HTTPException(502, f"Ollama: {getattr(e, 'reason', e)}") from e
    with _lock:
        _pulls.pop(name, None)
    return {"ok": True}
