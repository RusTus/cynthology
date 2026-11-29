"""Leftovers and shutdown order: day-old package staging is cleared; the systemd generator orders the
pool-release unit after every pool in fstab (and each pool after LVM's blk-availability)."""
import os
import subprocess
import time

from cynthology import spk

ROOT = os.path.join(os.path.dirname(__file__), "..", "..")


def test_old_staging_cleared(tmp_path, monkeypatch):
    monkeypatch.setattr(spk, "STAGING", str(tmp_path))
    (tmp_path / "old").mkdir()
    (tmp_path / "old" / "INFO").write_text("x")
    (tmp_path / "new").mkdir()
    (tmp_path / "dl.spk").write_text("downloading")
    past = time.time() - 2 * 86400
    os.utime(tmp_path / "old", (past, past))
    spk._clear_old_staging()
    assert sorted(os.listdir(tmp_path)) == ["dl.spk", "new"]


def test_generator(tmp_path):
    fstab = tmp_path / "fstab"
    fstab.write_text("UUID=1 / ext4 defaults 0 1\nUUID=2 /volume1 btrfs defaults,nofail 0 0\n"
                     "# UUID=3 /volume9 btrfs defaults 0 0\nUUID=4 /volume2 btrfs defaults,nofail 0 0\n/dev/sdz1 /volumeUSB1 vfat defaults 0 0\n")
    script = open(os.path.join(ROOT, "rootfs/etc/systemd/system-generators/cynthology-volumes")).read().replace("/etc/fstab", str(fstab))
    gen = tmp_path / "gen"
    gen.write_text(script)
    out = tmp_path / "out"
    subprocess.run(["sh", str(gen), str(out)], check=True)
    conf = (out / "cynthology-volumes.service.d" / "50-pools.conf").read_text()
    assert conf.splitlines() == ["[Unit]", "After=volume1.mount", "After=volume2.mount"]
    assert "After=blk-availability.service" in (out / "volume1.mount.d" / "50-cynthology.conf").read_text()
    assert not (out / "volume9.mount.d").exists()
