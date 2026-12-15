"""Disk errors that don't announce themselves: Btrfs counters, scrub results, kernel I/O errors."""
import os

os.environ["CYN_DEV"] = "1"

from cairnstone import diskerrors, storage  # noqa: E402

STATS = """[/dev/md2].write_io_errs    0
[/dev/md2].read_io_errs     3
[/dev/md2].flush_io_errs    0
[/dev/md2].corruption_errs  0
[/dev/md2].generation_errs  0
[/dev/md3].write_io_errs    0
[/dev/md3].read_io_errs     0
[/dev/md3].flush_io_errs    0
[/dev/md3].corruption_errs  2
[/dev/md3].generation_errs  0
"""
POOL = {"id": 1, "label": "Volume 1", "mount": "/volume1", "fs": "btrfs"}


def test_counters_alert_only_when_they_rise():
    st = diskerrors.parse_stats(STATS)
    assert st["/dev/md2"]["read_io_errs"] == 3 and st["/dev/md3"]["corruption_errs"] == 2
    i = diskerrors.pool_issues(POOL, st, {})["pool-1-fs-errors"]
    assert i["level"] == "critical" and "md3: 2 checksum errors" in i["detail"]
    assert diskerrors.pool_issues(POOL, st, {"1": st}) == {}                    # (marked as seen)
    seen_some = {"1": {"/dev/md2": {"read_io_errs": 3}}}
    assert diskerrors.pool_issues(POOL, {"/dev/md2": {"read_io_errs": 5}}, seen_some)["pool-1-fs-errors"]["level"] == "warning"


def test_scrub_results():
    assert diskerrors.scrub_issues(POOL, {"state": "finished", "errors": "no errors found"}) == {}
    assert diskerrors.scrub_issues(POOL, {"state": "running", "uncorrectable": 4}) == {}
    w = diskerrors.scrub_issues(POOL, {"state": "finished", "errors": "csum=5", "corrected": 5, "uncorrectable": 0})
    assert w["pool-1-scrub-errors"]["level"] == "warning"
    c = diskerrors.scrub_issues(POOL, {"state": "finished", "errors": "csum=5", "corrected": 3, "uncorrectable": 2})
    assert c["pool-1-scrub-errors"]["level"] == "critical"


def test_scrub_status_parses_counts(monkeypatch):
    out = """UUID:             1234
Scrub started:    Tue Dec  1 02:00:01 2026
Status:           finished
Duration:         3:12:05
Total to scrub:   3.20TiB
Rate:             290.12MiB/s
Error summary:    csum=5
  Corrected:      3
  Uncorrectable:  2
  Unverified:     0
"""
    monkeypatch.setattr(storage, "DEV", False)
    monkeypatch.setattr(storage, "read_only", lambda cmd: out)
    s = storage.scrub_status(POOL)
    assert s["state"] == "finished" and s["corrected"] == 3 and s["uncorrectable"] == 2


def test_kernel_errors_kept_for_a_day(tmp_path, monkeypatch):
    monkeypatch.setattr(diskerrors, "KERNEL", str(tmp_path / "k.json"))
    now = 1_800_000_000.0
    log = [(now - 60, "kernel: blk_update_request: I/O error, dev sdc, sector 123 op 0x0:(READ)"),
           (now - 50, "kernel: ata3.00: failed command: READ FPDMA QUEUED"),
           (now - 40, "kernel: usb 1-2: new high-speed USB device")]
    i = diskerrors.kernel_issues(now, journal=lambda since: log)["kernel-io-errors"]
    assert "sdc (SATA 5): 1" in i["detail"] and "ata3.00 (SATA 3): 1" in i["detail"] and i["drives"] == ["sdc"]
    assert "2 error(s)" in diskerrors.kernel_issues(now + 600, journal=lambda since: log)["kernel-io-errors"]["detail"]  # (no doubles)
    assert diskerrors.kernel_issues(now + 25 * 3600, journal=lambda since: []) == {}


def test_md_disk_failure_names_the_drive():
    h = diskerrors.parse_kernel([(1.0, "md/raid1:md2: Disk failure on sdb3, disabling device.")])
    assert h[0]["dev"] == "sdb3"


def test_kernel_ignores_optical_floppy_loop():
    lines = [(1.0, "I/O error, dev sr0, sector 0 op 0x0:(READ)"), (2.0, "Buffer I/O error on dev fd0, logical block 0"),
             (3.0, "I/O error, dev loop3, sector 8"), (4.0, "I/O error, dev sdb, sector 8")]
    assert [h["dev"] for h in diskerrors.parse_kernel(lines)] == ["sdb"]


def test_failing_drive_named_when_its_partitions_dont_appear(monkeypatch):
    from cairnstone import diskerrors, myhw, storage
    monkeypatch.setattr(diskerrors, "_journal", lambda since: [
        (1.0, "kernel: I/O error, dev sdf, sector 2048 op 0x1:(WRITE) flags 0x800 phys_seg 1 prio class 2"),
        (2.0, "kernel: ata9.00: failed command: WRITE FPDMA QUEUED"),
        (3.0, "kernel: I/O error, dev sdc, sector 8 op 0x0:(READ)")])
    monkeypatch.setattr(myhw, "where", lambda name, port=None: {"sdf": "sdf (SATA 9)", "ata9.00": "ata9.00 (SATA 9)"}.get(name, name))
    msg = storage._recent_io_errors("/dev/sdf")
    assert msg.startswith("sdf (SATA 9) gave 2 read/write errors") and "Leave sdf out of the pool" in msg
    assert storage._recent_io_errors("/dev/sda") == ""


def test_host_managed_smr_drive_is_not_offered_for_a_pool(monkeypatch):
    from fastapi import HTTPException
    from cairnstone import storage
    monkeypatch.setattr(storage, "list_disks", lambda: [{"name": "sdf", "size": 14 * 10**12, "system": False, "in_use": False,
                                                         "zoned": "host-managed", "model": "HGST HSH721414ALE6M0"}])
    monkeypatch.setattr(storage, "_pooled_disks", lambda: {})
    assert storage.disks()[0]["usage"] == "zoned"
    try:
        storage._free_disks(["sdf"])
        raise AssertionError("should refuse")
    except HTTPException as e:
        assert "host-managed SMR" in e.detail


def test_host_managed_smr_drive_becomes_an_archive_pool_on_its_own(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from fastapi import HTTPException
    from cairnstone import storage
    smr = {"name": "sdf", "size": 14 * 10**12, "system": False, "in_use": True, "zoned": "host-managed", "model": "HGST HSH721414ALE6M0"}
    hdd = {"name": "sdb", "size": 4 * 10**12, "system": False, "in_use": False, "zoned": "", "model": "WDC"}
    monkeypatch.setattr(storage, "list_disks", lambda: [smr, hdd])
    monkeypatch.setattr(storage, "_pooled_disks", lambda: {})
    monkeypatch.setattr(storage, "POOLS_FILE", str(tmp_path / "pools.json"))
    assert list(storage._free_disks(["sdf"], zoned_alone=True)) == ["sdf"]        # (old data on it: it's erased)
    for names in (["sdf", "sdb"],):
        try:
            storage._free_disks(names, zoned_alone=True)
            raise AssertionError("should refuse")
        except HTTPException as e:
            assert "archive pool of its own" in e.detail
    for raid, fs in (("shr", "btrfs"), ("basic", "ext4")):
        try:
            storage.create_pool(storage.PoolCreate(raid=raid, disks=["sdf"], fs=fs))
            raise AssertionError("should refuse")
        except HTTPException as e:
            assert "archive pool" in e.detail
    # built: Btrfs straight on the drive - no partitions, md or LVM
    ran = []
    monkeypatch.setattr(storage, "run", lambda cmd, check=True, **kw: ran.append(cmd) or "")
    monkeypatch.setattr(storage, "DEV", True)
    pool = storage._build_zoned_pool(storage.PoolCreate(raid="basic", disks=["sdf"], label="Archive"),
                                     SimpleNamespace(usable_bytes=smr["size"]), {"step": 0})
    assert pool["zoned"] and pool["arrays"] == [] and pool["vg"] is None and pool["disks"] == ["sdf"]
    assert ["mkfs.btrfs", "-f", "-L", "Archive", "-d", "single", "-m", "dup", "/dev/sdf"] in ran
    assert not any(c[0] in ("sgdisk", "mdadm", "pvcreate", "vgcreate", "lvcreate") for c in ran)
    assert storage.load_pools()[0]["id"] == pool["id"]
    try:
        storage._native_only(pool)                    # (add drive / spare / cache / RAID change: not on such a drive)
        raise AssertionError("should refuse")
    except HTTPException as e:
        assert "host-managed SMR" in e.detail
