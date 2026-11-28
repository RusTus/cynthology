"""Surveillance on the e2e VM: a simulated camera (ffmpeg's test picture as an H.264 stream on the VM itself),
recorded into the "surveillance" shared folder; live picture; a recording plays (H.264 MP4); retention.
"""
import os
import shlex
import subprocess
import time

import httpx
import pytest

URL = os.environ.get("CYN_E2E_URL", "https://localhost:5101")
SSH = shlex.split(os.environ.get("CYN_E2E_SSH", "ssh -p 2222 nasadmin@localhost"))
USER = os.environ.get("CYN_E2E_USER", "nasadmin")
PASS = os.environ.get("CYN_E2E_PASS", "")
CAM = "http://127.0.0.1:8090/cam.ts"

pytestmark = pytest.mark.skipif(not PASS, reason="needs an e2e VM (CYN_E2E_PASS)")


def ssh(cmd: str, timeout: int = 300) -> str:
    r = subprocess.run(SSH + ["-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null", "-o", "LogLevel=ERROR", cmd],
                       capture_output=True, text=True, timeout=timeout)
    return r.stdout + r.stderr


def wait(cond, timeout=300, step=5, what="condition"):
    end = time.time() + timeout
    while time.time() < end:
        try:
            v = cond()
        except httpx.HTTPError:
            v = None
        if v:
            return v
        time.sleep(step)
    raise AssertionError(f"timed out waiting for {what}")


@pytest.fixture(scope="module")
def api():
    c = httpx.Client(base_url=URL, verify=False, timeout=120)     # (the VM's own self-signed certificate)
    r = c.post("/api/auth/login", json={"username": USER, "password": PASS})
    assert r.status_code == 200, r.text
    c.headers["Authorization"] = "Bearer " + r.json()["token"]
    ssh("(nohup sh -c 'while true; do ffmpeg -loglevel error -re -f lavfi -i testsrc=size=320x240:rate=5 -c:v libx264 -preset ultrafast "
        f"-g 10 -f mpegts -listen 1 {CAM}; done' >/dev/null 2>&1 &)")
    wait(lambda: ":8090 " in ssh("ss -ltn"), timeout=60, step=1, what="the test camera")    # (ffmpeg's start varies)
    return c


def cam(api) -> dict:
    return api.get("/api/surveillance").json()["cameras"][0]


def test_add_camera(api):
    r = api.post("/api/surveillance/test", json={"name": "t", "url": CAM})
    assert r.status_code == 200 and r.json()["codec"] == "h264", r.text
    r = api.post("/api/surveillance/cameras", json={"name": "Garden", "url": CAM, "keep_days": 7, "max_gb": 1})
    assert r.status_code == 200, r.text
    assert api.get("/api/surveillance").json()["share"] == "surveillance"


def test_records_and_live_picture(api):
    c = wait(lambda: (lambda x: x["recording"] and x)(cam(api)), timeout=240, what="recording")
    r = wait(lambda: (lambda x: x.status_code == 200 and x)(api.get(f"/api/surveillance/cameras/{c['id']}/live.jpg")), what="live picture")
    assert r.content[:2] == b"\xff\xd8"                        # (a JPEG)
    assert "cyn-surveillance" in ssh("ps -o user= -C ffmpeg")    # (recorded by its own account)


def test_recording_plays(api):
    c = cam(api)
    day = wait(lambda: api.get(f"/api/surveillance/cameras/{c['id']}/recordings").json(), what="a day")[0]
    rec = wait(lambda: next((r for r in api.get(f"/api/surveillance/cameras/{c['id']}/recordings", params={"day": day}).json()
                             if r["size"] > 20000), None), what="a recording with some video in it")
    s = api.post("/api/preview/stream", json={"path": rec["path"]}).json()
    v = api.get(s["url"])
    assert v.status_code == 200 and v.headers["content-type"] == "video/mp4" and len(v.content) > 1000


def test_password_is_hidden_and_remove(api):
    r = api.post("/api/surveillance/cameras", json={"name": "Door", "url": "rtsp://admin:SeCrEt@192.0.2.9:554/s", "enabled": False})
    assert r.status_code == 200
    assert "SeCrEt" not in api.get("/api/surveillance").text
    for c in api.get("/api/surveillance").json()["cameras"]:
        assert api.delete(f"/api/surveillance/cameras/{c['id']}", params={"delete_recordings": True}).status_code == 200
    assert "inactive" in ssh("systemctl is-active 'cyn-cam@*' || echo inactive")
    ssh("pkill -f 'while true; do ffmpeg'; pkill -f 'lavfi -i testsrc'")
