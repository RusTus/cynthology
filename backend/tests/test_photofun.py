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

from cynthology import auth, files, photofun, shares  # noqa: E402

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
