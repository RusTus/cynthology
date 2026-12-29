from cairnstone.storage import start_plan


T = 1_766_000_000


def part(dev, events, devices=6, level="raid5", ago=0):
    return {"dev": dev, "events": events, "devices": str(devices), "level": level, "updated": T - ago}


def test_a_pool_with_one_drive_out_starts_without_it():
    p = start_plan([part(f"/dev/sd{c}1", 100) for c in "abcde"])
    assert p["how"] == "start" and p["missing"] == 1 and p["need"] == 5


def test_drives_a_few_minutes_behind_need_force():
    # what happened on a friend's NAS: one drive out, two more dropped for a moment
    parts = [part("/dev/sdb1", 26365), part("/dev/sdc1", 26365), part("/dev/sdf1", 26365),
             part("/dev/sdd1", 26364, ago=150), part("/dev/sdg1", 26361, ago=259)]
    p = start_plan(parts)
    assert p["how"] == "force" and p["current"] == ["/dev/sdb1", "/dev/sdc1", "/dev/sdf1"]
    assert [b["gap"] for b in p["behind"]] == [1, 4] and [b["secs"] for b in p["behind"]] == [150, 259]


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


def test_few_events_but_hours_behind_stays_out():
    # the next day on the same NAS: the upper layer's 4 TB part was 5 events but 6.5 hours behind
    parts = [part("/dev/sdf2", 11037, 3), part("/dev/sdc2", 11032, 3, ago=6 * 3600 + 1800)]
    p = start_plan(parts)
    assert p["how"] == "no" and not p["behind"][0]["close"]


def test_a_part_whose_time_cant_be_read_is_not_forced():
    parts = [part(f"/dev/sd{c}1", 100) for c in "abc"] + [dict(part("/dev/sdd1", 99), updated=None), part("/dev/sde1", 99, ago=60)]
    assert start_plan(parts)["how"] == "no"


def test_update_time_from_examine():
    from cairnstone.storage import update_time
    ex = "/dev/sdc1:\n          Magic : a92b4efc\n    Update Time : Tue Dec 22 17:42:16 2026\n  Bad Block Log : 512"
    a, b = update_time(ex), update_time(ex.replace("17:42:16", "17:46:35"))
    assert b - a == 259 and update_time("nothing") is None and update_time("Update Time : garbage") is None
