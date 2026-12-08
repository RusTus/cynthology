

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
