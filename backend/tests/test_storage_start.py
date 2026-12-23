from cairnstone.storage import start_plan


def part(dev, events, devices=6, level="raid5"):
    return {"dev": dev, "events": events, "devices": str(devices), "level": level}


def test_a_pool_with_one_drive_out_starts_without_it():
    p = start_plan([part(f"/dev/sd{c}1", 100) for c in "abcde"])
    assert p["how"] == "start" and p["missing"] == 1 and p["need"] == 5


def test_drives_a_few_minutes_behind_need_force():
    # what happened on a friend's NAS: one drive out, two more dropped for a moment
    parts = [part("/dev/sdb1", 26365), part("/dev/sdc1", 26365), part("/dev/sdf1", 26365),
             part("/dev/sdd1", 26364), part("/dev/sdg1", 26361)]
    p = start_plan(parts)
    assert p["how"] == "force" and p["current"] == ["/dev/sdb1", "/dev/sdc1", "/dev/sdf1"]
    assert [b["gap"] for b in p["behind"]] == [1, 4]


def test_a_drive_that_is_not_detected_is_not_forced():
    p = start_plan([part(f"/dev/sd{c}1", 26359) for c in "abef"])
    assert p["how"] == "no" and p["missing"] == 2


def test_a_drive_far_behind_is_never_taken_back():
    parts = [part(f"/dev/sd{c}1", 9000) for c in "abcd"] + [part("/dev/sde1", 100)]
    assert start_plan(parts)["how"] == "no"


def test_raid6_and_mirror():
    assert start_plan([part(f"/dev/sd{c}1", 5, 6, "raid6") for c in "abcd"])["how"] == "start"
    assert start_plan([part("/dev/sda1", 5, 2, "raid1")])["how"] == "start"
    assert start_plan([])["how"] == "no"
