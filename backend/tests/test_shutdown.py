"""Leftovers and shutdown order: day-old package staging is cleared; the systemd generator orders the
pool-release unit after every pool in fstab (and each pool after LVM's blk-availability)."""
import os
import subprocess
import time

from cairnstone import spk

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
    script = open(os.path.join(ROOT, "rootfs/etc/systemd/system-generators/cairnstone-volumes")).read().replace("/etc/fstab", str(fstab))
    gen = tmp_path / "gen"
    gen.write_text(script)
    out = tmp_path / "out"
    subprocess.run(["sh", str(gen), str(out)], check=True)
    conf = (out / "cairnstone-volumes.service.d" / "50-pools.conf").read_text()
    assert conf.splitlines() == ["[Unit]", "After=volume1.mount", "After=volume2.mount"]
    assert "After=blk-availability.service" in (out / "volume1.mount.d" / "50-cairnstone.conf").read_text()
    assert not (out / "volume9.mount.d").exists()


def _fake_statvfs(total_gb, free_gb):
    from types import SimpleNamespace
    return lambda p: SimpleNamespace(f_blocks=int(total_gb * (1 << 30) / 4096), f_bavail=int(free_gb * (1 << 30) / 4096), f_frsize=4096)


def test_system_disk(monkeypatch):
    from cairnstone import health
    monkeypatch.setattr(health, "_docker_on_system_disk", lambda: True)
    monkeypatch.setattr(health.os, "statvfs", _fake_statvfs(32, 10))
    assert health.system_disk_issues() == {}
    monkeypatch.setattr(health.os, "statvfs", _fake_statvfs(32, 1.5))         # 1.5 GB of 32: warning
    i = health.system_disk_issues()["system-disk-full"]
    assert i["level"] == "warning" and "Container Manager" in i["detail"]
    monkeypatch.setattr(health.os, "statvfs", _fake_statvfs(10, 0.2))         # 200 MB: critical
    assert health.system_disk_issues()["system-disk-full"]["level"] == "critical"
    monkeypatch.setattr(health.os, "statvfs", _fake_statvfs(500, 30))         # 6% but 30 GB: warning only by %
    assert health.system_disk_issues()["system-disk-full"]["level"] == "warning"


def test_svcgssd_dropin_skips_without_nfs_key():
    conf = open(os.path.join(ROOT, "rootfs/etc/systemd/system/rpc-svcgssd.service.d/cairnstone.conf")).read()
    assert "ExecCondition=" in conf and "nfs/" in conf


def test_smb_visibility():
    from cairnstone import shares
    base = {"name": "VMX", "path": "/volume1/VMX", "read_users": [], "write_users": ["@users"], "description": ""}
    plain = shares.smb_block(base)
    assert "browseable = yes" in plain and "hide unreadable" not in plain and "access based share enum" not in plain
    hidden = shares.smb_block({**base, "hidden": True, "hide_unreadable": True})
    assert "browseable = no" in hidden
    assert "access based share enum = yes" in hidden and "hide unreadable = yes" in hidden
