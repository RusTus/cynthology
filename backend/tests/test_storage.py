

def test_ssd_cache_chunk_size_fits_dm_cache_limit():
    from cynthology.storage import cache_chunk_kib
    assert cache_chunk_kib(32 * 10**9) == 64                   # (small cache: LVM's default)
    for size in (480_103_981_056, 2 * 10**12, 8 * 10**12):     # (two mirrored 480 GB SSDs, bigger ones)
        k = cache_chunk_kib(size)
        assert k & (k - 1) == 0 and size / (k * 1024) <= 900_000
    assert cache_chunk_kib(480_103_981_056) == 1024                 # (the real case: was refused at 64 KiB)


def test_raid_check_progress():
    from cynthology.storage import parse_sync_completed
    assert parse_sync_completed("1243612 / 2076672") == 1243612 / 2076672
    assert parse_sync_completed("none") is None and parse_sync_completed("") is None


def test_raid_sync_speed_setting(tmp_path, monkeypatch):
    import os
    from cynthology import storage as st
    monkeypatch.setattr(st, "RAID_SPEED_FILE", str(tmp_path / "raid-sync-speed"))
    assert st.raid_sync_speed() == "low"                       # (default: first syncs can't starve VMs)
    assert st.put_raid_speed(st.RaidSpeed(speed="fast"), None) == {"ok": True}
    import pytest
    from fastapi import HTTPException
    with pytest.raises(HTTPException):
        st.put_raid_speed(st.RaidSpeed(speed="ludicrous"), None)
    script = open(os.path.join(os.path.dirname(__file__), "..", "..", "rootfs/usr/lib/cynthology/md-tune")).read()
    assert "sync_speed_max" in script and 'act" = recover' in script
