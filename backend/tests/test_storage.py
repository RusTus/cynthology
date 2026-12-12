

def test_ssd_cache_chunk_size_fits_dm_cache_limit():
    from cairnstone.storage import cache_chunk_kib
    assert cache_chunk_kib(32 * 10**9) == 64                   # (small cache: LVM's default)
    for size in (480_103_981_056, 2 * 10**12, 8 * 10**12):     # (two mirrored 480 GB SSDs, bigger ones)
        k = cache_chunk_kib(size)
        assert k & (k - 1) == 0 and size / (k * 1024) <= 900_000
    assert cache_chunk_kib(480_103_981_056) == 1024                 # (the real case: was refused at 64 KiB)


def test_raid_check_progress():
    from cairnstone.storage import parse_sync_completed
    assert parse_sync_completed("1243612 / 2076672") == 1243612 / 2076672
    assert parse_sync_completed("none") is None and parse_sync_completed("") is None


def test_raid_sync_speed_setting(tmp_path, monkeypatch):
    import os
    from cairnstone import storage as st
    monkeypatch.setattr(st, "RAID_SPEED_FILE", str(tmp_path / "raid-sync-speed"))
    assert st.raid_sync_speed() == "low"                       # (default: first syncs can't starve VMs)
    assert st.put_raid_speed(st.RaidSpeed(speed="fast"), None) == {"ok": True}
    import pytest
    from fastapi import HTTPException
    with pytest.raises(HTTPException):
        st.put_raid_speed(st.RaidSpeed(speed="ludicrous"), None)
    script = open(os.path.join(os.path.dirname(__file__), "..", "..", "rootfs/usr/lib/cairnstone/md-tune")).read()
    assert "sync_speed_max" in script and 'act" = recover' in script


def test_sync_time_left():
    from cairnstone.storage import parse_finish
    mdstat = """md125 : active raid1 sdg1[1] sdf1[0]
      468718400 blocks super 1.2 [2/2] [UU]
      [===============>.....]  resync = 77.8% (364667584/468718400) finish=8.7min speed=198257K/sec

md126 : active raid5 sde1[3] sda1[0] sdc1[2] sdb1[1]
      41016695808 blocks super 1.2 level 5, 512k chunk, algorithm 2 [4/4] [UUUU]
      [=============>.......]  resync = 69.6% (9524004596/13672231936) finish=373.4min speed=185113K/sec
      bitmap: 42/102 pages [168KB], 65536KB chunk

md127 : active raid0 nvme1n1p1[2] nvme0n1p1[1] nvme2n1p1[0]
"""
    assert parse_finish(mdstat, "md126") == "6 h" and parse_finish(mdstat, "md125") == "9 min"
    assert parse_finish(mdstat, "md127") == "" and parse_finish(mdstat, "md1") == ""
    assert parse_finish("md5 : x\n   [=>] resync = 1% finish=4000.0min speed=1K/sec\n", "md5") == "3 days"


def test_drive_port_from_by_path():
    from cairnstone.storage import parse_by_path, port_label
    p = parse_by_path("pci-0000:00:17.0-ata-5")
    assert p["kind"] == "sata" and p["n"] == 5 and p["pci"] == "00:17.0"
    assert parse_by_path("pci-0000:00:17.0-ata-3.0")["n"] == 3
    assert parse_by_path("pci-0000:00:17.0-ata-5-part1") is None
    sas = parse_by_path("pci-0000:03:00.0-sas-phy2-lun-0")
    assert sas["kind"] == "sas" and sas["n"] == 2 and sas["pci"] == "03:00.0"
    assert parse_by_path("pci-0000:03:00.0-sas-exp0x500605b0000272bf-phy7-lun-0")["n"] == 7
    assert parse_by_path("pci-0000:01:00.0-nvme-1")["kind"] == "nvme"
    assert parse_by_path("pci-0000:00:14.0-usb-0:2:1.0-scsi-0:0:0:0") is None
    assert port_label({"kind": "sata", "n": 9, "pci": "00:17.0"}, "Intel SATA") == "SATA port 9 · Intel SATA"


def test_find_this_drive_dev(monkeypatch):
    from fastapi import HTTPException
    from cairnstone import storage as st
    monkeypatch.setattr(st, "DEV", True)
    monkeypatch.setattr(st, "list_disks", lambda: [{"name": "sda"}])
    r = st.locate("sda", 60)
    assert r["ok"] and r["seconds"] == 60 and "sda" in st.LOCATING
    assert st.locate("sda", 9999)["seconds"] == st.LOCATE_MAX
    st.locate_stop("sda")
    assert "sda" not in st.LOCATING
    try:
        st.locate("nosuch", 60)
        raise AssertionError("expected 404")
    except HTTPException as e:
        assert e.status_code == 404


def test_each_nvme_drive_gets_its_own_slot_number():
    # every NVMe controller calls its drive "nvme-1": three drives must still be M.2 1, 2 and 3
    from cairnstone.storage import parse_by_path
    ports = {n: parse_by_path(f"pci-0000:{pci}-nvme-1") for n, pci in
             (("nvme2n1", "0a:00.0"), ("nvme0n1", "01:00.0"), ("nvme1n1", "04:00.0"))}
    ports["sda"] = parse_by_path("pci-0000:00:17.0-ata-1")
    from cairnstone.storage import number_nvme, parse_by_path
    from cairnstone import myhw
    number_nvme(ports)
    assert [ports[n]["n"] for n in ("nvme0n1", "nvme1n1", "nvme2n1")] == [1, 2, 3]
    assert ports["sda"]["n"] == 1
    keys = {myhw.port_key(p) for p in ports.values()}
    assert keys == {"nvme:1", "nvme:2", "nvme:3", "sata:1"}
    assert myhw.short("nvme:3") == "M.2 3"


def test_other_nas_volumes_open_read_only():
    from cairnstone.storage import lvm_read_only_args, is_qnap_vg
    a = lvm_read_only_args("vg288")
    assert a[0] == "--config" and "metadata_read_only = 1" in a[1] and '"vg288"' in a[1] and "thin_check" not in a[1]
    assert 'thin_check_executable = ""' in lvm_read_only_args("vg288", check=False)[1]
    assert is_qnap_vg(["lv1", "lv544", "tp1"]) and not is_qnap_vg(["volume_1", "syno_vg_reserved_area"])


def test_repair_drive_only_needs_room_for_missing_tiers():
    from cairnstone.storage import pick_layout
    TB = 10**12 // 512
    big = ("sda", {1: (2048, 3 * TB), 2: (3 * TB + 2048, 1 * TB)})      # 4 TB drive: tier 1 + tier 2
    small = ("sdb", {1: (2048, 3 * TB)})                               # 3 TB drive: tier 1 only
    # a "4 TB" drive a few MB smaller than the pool's 4 TB drive still repairs tier 1
    assert pick_layout(4 * TB - 100, [big, small], {1}) == ("sda", {1})
    assert pick_layout(4 * TB - 100, [big], {1}) == ("sda", {1})
    # same-size drive gets both tiers
    assert pick_layout(4 * TB + 4096, [big, small], {1}) == ("sda", {1, 2})
    # a missing tier-2 part needs a drive that can hold tier 2
    assert pick_layout(4 * TB - 100, [big, small], {1, 2}) is None
    assert pick_layout(2 * TB, [big, small], {1}) is None
