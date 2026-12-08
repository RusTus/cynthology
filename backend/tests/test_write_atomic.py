"""Settings files are replaced all at once: never empty or half-written for a reader (or after a power cut)."""
import json
import os
import threading

from cairnstone.util import write_atomic, write_json


def test_keeps_mode_and_replaces(tmp_path):
    p = tmp_path / "shares.json"
    p.write_text("[]")
    os.chmod(p, 0o600)
    write_json(str(p), [{"name": "photo"}], indent=2)
    assert json.loads(p.read_text()) == [{"name": "photo"}]
    assert oct(os.stat(p).st_mode)[-3:] == "600"
    assert sorted(os.listdir(tmp_path)) == ["shares.json"]          # (no temporary file left)


def test_readers_never_see_a_partial_file(tmp_path):
    p = str(tmp_path / "pools.json")
    big = [{"id": i, "name": "x" * 200} for i in range(2000)]
    write_json(p, big)
    stop, bad = False, []

    def reader():
        while not stop:
            try:
                with open(p) as f:
                    if len(json.load(f)) != 2000:
                        bad.append("short")
            except ValueError:
                bad.append("partial")
    t = threading.Thread(target=reader)
    t.start()
    for _ in range(200):
        write_json(p, big)
    stop = True
    t.join()
    assert not bad


def test_text(tmp_path):
    p = tmp_path / "smb.conf"
    write_atomic(str(p), "[global]\n")
    assert p.read_text() == "[global]\n"


def test_new_top_level_state_is_private(tmp_path, monkeypatch):
    from cairnstone import util

    monkeypatch.setattr(util, "STATE_DIR", str(tmp_path))
    path = tmp_path / "credentials.json"
    write_json(path, {"secret": "example"})
    assert path.stat().st_mode & 0o777 == 0o600


def test_concurrent_writers_publish_complete_documents(tmp_path):
    from concurrent.futures import ThreadPoolExecutor

    path = tmp_path / "config.json"
    configs = [{"data": str(n) * 10000} for n in range(8)]
    with ThreadPoolExecutor(max_workers=len(configs)) as pool:
        list(pool.map(lambda config: write_json(path, config), configs))

    assert json.loads(path.read_text()) in configs
    assert list(tmp_path.iterdir()) == [path]
