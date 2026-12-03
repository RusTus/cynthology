import os
import shutil
import subprocess

os.environ["CYN_DEV"] = "1"

import pytest  # noqa: E402

from cynthology import clonezilla as cz  # noqa: E402

SF_MBR = """label: dos
label-id: 0x711d3555
device: /dev/sda
unit: sectors
sector-size: 512

/dev/sda1 : start=        2048, size=       81920, type=83
/dev/sda2 : start=       83968, size=      112640, type=83
"""
SF_GPT = """label: gpt
device: /dev/nvme0n1
unit: sectors
first-lba: 34
last-lba: 1000215182
sector-size: 512

/dev/nvme0n1p1 : start=        2048, size=     1048576, type=C12A7328-F81F-11D2-BA4B-00A0C93EC93B
/dev/nvme0n1p3 : start=     1050624, size=   999164559, type=EBD0A0A2-B9E5-4433-87C0-68B6B72699C7
"""


def test_parse_image():
    files = ["clonezilla-img", "disk", "parts", "sda-pt.sf", "sda-mbr", "sda1.ntfs-ptcl-img.zst.aa", "sda1.ntfs-ptcl-img.zst.ab",
             "sda2.ntfs-ptcl-img.zst.aa", "nvme0n1p1.vfat-ptcl-img.gz.aa", "nvme0n1p3.ntfs-ptcl-img.zst.aa", "swappt-sda5.info",
             "sda3.dd-ptcl-img.gz.aa"]
    info = cz.parse_image(files, "sda nvme0n1", "sda1 sda2 sda5 nvme0n1p1 nvme0n1p3")
    sda = info["disks"]["sda"]["parts"]
    assert [(p["name"], p["num"], p["fs"], p["comp"], len(p["chunks"])) for p in sda] == [("sda1", 1, "ntfs", "zst", 2), ("sda2", 2, "ntfs", "zst", 1)]
    assert [p["num"] for p in info["disks"]["nvme0n1"]["parts"]] == [1, 3]
    assert not info["encrypted"] and not info["problem"]                      # (sda5 is swap: no image expected)
    assert cz.parse_image(files + ["ecryptfs.info"], "sda", "sda1")["encrypted"]
    assert cz.parse_image(files, "", "")["problem"]
    assert "sda4" in cz.parse_image(files, "sda", "sda1 sda4")["problem"]


def test_disk_size_and_table():
    assert cz.disk_size("Disk /dev/sda: 976773168s\nSector size (logical/physical): 512B/4096B\n", "") == 976773168 * 512
    assert cz.disk_size("", SF_GPT) == (1000215182 + 34) * 512
    assert cz.disk_size("", SF_MBR) == (83968 + 112640 + 2048) * 512
    assert cz.sf_partitions(SF_MBR) == {1: (2048 * 512, 81920 * 512), 2: (83968 * 512, 112640 * 512)}
    assert set(cz.sf_partitions(SF_GPT)) == {1, 3}
    assert cz.uefi_disk(SF_GPT) and not cz.uefi_disk(SF_MBR)
    with pytest.raises(ValueError):
        cz.disk_size("", "label: dos\n")


@pytest.mark.skipif(os.geteuid() != 0 or not shutil.which("partclone.ext4") or not shutil.which("zstd") or not shutil.which("sfdisk"),
                    reason="needs root, partclone, zstd and sfdisk")
def test_rebuild_round_trip(tmp_path, monkeypatch):
    """A two-partition disk imaged like Clonezilla does (partclone, zstd split in chunks / gzip) comes back with its
    files, its partition table and its boot code."""
    src, img = tmp_path / "src.img", tmp_path / "img" / "2026-12-01-12-img"
    img.mkdir(parents=True)
    subprocess.run(["truncate", "-s", "96M", src], check=True)
    subprocess.run(["sfdisk", "-q", src], input="label: dos\n,40M,L\n,,L\n", text=True, check=True)
    sf = subprocess.run(["sfdisk", "-d", src], capture_output=True, text=True, check=True).stdout.replace(str(src), "/dev/sda")
    (img / "sda-pt.sf").write_text(sf)
    table = cz.sf_partitions(sf)
    mnt = tmp_path / "m"
    mnt.mkdir()
    for n, comp in ((1, "zst"), (2, "gz")):
        off, ln = table[n]
        lo = subprocess.run(["losetup", "-f", "--show", "-o", str(off), "--sizelimit", str(ln), src], capture_output=True, text=True, check=True).stdout.strip()
        try:
            subprocess.run(["mkfs.ext4", "-q", lo], check=True)
            subprocess.run(["mount", lo, mnt], check=True)
            (mnt / f"file{n}.txt").write_text(f"partition {n}")
            subprocess.run(["umount", mnt], check=True)
            pc = subprocess.run(f"partclone.ext4 -q -c -s {lo} -o - 2>/dev/null | {'zstd -q -c' if comp == 'zst' else 'gzip -c'}",
                                shell=True, capture_output=True, check=True).stdout
        finally:
            subprocess.run(["losetup", "-d", lo])
        if comp == "zst":
            for i, chunk in enumerate(range(0, len(pc), 300_000)):
                (img / f"sda{n}.ext4-ptcl-img.zst.a{chr(97 + i)}").write_bytes(pc[chunk:chunk + 300_000])
        else:
            (img / f"sda{n}.ext4-ptcl-img.gz.aa").write_bytes(pc)
    (img / "sda-mbr").write_bytes(src.read_bytes()[:512])
    (img / "disk").write_text("sda\n")
    (img / "parts").write_text("sda1 sda2\n")
    (img / "clonezilla-img").write_text("")
    monkeypatch.setattr(cz, "_work_dir", lambda p: str(tmp_path))
    import cynthology.vmbrowse as vb
    monkeypatch.setattr(vb, "_udev_rule", lambda: None)
    entry = {"share": "backup", "rel": "img/2026-12-01-12-img", "path": str(img)}
    key = cz._key(entry, "sda")
    cz.JOBS[key] = {"state": "running"}
    out = cz.build(entry, "sda", key)
    assert open(out, "rb").read(446) == (img / "sda-mbr").read_bytes()[:446]
    for n in (1, 2):
        off, ln = table[n]
        lo = subprocess.run(["losetup", "-f", "--show", "-r", "-o", str(off), "--sizelimit", str(ln), out], capture_output=True, text=True, check=True).stdout.strip()
        try:
            subprocess.run(["mount", "-o", "ro", lo, mnt], check=True)
            assert (mnt / f"file{n}.txt").read_text() == f"partition {n}"
        finally:
            subprocess.run(["umount", mnt])
            subprocess.run(["losetup", "-d", lo])


def test_attach_mounts_each_file_system(monkeypatch):
    """_attach on a real NAS (system calls faked): a file system on the image is mounted under MNT/<id>/<n>."""
    import cynthology.vmbrowse as vb
    calls, mounted = [], []
    monkeypatch.setattr(vb, "_host_vgs", lambda: set())
    monkeypatch.setattr(vb, "_udev_rule", lambda: None)
    monkeypatch.setattr(vb, "_save", lambda st: None)
    monkeypatch.setattr(vb, "_sh", lambda cmd, check=True: (calls.append(cmd), "/dev/loop97\n" if cmd[0] == "losetup" else "4096\n")[1])
    monkeypatch.setattr(vb, "_blkid", lambda dev: {"TYPE": "ext4", "LABEL": "root"})
    monkeypatch.setattr(vb, "_mount", lambda dev, fs, where: mounted.append((dev, fs, where)))
    st = {"id": "abc", "image": "/x.img", "vgs": [], "parts": []}
    vb._attach(st)
    assert mounted == [("/dev/loop97", "ext4", f"{vb.MNT}/abc/1")]
    assert st["parts"][0]["mount"] == f"{vb.MNT}/abc/1" and st["parts"][0]["size"] == 4096 and not st["parts"][0]["error"]
