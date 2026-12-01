"""Checking VMware backups: integrity of the pieces, and boot tests through Instant Recovery (vSphere faked)."""
import os

os.environ["CYN_DEV"] = "1"

from cynthology import instant, vmverify, vmware  # noqa: E402
from test_instant import env  # noqa: E402,F401
from test_vmware import FakeVS, _cfg  # noqa: E402


def _backup(n=2):
    vs = FakeVS(os.urandom(n * vmware.CHUNK))
    vs.power_on = lambda vid: None
    _cfg(cbt=False)
    vmware.run_backup(vs)
    return vs


def test_integrity_finds_damaged_and_missing_pieces(env):
    share, _ = env
    _backup()
    repo = vmware.open_repo()
    r = vmverify.check_pieces(repo, log=lambda x: None)
    assert r["bad_count"] == 0 and r["missing_count"] == 0 and r["pieces"] >= 2
    ver, m = repo.backups()["u-web"][-1]
    ext = next(f for f in m["files"] if f["kind"] == "extent")
    a, b = ext["chunks"][0], ext["chunks"][1]
    (share / "VMware/chunks" / a[:2] / a).write_bytes(b"bit rot")
    os.remove(share / "VMware/chunks" / b[:2] / b)
    r = vmverify.check_pieces(repo, log=lambda x: None)
    assert r["bad_count"] == 1 and r["missing_count"] == 1 and r["affected"] == [{"vm": "web", "version": ver}]
    repo.close()


class BootVS(FakeVS):
    """FakeVS plus what a boot test reads: the guest's state and a screenshot."""

    def __init__(self, *a, guest="guestToolsRunning", power="poweredOn", **kw):
        super().__init__(*a, **kw)
        self.guest, self.power_state = guest, power

    def _vm(self, vid):
        return vid

    def _props(self, obj, paths):
        # (like vCenter: a property path that doesn't exist is an error - the simulator quietly ignores it)
        real = {"guest.toolsRunningStatus": self.guest, "guestHeartbeatStatus": "green", "runtime.powerState": self.power_state}
        bad = [p for p in paths if p not in real]
        if bad:
            raise ValueError(f"InvalidProperty: {bad}")
        return {p: real[p] for p in paths}


def test_boot_test_passes_and_cleans_up(env, monkeypatch):
    share, calls = env
    vs = _backup()
    boot = BootVS(b"x")
    boot.__dict__.update({k: v for k, v in vs.__dict__.items() if k not in ("guest", "power_state")})
    boot.power_on = lambda vid: None
    monkeypatch.setattr(vmverify, "_screenshot", lambda vs, vm, sid: "abcd1234.png")
    repo = vmware.open_repo()
    ver, _ = repo.backups()["u-web"][-1]
    r = vmverify.boot_test(boot, repo, "u-web", ver, "host-1", "web", wait=5, log=lambda x: None, settle=0)
    assert r["ok"] and "VMware Tools answered" in r["detail"] and r["shot"] == "abcd1234.png"
    assert instant.sessions() == [] and ("remove", "vm-2") in calls                   # (the test VM is gone again)
    boot.power_state = "poweredOff"
    r = vmverify.boot_test(boot, repo, "u-web", ver, "host-1", "web", wait=5, log=lambda x: None, settle=0)
    assert not r["ok"] and "switched itself off" in r["detail"] and instant.sessions() == []
    repo.close()
