"""TrueCrypt / VeraCrypt: which drives are offered, and the exact commands (the real opening needs a kernel with
dm-crypt - it's tried on a real VM in tests/e2e)."""
from cairnstone import tcrypt


def _disk(name, children=None, **kw):
    return {"name": name, "kname": name, "type": "disk", "size": 64 << 30, "tran": kw.pop("tran", "usb"),
            "model": "Stick", "vendor": "", "fstype": kw.pop("fstype", None), "mountpoint": None, "children": children, **kw}


def _part(name, **kw):
    return {"name": name, "kname": name, "type": "part", "size": 32 << 30, "fstype": None, "mountpoint": None,
            "parttype": "0x7", **kw}


def test_only_drives_nothing_uses_are_offered():
    no_holders = lambda _k: []      # noqa: E731
    disks = [
        _disk("sda", tran="sata", children=[_part("sda1", fstype="linux_raid_member"), _part("sda2")]),   # a pool member
        _disk("nvme0n1", tran="nvme", children=[_part("nvme0n1p1", fstype="vfat", mountpoint="/boot/efi"),
                                                _part("nvme0n1p2", parttype="21686148-6449-6e6f-744e-656564454649")]),  # system
        _disk("sdb"),                                                                   # a whole drive, random-looking
        _disk("sdc", children=[_part("sdc1", fstype="exfat"), _part("sdc2")]),          # a recognised fs on it: left alone
        _disk("sdd", children=[_part("sdd1"), _part("sdd2", size=4096)]),               # (too small to be a volume)
        _disk("sde", children=[_part("sde1", parttype="E3C9E316-0B5C-4DB8-817D-F92DF00215AE"), _part("sde2")]),
        _disk("loop0"),
    ]
    got = tcrypt.candidates(disks, holders=no_holders)
    assert [c["device"] for c in got] == ["sdb", "sdd1", "sde2"]
    assert got[0]["whole_disk"] and got[0]["usb"]
    # an opened volume (held by device-mapper) isn't offered again, nor anything else on that disk
    held = lambda k: ["dm-0"] if k == "sdd1" else []     # noqa: E731
    assert [c["device"] for c in tcrypt.candidates(disks, holders=held)] == ["sdb", "sde2"]


def test_the_password_never_goes_on_the_command_line():
    b = tcrypt.OpenBody(device="sdb", password="hunter2", pim=485, hidden=True)
    cmd = tcrypt.open_args("cyn-tc1", "/dev/sdb", b, ["/volume1/k/key.jpg"])
    assert cmd[:5] == ["cryptsetup", "open", "--type", "tcrypt", "--veracrypt"]
    assert "--veracrypt-pim=485" in cmd and "--tcrypt-hidden" in cmd and "--readonly" in cmd
    assert "--key-file=/volume1/k/key.jpg" in cmd and cmd[-2:] == ["/dev/sdb", "cyn-tc1"]
    assert not any("hunter2" in x for x in cmd)
    cmd = tcrypt.open_args("cyn-tc1", "/dev/loop3", tcrypt.OpenBody(path="a/b.hc", password="x", writable=True), [])
    assert "--readonly" not in cmd and "--tcrypt-hidden" not in cmd


def test_read_only_really_is():
    m = tcrypt.mount_args("ntfs", "/dev/mapper/cyn-tc1", "/volumeCrypt1", False)
    assert m[:3] == ["mount", "-t", "ntfs3"] and m[4].startswith("ro,") and "gid=100" in m[4] and "noexec" in m[4]
    assert ",noload" in tcrypt.mount_args("ext4", "/d", "/m", False)[4]          # (no journal replay)
    assert "noload" not in tcrypt.mount_args("ext4", "/d", "/m", True)[4]
    assert tcrypt.mount_args("hfsplus", "/d", "/m", True)[4].startswith("ro,")  # (HFS+: read-only always)
    try:
        tcrypt.mount_args("crypto_LUKS", "/d", "/m", False)
        raise AssertionError("should refuse")
    except ValueError:
        pass


def test_file_station_offers_it_on_likely_containers():
    assert tcrypt.looks_like("Taxes.hc") and tcrypt.looks_like("old.TC") and tcrypt.looks_like("secret")
    assert not tcrypt.looks_like("movie.mp4") and not tcrypt.looks_like("notes.txt")
