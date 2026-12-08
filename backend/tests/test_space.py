import os
import time

import pytest
from fastapi import HTTPException

os.environ["CYN_DEV"] = "1"

from cairnstone import space  # noqa: E402

MB = 1 << 20


def put(root, rel, data, mtime=None):
    p = os.path.join(root, rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "wb") as f:
        f.write(data)
    if mtime:
        os.utime(p, (mtime, mtime))
    return p


def make_tree(root):
    a = os.urandom(2 * MB)
    put(root, "Photos/2019/a.jpg", a)
    put(root, "Backup/old/a copy.jpg", a)                  # a duplicate
    put(root, "Backup/old/a again.jpg", a)                 # and another
    b = os.urandom(3 * MB)
    put(root, "Video/b.mkv", b)
    put(root, "Video/b-same-size.mkv", b[:-1] + bytes([b[-1] ^ 1]))   # same size, last byte differs
    put(root, "Docs/small.txt", b"x" * 5000)
    put(root, "Docs/small2.txt", b"x" * 5000)              # identical but under 1 MiB: ignored
    os.link(os.path.join(root, "Video/b.mkv"), os.path.join(root, "Video/hardlink.mkv"))
    put(root, "Docs/ancient.pdf", os.urandom(MB), mtime=time.time() - 6 * 365 * 86400)
    os.makedirs(os.path.join(root, ".snapshots/x"))
    put(root, ".snapshots/x/a.jpg", a)                      # snapshots aren't scanned
    os.symlink("/etc", os.path.join(root, "link"))


def test_scan_sizes_kinds_old_and_duplicates(tmp_path):
    root = str(tmp_path)
    make_tree(root)
    r = space.scan_folder(root)
    assert r["files"] == 8                                  # (the hard link counted once, .snapshots skipped)
    names = {c["n"] for c in r["tree"]["c"]}
    assert {"Photos", "Backup", "Video", "Docs"} <= names and ".snapshots" not in names
    kinds = {k["kind"]: k for k in r["kinds"]}
    assert kinds["Photos"]["files"] == 3 and kinds["Video"]["files"] == 2
    assert r["largest"][0]["size"] >= 3 * MB
    assert [o["path"] for o in r["old"]["largest"]] == ["Docs/ancient.pdf"]
    d = r["duplicates"]
    assert d["count"] == 1
    g = d["groups"][0]
    assert g["files"][0] == "Photos/2019/a.jpg" and g["copies"] == 3 and g["reclaim"] == 2 * 2 * MB


def test_delete_keeps_one_copy(tmp_path, monkeypatch):
    root = str(tmp_path / "share")
    os.makedirs(root)
    make_tree(root)
    monkeypatch.setattr(space, "DIR", str(tmp_path / "state"))
    share = {"name": "data", "path": root, "recycle_bin": True}
    monkeypatch.setattr(space.shares_mod, "load", lambda: [share])
    from cairnstone import files
    monkeypatch.setattr(files.shares_mod, "load", lambda: [share])
    res = space.scan_folder(root)
    space._write(space.result_path("data"), res)
    g = res["duplicates"]["groups"][0]
    admin = {"user": "admin", "admin": True}
    with pytest.raises(Exception):
        space.delete_copies("data", space.DeleteReq(paths=g["files"]), user=admin)
    with pytest.raises(Exception):
        space.delete_copies("data", space.DeleteReq(paths=["Docs/small.txt"]), user=admin)
    # edited since the scan (same size, different bytes): not a copy any more - refused
    target = os.path.join(root, g["files"][1])
    orig = open(target, "rb").read()
    open(target, "wb").write(bytes([orig[0] ^ 1]) + orig[1:])
    with pytest.raises(HTTPException) as e:
        space.delete_copies("data", space.DeleteReq(paths=g["files"][1:]), user=admin)
    assert e.value.status_code == 409 and os.path.exists(target)
    open(target, "wb").write(orig)
    # the copy to keep was removed by hand since: refused too
    kept = os.path.join(root, g["files"][0])
    os.rename(kept, kept + ".moved")
    with pytest.raises(HTTPException):
        space.delete_copies("data", space.DeleteReq(paths=g["files"][1:]), user=admin)
    os.rename(kept + ".moved", kept)
    space.delete_copies("data", space.DeleteReq(paths=g["files"][1:]), user=admin)
    assert os.path.exists(os.path.join(root, "#recycle/Backup/old/a copy.jpg"))
    assert space.get_result("data")["duplicates"]["count"] == 0


BTRFS = os.environ.get("CYN_BTRFS_TEST")


@pytest.mark.skipif(not BTRFS, reason="needs a Btrfs folder (CYN_BTRFS_TEST)")
def test_dedupe_on_btrfs():
    import shutil
    import subprocess
    root = os.path.join(BTRFS, "dedupe-test")
    shutil.rmtree(root, ignore_errors=True)
    os.makedirs(root)
    data = os.urandom(40 * MB)                               # (more than one 16 MiB call)
    for n in ("one.bin", "two.bin", "three.bin"):
        put(root, n, data)
    subprocess.run(["sync"])
    r = space.scan_folder(root)
    g = r["duplicates"]["groups"][0]
    assert g["copies"] == 3 and g["already_shared"] == 0 and g["reclaim"] == 80 * MB
    out = space.dedupe_group(root, g["files"])
    assert out["problems"] == [] and out["files"] == 2 and out["freed"] == 80 * MB
    subprocess.run(["sync"])
    r = space.scan_folder(root)
    g = r["duplicates"]["groups"][0]
    assert g["already_shared"] == 2 and g["reclaim"] == 0
    # files stay independent: changing one leaves the others alone
    with open(os.path.join(root, "two.bin"), "r+b") as f:
        f.write(b"changed")
    assert open(os.path.join(root, "one.bin"), "rb").read(7) == data[:7]
    # a copy that differs is refused by the kernel, nothing changes
    put(root, "four.bin", data[:-1] + b"\0")
    out = space.dedupe_group(root, ["one.bin", "four.bin"])
    # (the identical first 32 MiB may be shared; the differing last part is refused, contents untouched)
    assert out["problems"][0]["problem"] == "the files are no longer identical" and out["freed"] < 40 * MB
    assert open(os.path.join(root, "four.bin"), "rb").read() == data[:-1] + b"\0"
    assert open(os.path.join(root, "one.bin"), "rb").read()[7:] == data[7:]
    shutil.rmtree(root)


def test_big_share_keeps_result_small(tmp_path, monkeypatch):
    monkeypatch.setattr(space, "DIR", str(tmp_path / "state"))
    monkeypatch.setattr(space, "TREE_KIDS", 3)
    monkeypatch.setattr(space, "TREE_NODES", 12)
    monkeypatch.setattr(space, "DUP_GROUPS", 2)
    monkeypatch.setattr(space, "MIN_DUP", 1)
    root = tmp_path / "share"
    for d in range(6):
        for f in range(5):
            p = root / f"d{d}" / f"sub{f}"
            p.mkdir(parents=True)
            (p / "x.bin").write_bytes(bytes([d]) * (100 + f) * 4096)       # (same size and bytes across sub{f}: no)
    for g in range(4):                                                       # 4 duplicate groups of 2
        for c in range(2):
            (root / f"d{g}" / f"dup{c}.bin").write_bytes(bytes([g + 50]) * (8192 + g))
    r = space.scan_folder(str(root))
    t = r["tree"]

    def nodes(n):
        return 1 + sum(nodes(k) for k in n.get("c", ()))

    def check(n):
        if "c" in n:
            assert sum(k["s"] for k in n["c"]) == n["s"]                     # (dropped entries summed up, never lost)
            for k in n["c"]:
                check(k)
    assert r["files"] == 38 and nodes(t) <= 12 + 6 and "_t" not in t
    check(t)
    d = r["duplicates"]
    assert d["count"] >= 4 and len(d["groups"]) == 2
    assert d["groups"][0]["reclaim"] >= d["groups"][1]["reclaim"]
    assert not [n for n in os.listdir(tmp_path / "state") if n.startswith(".candidates")]
