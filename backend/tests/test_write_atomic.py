"""Settings files are replaced all at once: never empty or half-written for a reader (or after a power cut)."""
import json
import os
import threading

from cynthology.util import write_atomic, write_json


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
