"""System Health: signs of failing hardware in the kernel log (from a real NAS with a bad memory stick)."""
import os

os.environ["CYN_DEV"] = "1"

from cynthology import crashcheck as cc  # noqa: E402

REAL = """2026-12-01T20:41:43-06:00 FAGIN kernel: BTRFS info (device dm-0): use zstd compression, level 3
2026-12-01T20:50:12-06:00 FAGIN kernel: show_signal: 96 callbacks suppressed
2026-12-01T20:50:12-06:00 FAGIN kernel: traps: python3[11465] general protection fault ip:57a5e2 sp:7ffde061f400 error:0 in python3.13[17a5e2,420000+320000]
2026-12-01T20:55:05-06:00 FAGIN kernel: python3: Corrupted page table at address 8fa038
2026-12-01T20:55:05-06:00 FAGIN kernel: Oops: Bad pagetable: 000d [#1] PREEMPT SMP NOPTI
2026-12-01T20:55:26-06:00 FAGIN kernel: rcu: INFO: rcu_preempt detected stalls on CPUs/tasks:
"""
CLEAN = """2026-12-01T21:13:16-06:00 FAGIN kernel: ixgbe 0000:05:00.0: registered PHC device on enp5s0f0
2026-12-01T21:13:19-06:00 FAGIN kernel: ixgbe 0000:05:00.0 enp5s0f0: NIC Link is Up 1 Gbps, Flow Control: RX/TX
"""


def test_the_real_crash_is_recognised():
    a = cc.analyse(REAL)
    assert a["kernel"] == "2026-12-01T20:55:05-06:00" and a["apps"] == 97 and a["hardware"] is None
    assert cc.analyse(CLEAN) == {"kernel": None, "hardware": None, "apps": 0}


def test_health_messages():
    clean = cc.analyse(CLEAN)
    assert cc.issues(clean, clean) == {}
    after = cc.issues(cc.analyse(REAL), clean)                    # (restarted since)
    assert after["kernel-crash"]["level"] == "warning" and "Test memory" in after["kernel-crash"]["detail"]
    during = cc.issues(clean, cc.analyse(REAL))
    assert during["kernel-crash"]["level"] == "critical" and "app-crashes" in during
    mce = cc.analyse("2026-12-02T01:00:00 x kernel: mce: [Hardware Error]: Machine check events logged\n")
    assert cc.issues(clean, mce)["hw-error"]["level"] == "critical"


SATA = """2026-12-02T07:23:15-06:00 FAGIN kernel: ata1.00: exception Emask 0x0 SAct 0x1f08000 SErr 0x50000 action 0x6 frozen
2026-12-02T07:23:15-06:00 FAGIN kernel: ata1: SError: { PHYRdyChg CommWake }
2026-12-02T07:23:15-06:00 FAGIN kernel: ata1.00: failed command: WRITE FPDMA QUEUED
2026-12-02T07:23:16-06:00 FAGIN kernel: ata1: hard resetting link
2026-12-02T07:23:16-06:00 FAGIN kernel: ata1: SATA link up 6.0 Gbps (SStatus 133 SControl 300)
"""


def test_sata_link_errors_name_the_drive():
    ev = cc.sata_events(SATA)
    assert ev == {"ata1": 1}
    i = cc.sata_issues(ev, {"ata1": "sda"})["sata-ata1"]
    assert i["title"] == "Drive sda: connection errors (1 in the last 24 hours)" and "cable" in i["detail"]
    assert "SATA port 3" in cc.sata_issues({"ata3": 2}, {})["sata-ata3"]["title"]
    assert cc.sata_issues({}, {}) == {}


def test_health_messages_stay_quiet_without_sata_errors(monkeypatch):
    monkeypatch.setattr(cc, "sata_issues", lambda: {})
    clean = cc.analyse(CLEAN)
    assert cc.issues(clean, clean) == {}
