

def test_ssd_cache_chunk_size_fits_dm_cache_limit():
    from cynthology.storage import cache_chunk_kib
    assert cache_chunk_kib(32 * 10**9) == 64                   # (small cache: LVM's default)
    for size in (480_103_981_056, 2 * 10**12, 8 * 10**12):     # (two mirrored 480 GB SSDs, bigger ones)
        k = cache_chunk_kib(size)
        assert k & (k - 1) == 0 and size / (k * 1024) <= 900_000
    assert cache_chunk_kib(480_103_981_056) == 1024                 # (the real case: was refused at 64 KiB)
