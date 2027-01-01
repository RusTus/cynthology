import json
import os
import threading
import time
from email.parser import BytesParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

os.environ["CYN_DEV"] = "1"

import pytest  # noqa: E402
from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from cairnstone import auth, files, photofun, shares  # noqa: E402

PNG = b"\x89PNG\r\n\x1a\n" + b"made by the fake" * 10


# ---------- pure parts ----------

def _links_ok(g: dict) -> None:
    """Every [node, output] reference points at a node that exists."""
    for node in g.values():
        for v in node["inputs"].values():
            if isinstance(v, list) and len(v) == 2 and isinstance(v[1], int) and isinstance(v[0], str):
                assert v[0] in g, v


def test_klein_graph_edits_and_makes():
    g = photofun.graph_klein("put a hat on him", ["cyn-fun/a.jpg", "cyn-fun/b.png"], 7)
    _links_ok(g)
    assert g["load0"]["inputs"]["image"] == "cyn-fun/a.jpg" and g["load1"]["inputs"]["image"] == "cyn-fun/b.png"
    assert g["guider"]["inputs"]["positive"] == ["rpos1", 0] and g["rpos1"]["inputs"]["conditioning"] == ["rpos0", 0]
    assert g["sigmas"]["inputs"]["width"] == ["size", 0] and g["noise"]["inputs"]["noise_seed"] == 7
    assert g["save"]["class_type"] == "SaveImage"
    g = photofun.graph_klein("a lighthouse in a storm", [], 1, (1216, 832))
    _links_ok(g)
    assert "load0" not in g and g["empty"]["inputs"]["width"] == 1216 and g["guider"]["inputs"]["positive"] == ["pos", 0]


def test_qwen_graph():
    g = photofun.graph_qwen("make it snow", ["cyn-fun/a.jpg", "cyn-fun/b.jpg"], 3)
    _links_ok(g)
    assert g["pos"]["inputs"]["image2"] == ["scale1", 0] and g["neg"]["inputs"]["prompt"] == ""
    assert g["sample"]["inputs"]["model"] == ["lora", 0] and g["sample"]["inputs"]["steps"] == 4


def test_finest_and_faster_graphs():
    g = photofun.graph_qwen("make it snow", ["cyn-fun/a.jpg"], 3, steps=8)
    _links_ok(g)
    assert g["sample"]["inputs"]["steps"] == 8 and g["lora"]["inputs"]["lora_name"] == photofun.FINEST[1]
    g = photofun.graph_qwen("make it snow", ["cyn-fun/a.jpg", "cyn-fun/b.jpg"], 3, mp=photofun.FASTER_MP)
    _links_ok(g)
    assert g["scale0"]["class_type"] == "ImageScaleToTotalPixels" and g["scale0"]["inputs"]["megapixels"] == 0.4
    assert g["scale1"]["class_type"] == "FluxKontextImageScale" and g["latent"]["inputs"]["pixels"] == ["scale0", 0]
    g = photofun.graph_klein("make it snow", ["cyn-fun/a.jpg"], 3, mp=0.4)
    assert g["scale0"]["inputs"]["megapixels"] == 0.4
    assert photofun.speed_factor("standard") == 1 and photofun.speed_factor("faster") < 0.5 < 1.5 < photofun.speed_factor("finest")
    assert photofun.speed_factor("standard", steady=True) == 1.3


def test_which_model_and_how_long():
    assert photofun.suggest({"gb": 6}, {"klein": True, "qwen": True}) == "klein"
    assert photofun.suggest({"gb": 16}, {"klein": True, "qwen": True}) == "qwen"
    assert photofun.suggest({}, {"qwen": True}) == "qwen"
    assert photofun.suggest({"gb": 24}, {}) == ""
    k = photofun.MODELS["klein"]
    assert photofun.estimate(k, {}) == k["seconds"]["cpu"]
    assert photofun.estimate(k, {"gb": 12}) == k["seconds"]["gpu"]
    assert photofun.estimate(photofun.MODELS["qwen"], {"gb": 6}) == photofun.MODELS["qwen"]["seconds"]["gpu"] * 4


def test_names_of_new_pictures():
    assert photofun._slug("Put a cowboy hat on him.") == "Put a cowboy hat on him"
    assert photofun._slug("a/b\\c:d*e?") == "a b c d e"
    assert photofun._slug("../..") == ". ." or "/" not in photofun._slug("../..")
    long = photofun._slug("make it look like an oil painting by an old Dutch master with lots of dramatic light")
    assert len(long) <= 48 and not long.endswith(" ")
    assert photofun._slug("***") == "AI"


# ---------- with a stand-in for ComfyUI ----------

class FakeComfy:
    def __init__(self, root, slow=False, fail=False):
        self.root, self.slow, self.fail = root, slow, fail
        self.prompts, self.deleted, self.interrupted, self.uploads = [], [], [], []
        self.started = 0.0
        fake = self

        class H(BaseHTTPRequestHandler):
            def _send(self, code, body, ctype="application/json"):
                body = body if isinstance(body, bytes) else json.dumps(body).encode()
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                if self.path == "/system_stats":
                    return self._send(200, {"system": {}})
                if self.path.startswith("/history/"):
                    pid = self.path.rsplit("/", 1)[1]
                    if pid in fake.deleted or not fake.prompts:
                        return self._send(200, {})
                    if fake.fail:
                        return self._send(200, {pid: {"status": {"status_str": "error", "completed": False, "messages": [
                            ["execution_error", {"exception_message": "out of memory"}]]}, "outputs": {}}})
                    if fake.slow:
                        return self._send(200, {pid: {"status": {"status_str": "running"}, "outputs": {}}})
                    out = os.path.join(fake.root, "output", "cyn-fun")
                    os.makedirs(out, exist_ok=True)
                    with open(os.path.join(out, "out_00001_.png"), "wb") as f:
                        f.write(PNG)
                    return self._send(200, {pid: {"status": {"status_str": "success", "completed": True}, "outputs": {
                        "save": {"images": [{"filename": "out_00001_.png", "subfolder": "cyn-fun", "type": "output"}]}}}})
                if self.path.startswith("/view?"):
                    return self._send(200, PNG, "image/png")
                self._send(404, {})

            def do_POST(self):
                body = self.rfile.read(int(self.headers["Content-Length"]))
                if self.path == "/upload/image":
                    msg = BytesParser().parsebytes(b"Content-Type: " + self.headers["Content-Type"].encode() + b"\r\n\r\n" + body)
                    parts = {p.get_param("name", header="content-disposition"): p for p in msg.get_payload()}
                    img, sub = parts["image"], parts["subfolder"].get_payload()
                    d = os.path.join(fake.root, "input", sub)
                    os.makedirs(d, exist_ok=True)
                    with open(os.path.join(d, img.get_filename()), "wb") as f:
                        f.write(img.get_payload(decode=True))
                    fake.uploads.append((img.get_filename(), img.get_payload(decode=True)))
                    return self._send(200, {"name": img.get_filename(), "subfolder": sub, "type": "input"})
                j = json.loads(body or b"{}")
                if self.path == "/prompt":
                    if "nope" in json.dumps(j["prompt"]):
                        return self._send(400, {"error": {"message": "Prompt outputs failed validation"},
                                                "node_errors": {"unet": {"class_type": "UNETLoader", "errors": [
                                                    {"message": "Value not in list", "details": "unet_name"}]}}})
                    fake.prompts.append(j)
                    fake.started = time.time()
                    return self._send(200, {"prompt_id": f"p{len(fake.prompts)}", "number": 1})
                if self.path == "/history":
                    fake.deleted += j.get("delete", [])
                elif self.path == "/interrupt":
                    fake.interrupted.append(j)
                self._send(200, {})

            def log_message(self, *a):
                pass

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}"


@pytest.fixture
def comfy(tmp_path, monkeypatch):
    root = tmp_path / "ComfyUI"
    root.mkdir()
    fakes = []

    def make(**kw):
        f = FakeComfy(str(root), **kw)
        fakes.append(f)
        monkeypatch.setattr(photofun, "COMFY", f.url)
        return f
    monkeypatch.setattr(photofun, "DEV", False)
    monkeypatch.setattr(photofun, "comfy_root", lambda: str(root))
    monkeypatch.setattr(photofun, "time", type("T", (), {"time": staticmethod(time.time), "sleep": staticmethod(lambda s: time.sleep(0.01))}))
    yield make
    for f in fakes:
        f.srv.shutdown()


def _job(tmp_path, prompt="put a hat on him", photo="Dad.jpg"):
    folder = tmp_path / "photos" / "Family"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / photo).write_bytes(b"\xff\xd8 the original")
    return {"id": "j1", "owner": "alice", "user": {"user": "alice"}, "state": "starting", "prompt": prompt, "model": "klein",
            "error": "", "result": "", "added": time.time(), "root": str(tmp_path / "photos"), "folder": str(folder),
            "folder_path": "/photos/Family", "stem": os.path.splitext(photo)[0],
            "sources": [(str(tmp_path / "photos"), str(folder / photo))]}


def test_a_photo_changed_and_everything_tidied(tmp_path, comfy):
    fake = comfy()
    j = _job(tmp_path)
    photofun.run_job(j)
    assert j["state"] == "done", j["error"]
    folder = tmp_path / "photos" / "Family"
    assert j["result"] == "/photos/Family/Dad - put a hat on him.png"
    assert (folder / "Dad - put a hat on him.png").read_bytes() == PNG
    assert (folder / "Dad.jpg").read_bytes() == b"\xff\xd8 the original"          # the original is untouched
    assert fake.uploads[0][1] == b"\xff\xd8 the original"
    graph = fake.prompts[0]["prompt"]
    assert graph["load0"]["inputs"]["image"].startswith("cyn-fun/") and graph["pos"]["inputs"]["text"] == "put a hat on him"
    # ComfyUI keeps nothing: not the photo, not the picture, not its note of the job
    left = [os.path.join(d, f) for d, _s, fs in os.walk(tmp_path / "ComfyUI") for f in fs]
    assert left == [] and fake.deleted == ["p1"]
    assert "save" in graph
    assert "sources" not in j and j["finished"]
    # the same again: a new name, never over the first one
    j2 = _job(tmp_path)
    photofun.run_job(j2)
    assert j2["state"] == "done" and fake.deleted == ["p1", "p2"] and j2["result"] != j["result"] and (folder / "Dad - put a hat on him.png").read_bytes() == PNG
    assert len(list(folder.iterdir())) == 3


def test_a_failure_says_why_and_leaves_nothing(tmp_path, comfy):
    fake = comfy(fail=True)
    j = _job(tmp_path)
    photofun.run_job(j)
    assert j["state"] == "failed" and "out of memory" in j["error"]
    assert sorted(os.listdir(tmp_path / "photos" / "Family")) == ["Dad.jpg"]
    assert [f for _d, _s, fs in os.walk(tmp_path / "ComfyUI") for f in fs] == [] and fake.deleted == ["p1"]
    comfy()
    j = _job(tmp_path, prompt="nope")
    photofun.run_job(j)
    assert j["state"] == "failed" and "UNETLoader: Value not in list" in j["error"]


def test_stop_while_it_works(tmp_path, comfy):
    fake = comfy(slow=True)
    j = _job(tmp_path)
    t = threading.Thread(target=photofun.run_job, args=(j,))
    t.start()
    for _ in range(500):
        if j["state"] == "working":
            break
        time.sleep(0.01)
    j["cancel"] = True
    t.join(10)
    assert j["state"] == "cancelled" and fake.interrupted and fake.deleted == ["p1"]
    assert sorted(os.listdir(tmp_path / "photos" / "Family")) == ["Dad.jpg"]


def test_a_picture_from_words(tmp_path, comfy):
    fake = comfy()
    j = _job(tmp_path, prompt="a lighthouse in a storm")
    j.update(sources=[], stem="Picture", size=photofun.SHAPES["portrait"])
    photofun.run_job(j)
    assert j["state"] == "done" and j["result"] == "/photos/Family/Picture - a lighthouse in a storm.png"
    assert fake.uploads == [] and fake.prompts[0]["prompt"]["empty"]["inputs"]["height"] == 1216


def test_resumed_download(tmp_path, monkeypatch):
    data = os.urandom(5000)

    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            start = int(self.headers.get("Range", "bytes=0-")[6:].rstrip("-") or 0)
            self.send_response(206 if start else 200)
            self.send_header("Content-Length", str(len(data) - start))
            self.end_headers()
            self.wfile.write(data[start:])

        def log_message(self, *a):
            pass
    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        dest = tmp_path / "model.safetensors"
        (tmp_path / "model.safetensors.part").write_bytes(data[:1234])
        seen = []
        photofun._fetch(f"http://127.0.0.1:{srv.server_address[1]}/m", str(dest), lambda a, b: seen.append((a, b)))
        assert dest.read_bytes() == data and not (tmp_path / "model.safetensors.part").exists()
        assert seen[0] == (1234, 5000) and seen[-1] == (5000, 5000)
    finally:
        srv.shutdown()


# ---------- the API ----------

USER = {"user": "alice", "admin": False}


@pytest.fixture
def api(tmp_path, monkeypatch):
    root = tmp_path / "photos"
    (root / "Family").mkdir(parents=True)
    (root / "Family" / "Dad.jpg").write_bytes(b"\xff\xd8")
    (root / "Family" / "notes.txt").write_text("x")
    other = tmp_path / "theirs"
    other.mkdir()
    (other / "Them.jpg").write_bytes(b"\xff\xd8")
    sh = [{"name": "photos", "path": str(root), "read_users": ["alice"], "write_users": ["alice"]},
          {"name": "theirs", "path": str(other), "read_users": ["alice"], "write_users": []}]
    monkeypatch.setattr(shares, "load", lambda: sh)
    monkeypatch.setattr(auth, "_is_admin", lambda u: False)
    monkeypatch.setattr(files, "_matches", lambda u, lst: u in lst)
    cr = tmp_path / "ComfyUI"
    monkeypatch.setattr(photofun, "comfy_root", lambda: str(cr))
    monkeypatch.setattr(photofun, "_start_worker", lambda: None)            # (the jobs wait: nothing runs them)
    monkeypatch.setattr(photofun, "_jobs", {})
    monkeypatch.setattr(photofun, "_order", [])
    monkeypatch.setattr(photofun, "_dl", {})
    app = FastAPI()
    app.include_router(photofun.router)
    app.dependency_overrides[photofun.FILES_USER] = lambda: USER
    return TestClient(app), cr


def test_the_api(api):
    c, cr = api
    d = c.get("/api/photofun").json()
    assert d["installed"] and not d["models"]["klein"]["have"] and d["suggested"] == "" and d["ideas"]
    r = c.post("/api/photofun", json={"path": "/photos/Family/Dad.jpg", "prompt": "make it snow"})
    assert r.status_code == 409 and "isn't on the NAS" in r.json()["detail"]
    assert c.post("/api/photofun/models/klein").status_code in (401, 403)         # only an administrator fetches models
    for sub, name, _u in photofun.MODELS["klein"]["files"]:
        os.makedirs(cr / "models" / sub, exist_ok=True)
        (cr / "models" / sub / name).write_bytes(b"")
    assert c.get("/api/photofun").json()["suggested"] == "klein"

    assert c.post("/api/photofun", json={"path": "/photos/Family/notes.txt", "prompt": "make it snow"}).status_code == 415
    assert c.post("/api/photofun", json={"path": "/theirs/Them.jpg", "prompt": "make it snow"}).status_code == 403    # can't write there
    assert c.post("/api/photofun", json={"path": "/photos/Family/Dad.jpg", "prompt": "x"}).status_code == 422
    assert c.post("/api/photofun", json={"path": "/photos/Family/Dad.jpg", "prompt": "make it snow", "model": "qwen"}).status_code == 409
    j = c.post("/api/photofun", json={"path": "/photos/Family/Dad.jpg", "prompt": "put the hat from this one on",
                                      "path2": "/theirs/Them.jpg"}).json()                # (reading the second one is enough)
    assert j["state"] == "waiting" and j["model"] == "klein" and j["source_name"] == "Dad.jpg" and "root" not in j and "user" not in j
    assert len(photofun._jobs[j["id"]]["sources"]) == 2
    j2 = c.post("/api/photofun/make", json={"folder": "/photos/Family", "prompt": "a lighthouse", "shape": "square"}).json()
    assert j2["ahead"] == 1 and photofun._jobs[j2["id"]]["size"] == (1024, 1024)
    assert c.post("/api/photofun/make", json={"folder": "/theirs", "prompt": "a lighthouse"}).status_code == 403
    c.post("/api/photofun", json={"path": "/photos/Family/Dad.jpg", "prompt": "make it snow"})
    assert c.post("/api/photofun", json={"path": "/photos/Family/Dad.jpg", "prompt": "make it rain"}).status_code == 429
    assert [x["id"] for x in c.get("/api/photofun").json()["jobs"]][:2] == [j["id"], j2["id"]]

    assert c.delete(f"/api/photofun/jobs/{j['id']}").json()["ok"]
    assert c.get(f"/api/photofun/jobs/{j['id']}").json()["state"] == "cancelled" and "sources" not in photofun._jobs[j["id"]]
    assert c.get(f"/api/photofun/jobs/{j2['id']}").json()["ahead"] == 0
    photofun._jobs[j2["id"]]["owner"] = "bob"                                     # someone else's: not seen, not stopped
    assert c.get(f"/api/photofun/jobs/{j2['id']}").status_code == 404
    assert c.delete(f"/api/photofun/jobs/{j2['id']}").status_code == 404


def test_not_installed(api, monkeypatch):
    c, _cr = api
    monkeypatch.setattr(photofun, "comfy_root", lambda: "")
    d = c.get("/api/photofun").json()
    assert not d["installed"] and not d["running"]
    assert c.post("/api/photofun", json={"path": "/photos/Family/Dad.jpg", "prompt": "make it snow"}).status_code == 409


# ---------- many at once ----------

def test_frames_and_names():
    assert photofun.frame_count(10.0, 8) == 80 and photofun.frame_count(10.0, 8, start=9.5) == 4
    assert photofun.frame_count(10.0, 12, start=2, length=3) == 36 and photofun.frame_count(10.0, 8, start=11) == 0
    assert photofun.frame_name(0) == "frame_00001.png"
    assert photofun.out_name("Make it look like a watercolour painting.") == "Make it look like a watercolour painting (AI)"
    a = photofun.assemble_args("/f", 8, "/v.mp4", 2, 3, True, "/o.mp4")
    assert a[a.index("-framerate") + 1] == "8" and "/f/frame_%05d.png" in a and a[a.index("-ss") + 1] == "2" and a[a.index("-t") + 1] == "3"
    assert "1:a:0" in a and a[-1] == "/o.mp4"
    assert "-map" not in photofun.assemble_args("/f", 12.5, "/v.mp4", 0, 0, False, "/o.mp4")
    assert "deflicker" not in " ".join(a) and "minterpolate" not in " ".join(a) and a[a.index("-r") + 1] == "8"


def test_smoothing_and_deflicker_when_putting_it_back():
    a = photofun.assemble_args("/f", 8, "/v.mp4", 0, 0, True, "/o.mp4", deflicker=True, smooth_to=29.97)
    vf = a[a.index("-vf") + 1]
    assert vf.index("deflicker") < vf.index("atadenoise") < vf.index("minterpolate=fps=29.97") < vf.index("format=yuv420p")
    assert a[a.index("-r") + 1] == "29.97" and a[a.index("-framerate") + 1] == "8"
    a = photofun.assemble_args("/f", 30, "/v.mp4", 0, 0, False, "/o.mp4", smooth_to=29.97)     # (already as smooth: nothing made up)
    assert "minterpolate" not in a[a.index("-vf") + 1] and a[a.index("-r") + 1] == "30"
    assert photofun.rate_of("30000/1001") == 29.97 and photofun.rate_of("25/1") == 25 and photofun.rate_of("0/0") == 0
    assert photofun.rate_of("") == 0 and photofun.rate_of("90000/1") == 0


def test_a_batch_into_a_new_folder_and_carrying_on(tmp_path, comfy):
    fake = comfy()
    j = _job(tmp_path, prompt="make it snow")
    folder = tmp_path / "photos" / "Family"
    for n in ("Mum.png", "Kids.jpg"):
        (folder / n).write_bytes(b"\xff\xd8 " + n.encode())
    out = folder / "make it snow (AI)"
    out.mkdir()
    (out / "Kids.png").write_bytes(b"made before it stopped")
    j.update(kind="batch", out_name="make it snow (AI)", out="/photos/Family/make it snow (AI)",
             sources=[(str(tmp_path / "photos"), str(folder / n)) for n in ("Dad.jpg", "Kids.jpg", "Mum.png")])
    photofun.run_job(j)
    assert j["state"] == "done", j["error"]
    assert sorted(os.listdir(out)) == ["Dad.png", "Kids.png", "Mum.png"] and (out / "Kids.png").read_bytes() == b"made before it stopped"
    assert (j["done"], j["total"], j["skipped"], j["failed_n"]) == (3, 3, 1, 0) and j["result"] == "/photos/Family/make it snow (AI)"
    seeds = {p["prompt"]["noise"]["inputs"]["noise_seed"] for p in fake.prompts}
    assert len(fake.prompts) == 2 and len(seeds) == 1                    # (the same way for all of them)
    assert (folder / "Dad.jpg").read_bytes() == b"\xff\xd8 the original"


def test_a_batch_stops_when_it_keeps_failing(tmp_path, comfy):
    comfy(fail=True)
    j = _job(tmp_path, prompt="make it snow")
    folder = tmp_path / "photos" / "Family"
    names = [f"p{i}.jpg" for i in range(5)]
    for n in names:
        (folder / n).write_bytes(b"\xff\xd8")
    j.update(kind="batch", out_name="snow (AI)", out="/photos/Family/snow (AI)", sources=[(str(tmp_path / "photos"), str(folder / n)) for n in names])
    photofun.run_job(j)
    assert j["state"] == "failed" and "3 failures in a row" in j["error"] and "out of memory" in j["error"] and j["failed_n"] == 3


@pytest.mark.skipif(not __import__("shutil").which("ffmpeg"), reason="ffmpeg not installed")
def test_a_video_frame_by_frame(tmp_path, monkeypatch):
    import subprocess
    monkeypatch.setattr(photofun, "DEV", False)
    folder = tmp_path / "videos" / "Trip"
    folder.mkdir(parents=True)
    src = folder / "Beach.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=320x240:r=30:d=3", "-f", "lavfi", "-i",
                    "sine=f=440:r=48000:d=3", "-c:v", "libx264", "-c:a", "aac", "-shortest", str(src)], check=True)
    edits = []

    def fake_edit(j, sources, seed):                       # (the frame as it was: enough to put a video back together)
        edits.append(seed)
        return sources[0][0]
    monkeypatch.setattr(photofun, "_edit", fake_edit)

    def job():
        return {"id": "v1", "owner": "alice", "user": {"user": "alice"}, "state": "starting", "prompt": "make it a cartoon", "model": "klein",
                "error": "", "result": "", "added": time.time(), "root": str(tmp_path / "videos"), "folder": str(folder),
                "folder_path": "/videos/Trip", "stem": "Beach", "kind": "video", "fps": 4.0, "start": 0.0, "length": 0.0,
                "out_name": "Beach - make it a cartoon (frames)", "sources": [(str(tmp_path / "videos"), str(src))]}
    j = job()
    photofun.run_job(j)
    assert j["state"] == "done", j["error"]
    frames = folder / "Beach - make it a cartoon (frames)"
    assert sorted(os.listdir(frames)) == [photofun.frame_name(i) for i in range(12)] and len(set(edits)) == 1
    assert j["result"] == "/videos/Trip/Beach - make it a cartoon.mp4"
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration:stream=codec_type,r_frame_rate", "-of", "json",
                        str(folder / "Beach - make it a cartoon.mp4")], capture_output=True, text=True)
    info = json.loads(r.stdout)
    assert abs(float(info["format"]["duration"]) - 3.0) < 0.3
    assert {s["codec_type"] for s in info["streams"]} == {"video", "audio"} and "4/1" in [s.get("r_frame_rate") for s in info["streams"]]
    # stopped halfway and asked again: only the missing frames are made
    (frames / photofun.frame_name(5)).unlink()
    edits.clear()
    j = job()
    photofun.run_job(j)
    assert j["state"] == "done" and len(edits) == 1 and j["skipped"] == 11
    assert j["result"] == "/videos/Trip/Beach - make it a cartoon (2).mp4"                # (never over the first one)
    assert not [n for n in os.listdir(folder) if n.startswith(".")]


@pytest.mark.skipif(not __import__("shutil").which("ffmpeg"), reason="ffmpeg not installed")
def test_a_steady_smooth_video(tmp_path, monkeypatch):
    import subprocess
    monkeypatch.setattr(photofun, "DEV", False)
    folder = tmp_path / "videos"
    folder.mkdir()
    src = folder / "Tape.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=320x240:r=30000/1001:d=2", "-c:v", "libx264", str(src)], check=True)
    seen = []

    def fake_edit(j, sources, seed):
        seen.append(len(sources))
        return sources[0][0]
    monkeypatch.setattr(photofun, "_edit", fake_edit)
    j = {"id": "v2", "owner": "alice", "user": {"user": "alice"}, "state": "starting", "prompt": "cartoon", "model": "klein",
         "error": "", "result": "", "added": time.time(), "root": str(folder), "folder": str(folder), "folder_path": "/videos",
         "stem": "Tape", "kind": "video", "fps": 5.0, "start": 0.0, "length": 0.0, "out_name": "Tape - cartoon [faster] (frames, 5 fps)",
         "sources": [(str(folder), str(src))], "speed": "faster", "steady": True, "deflicker": True, "smooth": True}
    photofun.run_job(j)
    assert j["state"] == "done", j["error"]
    assert seen == [1] + [2] * 9                          # (each after the first also sees the one before it)
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=r_frame_rate", "-of", "csv=p=0",
                        str(folder / "Tape - cartoon.mp4")], capture_output=True, text=True)
    assert r.stdout.strip() == "2997/100"                 # (back to the tape's own rate)


def test_the_api_for_many(api):
    c, cr = api
    for sub, name, _u in photofun.MODELS["klein"]["files"]:
        os.makedirs(cr / "models" / sub, exist_ok=True)
        (cr / "models" / sub / name).write_bytes(b"")
    root = cr.parent / "photos"
    (root / "Family" / "Mum.png").write_bytes(b"\x89PNG")
    (root / "Family" / "clip.mp4").write_bytes(b"\x00")
    j = c.post("/api/photofun/many", json={"folder": "/photos/Family", "prompt": "make it snow"}).json()
    assert j["kind"] == "batch" and j["total"] == 2 and j["out"] == "/photos/Family/make it snow (AI)"
    assert [os.path.basename(f) for _r, f in photofun._jobs[j["id"]]["sources"]] == ["Dad.jpg", "Mum.png"]
    j2 = c.post("/api/photofun/many", json={"paths": ["/photos/Family/Mum.png"], "prompt": "make it rain"}).json()
    assert j2["total"] == 1
    photofun._jobs[j["id"]]["state"] = photofun._jobs[j2["id"]]["state"] = "done"
    assert c.post("/api/photofun/many", json={"paths": ["/photos/Family/notes.txt"], "prompt": "make it snow"}).status_code == 415
    assert c.post("/api/photofun/many", json={"paths": ["/photos/Family/Dad.jpg", "/theirs/Them.jpg"], "prompt": "make it snow"}).status_code == 400
    assert c.post("/api/photofun/many", json={"folder": "/theirs", "prompt": "make it snow"}).status_code == 403
    assert c.post("/api/photofun/many", json={"prompt": "make it snow"}).status_code == 400
    v = c.post("/api/photofun/video", json={"path": "/photos/Family/clip.mp4", "prompt": "make it a cartoon", "fps": 12, "start": 10, "length": 5}).json()
    assert v["kind"] == "video" and v["total"] == 60 and v["fps"] == 12 and v["out"] == "/photos/Family/clip - make it a cartoon (frames, 12 fps)"
    photofun._jobs[v["id"]]["state"] = "done"
    f = c.post("/api/photofun/video", json={"path": "/photos/Family/clip.mp4", "prompt": "make it a cartoon", "fps": 8, "speed": "finest",
                                             "smooth": True}).json()        # (only klein here: Finest is a Qwen thing)
    assert f["speed"] == "standard" and f["out"] == "/photos/Family/clip - make it a cartoon (frames, 8 fps)"
    photofun._jobs[f["id"]]["state"] = "done"
    f = c.post("/api/photofun/video", json={"path": "/photos/Family/clip.mp4", "prompt": "make it a cartoon", "fps": 8, "speed": "faster"}).json()
    assert f["out"] == "/photos/Family/clip - make it a cartoon [faster] (frames, 8 fps)" and f["estimate"] < v["estimate"]
    photofun._jobs[f["id"]]["state"] = "done"
    assert c.post("/api/photofun/video", json={"path": "/photos/Family/clip.mp4", "prompt": "make it", "speed": "turbo"}).status_code == 422
    assert c.post("/api/photofun/video", json={"path": "/photos/Family/Dad.jpg", "prompt": "make it a cartoon"}).status_code == 415
    assert c.post("/api/photofun/video", json={"path": "/photos/Family/clip.mp4", "prompt": "make it a cartoon", "fps": 0}).status_code == 422
    assert c.post("/api/photofun/video", json={"path": "/photos/Family/clip.mp4", "prompt": "make it a cartoon", "fps": 60, "length": 0}).status_code == 200
    r = c.post("/api/photofun/video", json={"path": "/photos/Family/clip.mp4", "prompt": "a", "fps": 8})
    assert r.status_code == 422


def test_film_sizes_and_clips():
    assert photofun.film_size(4 / 3) == (736, 544) and photofun.film_size(16 / 9) == (848, 480)
    assert all(v % 16 == 0 for v in photofun.film_size(0.56))
    c = photofun.film_clips(81)
    assert c == [(0, 81, 0, 81)]
    c = photofun.film_clips(200)
    assert c[0] == (0, 81, 0, 81) and c[1] == (73, 81, 8, 73)
    first, frames, lead, new = c[-1]
    assert lead == 8 and first + lead + new == 200 and (frames - 1) % 4 == 0 and frames >= lead + new
    assert sum(x[3] for x in c) == 200
    assert photofun.film_clips(3) == [(0, 5, 0, 3)]


def test_film_graph():
    g = photofun.graph_vace("make it a cartoon", "cyn-film-a.mp4", "cyn-fun/s.png", [], 5, 720, 544, 81)
    _links_ok(g)
    v = g["vace"]["inputs"]
    assert v["control_video"] == ["edges", 0] and v["reference_image"] == ["style", 0] and "control_masks" not in v
    assert v["length"] == 81 and v["width"] == 720 and g["sample"]["inputs"]["steps"] == 4 and g["save"]["class_type"] == "SaveImage"
    g = photofun.graph_vace("make it a cartoon", "cyn-film-a.mp4", "", [f"cyn-fun/{i}.png" for i in range(8)], 5, 720, 544, 81)
    _links_ok(g)
    v = g["vace"]["inputs"]
    assert "reference_image" not in v and v["control_video"] == ["control", 0] and v["control_masks"] == ["mask", 0]
    assert g["control"]["inputs"]["image1"] == ["bb7", 0] and g["bb1"]["inputs"]["image1"] == ["b0", 0]
    assert g["rest"]["inputs"]["batch_index"] == 8 and g["rest"]["inputs"]["length"] == 73
    assert g["r0"]["inputs"]["amount"] == 8 and g["r1"]["inputs"]["amount"] == 73


@pytest.mark.skipif(not __import__("shutil").which("ffmpeg"), reason="ffmpeg not installed")
def test_a_film_carries_on_clip_to_clip(tmp_path, monkeypatch):
    import subprocess
    monkeypatch.setattr(photofun, "DEV", False)
    folder = tmp_path / "videos"
    folder.mkdir()
    src = folder / "Tape.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=320x240:r=30000/1001:d=7", "-f", "lavfi", "-i",
                    "sine=f=440:r=48000:d=7", "-c:v", "libx264", "-c:a", "aac", "-shortest", str(src)], check=True)
    png = subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=c=blue:s=736x544", "-frames:v", "1", "-f", "image2pipe",
                          "-vcodec", "png", "-"], capture_output=True, check=True).stdout
    uploads, graphs = [], []
    monkeypatch.setattr(photofun, "_upload", lambda data, name, sub="cyn-fun": uploads.append((name, sub, data[:8])) or (f"{sub}/{name}" if sub else name))
    monkeypatch.setattr(photofun, "_edit", lambda j, sources, seed: png)

    def fake_graph(j, g, uploaded):
        graphs.append(g)
        return [png] * g["vace"]["inputs"]["length"]
    monkeypatch.setattr(photofun, "_run_graph", fake_graph)
    j = {"id": "f1", "owner": "alice", "user": {"user": "alice"}, "state": "starting", "prompt": "cartoon", "model": "vace",
         "photo_model": "klein", "error": "", "result": "", "added": time.time(), "root": str(folder), "folder": str(folder),
         "folder_path": "/videos", "stem": "Tape", "kind": "video", "fps": 16.0, "start": 0.0, "length": 0.0,
         "out_name": "Tape - cartoon [film] (frames, 16 fps)", "sources": [(str(folder), str(src))], "speed": "film", "smooth": True}
    again = dict(j)
    photofun.run_job(j)
    assert j["state"] == "done", j["error"]
    frames = folder / "Tape - cartoon [film] (frames, 16 fps)"
    n = photofun.frame_count(7.0, 16)
    assert sorted(x for x in os.listdir(frames) if x.startswith("frame_")) == [photofun.frame_name(i) for i in range(n)]
    assert (frames / "style.png").exists() and len(graphs) == 2
    assert "control_masks" not in graphs[0]["vace"]["inputs"] and graphs[1]["vace"]["inputs"]["control_masks"] == ["mask", 0]
    assert graphs[0]["vace"]["inputs"]["width"] == 736 and graphs[1]["style"]["inputs"]["image"].startswith("cyn-fun/")
    assert uploads[0][0].startswith("cyn-film-") and uploads[0][1] == "" and uploads[0][2][4:8] == b"ftyp"   # (an mp4, at the top)
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,r_frame_rate", "-of", "csv=p=0",
                        str(folder / "Tape - cartoon.mp4")], capture_output=True, text=True)
    assert "video,2997/100" in r.stdout and "audio" in r.stdout
    # again: nothing to make, it just puts the video back together
    graphs.clear()
    j = again
    photofun.run_job(j)
    assert j["state"] == "done" and not graphs and j["skipped"] == n, j["error"]


def test_the_api_for_film(api):
    c, cr = api
    root = cr.parent / "photos"
    (root / "Family" / "clip.mp4").write_bytes(b"\x00")
    r = c.post("/api/photofun/video", json={"path": "/photos/Family/clip.mp4", "prompt": "make it a cartoon", "speed": "film"})
    assert r.status_code == 409 and "VACE" in r.json()["detail"]
    for key in ("vace", "klein"):
        for sub, name, _u in photofun._all_models()[key]["files"]:
            os.makedirs(cr / "models" / sub, exist_ok=True)
            (cr / "models" / sub / name).write_bytes(b"")
    assert c.get("/api/photofun").json()["video_models"]["vace"]["have"] is True
    v = c.post("/api/photofun/video", json={"path": "/photos/Family/clip.mp4", "prompt": "make it a cartoon", "speed": "film", "fps": 8}).json()
    assert v["model"] == "vace" and v["fps"] == 16 and v["total"] == 960 and v["out"] == "/photos/Family/clip - make it a cartoon [film] (frames, 16 fps)"
    assert photofun._jobs[v["id"]]["photo_model"] == "klein"
    photofun._jobs[v["id"]]["state"] = "done"


def test_staying_close_to_the_original():
    g = photofun.graph_qwen("make it a painting", ["cyn-fun/a.jpg"], 3, change=0.7)
    assert g["sample"]["inputs"]["denoise"] == 0.7 and g["sample"]["inputs"]["latent_image"] == ["latent", 0]
    g = photofun.graph_klein("make it a painting", ["cyn-fun/a.jpg"], 3, change=0.7)
    _links_ok(g)
    assert g["split"]["inputs"]["denoise"] == 0.7
    assert g["sample"]["inputs"]["sigmas"] == ["split", 1] and g["sample"]["inputs"]["latent_image"] == ["lat0", 0]
    g = photofun.graph_klein("make it a painting", ["cyn-fun/a.jpg"], 3)
    assert "split" not in g and g["sample"]["inputs"]["latent_image"] == ["empty", 0]
    g = photofun.graph_klein("a lighthouse", [], 3, change=0.5)               # (nothing to stay close to)
    assert "split" not in g
    near = photofun.graph_vace("p", "c.mp4", "", [], 1, 736, 544, 81, change=0.5)["edges"]["inputs"]
    full = photofun.graph_vace("p", "c.mp4", "", [], 1, 736, 544, 81)["edges"]["inputs"]
    assert near["low_threshold"] < full["low_threshold"] and near["high_threshold"] < full["high_threshold"]


def test_a_test_frame_then_the_same_seed(api, monkeypatch):
    """Test one frame: nothing is written next to the video, the pictures come back from memory, and Start can reuse the seed."""
    c, cr = api
    for sub, name, _u in photofun.MODELS["klein"]["files"]:
        os.makedirs(cr / "models" / sub, exist_ok=True)
        (cr / "models" / sub / name).write_bytes(b"")
    root = cr.parent / "photos"
    (root / "Family" / "clip.mp4").write_bytes(b"\x00")
    before = sorted(os.listdir(root / "Family"))
    t = c.post("/api/photofun/video", json={"path": "/photos/Family/clip.mp4", "prompt": "make it a cartoon", "test_at": 12.5, "change": 0.7}).json()
    assert t["kind"] == "test" and t["total"] == 1 and t["seed"] > 0
    j = photofun._jobs[t["id"]]
    assert j["at"] == 12.5 and j["change"] == 0.7
    assert t["id"] not in [x["id"] for x in c.get("/api/photofun").json()["jobs"]]       # (not in the list of jobs)
    monkeypatch.setattr(photofun, "DEV", False)
    monkeypatch.setattr(photofun, "_frame_at", lambda fd, at: (b"FRAME", ".png"))
    monkeypatch.setattr(photofun, "_edit", lambda j, srcs, seed: b"CHANGED" + str(seed).encode())
    photofun.run_job(j)
    assert j["state"] == "done", j.get("error")
    assert c.get(f"/api/photofun/jobs/{t['id']}/picture?which=before").content == b"FRAME"
    assert c.get(f"/api/photofun/jobs/{t['id']}/picture").content == b"CHANGED" + str(t["seed"]).encode()
    assert sorted(os.listdir(root / "Family")) == before
    # the whole video with the test's seed
    monkeypatch.setattr(photofun, "DEV", True)
    v = c.post("/api/photofun/video", json={"path": "/photos/Family/clip.mp4", "prompt": "make it a cartoon", "fps": 8, "seed": t["seed"]}).json()
    assert photofun._jobs[v["id"]]["seed"] == t["seed"]
    photofun._jobs[v["id"]]["state"] = "done"
    # a newer test: the older one's pictures are let go
    t2 = c.post("/api/photofun/video", json={"path": "/photos/Family/clip.mp4", "prompt": "make it snow", "test_at": 0}).json()
    assert c.get(f"/api/photofun/jobs/{t['id']}/picture").status_code == 404
    photofun._jobs[t2["id"]]["state"] = "done"


def test_film_below_100_starts_from_the_real_video():
    g = photofun.graph_vace("cleaner, modern camera", "c.mp4", "cyn-fun/s.png", [], 1, 736, 544, 81, change=0.6)
    assert g["start"]["inputs"]["pixels"] == ["fit", 0] and g["sample"]["inputs"]["latent_image"] == ["start", 0]
    assert g["sample"]["inputs"]["denoise"] == 0.6 and "reference_image" not in g["vace"]["inputs"]
    # carrying on from frames already made: those first, then the real frames of the rest
    g = photofun.graph_vace("p", "c.mp4", "", [f"cyn-fun/{i}.png" for i in range(8)], 1, 736, 544, 81, change=0.6)
    assert g["real"]["inputs"]["image1"] == ["bb7", 0] and g["realrest"]["inputs"]["batch_index"] == 8
    assert g["realrest"]["inputs"]["length"] == 73 and g["start"]["inputs"]["pixels"] == ["real", 0]
    full = photofun.graph_vace("p", "c.mp4", "cyn-fun/s.png", [], 1, 736, 544, 81)
    assert "start" not in full and full["sample"]["inputs"]["latent_image"] == ["vace", 2] and "reference_image" in full["vace"]["inputs"]
