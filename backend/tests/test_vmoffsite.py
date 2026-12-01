"""Offsite copies of VMware backups: a Backup task (real restic) copies the VMware folder; a version is brought back
onto an empty NAS; the clean-up waits while a copy reads."""
import os
import shutil

import pytest

os.environ["CYN_DEV"] = "1"

from cynthology import backup, vmoffsite, vmware  # noqa: E402
from test_vmware import FakeVS, share  # noqa: E402,F401

needs_restic = pytest.mark.skipif(not shutil.which("restic"), reason="restic isn't installed")


@pytest.fixture
def env(share, tmp_path, monkeypatch):  # noqa: F811
    bdir = tmp_path / "backupstate"
    bdir.mkdir()
    monkeypatch.setattr(backup, "DIR", str(bdir))
    monkeypatch.setattr(backup, "TASKS", str(bdir / "tasks.json"))
    for k, v in {"DIR": tmp_path / "state", "LOCK": tmp_path / "state/copy.lock", "LOG": tmp_path / "state/offsite.log"}.items():
        monkeypatch.setattr(vmoffsite, k, str(v))
    vmware._save_config({**vmware.config(), "host": "vc", "user": "u", "password": "p", "share": "vmbackups",
                         "jobs": [{"id": "j1", "name": "One", "vms": ["vm-1"], "keep_last": 5, "cbt": False}]})
    t = {"id": "c1", "name": "To the other NAS", "sources": [vmoffsite.SRC], "exclude": [],
         "dest": {"type": "local", "path": str(tmp_path / "offsite"), "uuid": ""},
         "schedule": {"enabled": True, "after_vmware": True, "time": "02:00", "days": list(range(7))}, "retention": {}}
    backup.save_tasks([t])
    with open(backup._pw_file("c1"), "w") as f:
        f.write("correct horse battery staple")
    return share, t


def test_clean_up_waits_while_a_copy_reads(env):
    with vmoffsite.copy_hold():
        with vmoffsite.gc_allowed() as ok:
            assert ok is False
    with vmoffsite.gc_allowed() as ok:
        assert ok is True


def test_copy_tasks_follow_the_vmware_job(env, monkeypatch):
    started = []
    monkeypatch.setattr(backup, "start", lambda tid, action="run": started.append(tid))
    assert backup.next_run(env[1]) is None and backup.due() == []          # (not on the clock - after each job)
    vmware.after_run({"state": "ok", "summary": {}})
    assert started == ["c1"]


@needs_restic
def test_copy_and_bring_back_onto_an_empty_nas(env, tmp_path):
    share, t = env
    disk = os.urandom(vmware.CHUNK * 2 + 123)
    vs = FakeVS(disk)
    assert vmware.run_backup(vs, job_id="j1")["state"] == "ok"
    (ver, m), = vmware.open_repo().backups()["u-web"]
    backup.do_backup("c1")
    assert backup.read_status("c1")["state"] == "success", open(backup._log_file("c1")).read()
    snaps = vmoffsite.snapshots("c1")
    assert len(snaps) == 1
    vers = vmoffsite.versions("c1", snaps[0]["id"])
    assert [(v["uuid"], v["version"], v["vm"], v["here"]) for v in vers] == [("u-web", ver, m["vm"], True)]
    # the NAS loses everything; on the new one, the same destination and password make a new task
    shutil.rmtree(share / "VMware")
    backup.save_tasks([{**t, "id": "c2"}])
    os.rename(backup._pw_file("c1"), backup._pw_file("c2"))
    assert [s["id"] for s in vmoffsite.snapshots("c2")] == [snaps[0]["id"]]
    assert vmware.open_repo().backups() == {}
    assert vmoffsite.versions("c2", snaps[0]["id"])[0]["here"] is False
    r = vmoffsite.bring_back("c2", snaps[0]["id"], "u-web", ver, log=lambda x: None)
    assert r["pieces"] >= 1 and vmware.read_status()["offsite"]["state"] == "ok"
    repo = vmware.open_repo()
    (ver2, m2), = repo.backups()["u-web"]
    ext = next(f for f in m2["files"] if f["kind"] == "extent")
    assert ver2 == ver and b"".join(repo.blocks(ext["chunks"])) == disk               # (the disk, exactly)
    assert not os.path.exists(repo.work_path(f"offsite/{snaps[0]['id']}-{ver}"))      # (nothing left in the work folder)
    # bringing it back again: nothing to fetch
    assert vmoffsite.bring_back("c2", snaps[0]["id"], "u-web", ver, log=lambda x: None)["pieces"] == 0
    with pytest.raises(RuntimeError, match="isn't in this copy"):
        vmoffsite.bring_back("c2", snaps[0]["id"], "u-web", "20200101-000000", log=lambda x: None)


def test_a_version_brought_back_survives_the_next_clean_up(env):
    vs = FakeVS(os.urandom(vmware.CHUNK))
    vmware._save_config({**vmware.config(), "jobs": [{"id": "j1", "name": "One", "vms": ["vm-1"], "keep_last": 1, "cbt": False}]})
    assert vmware.run_backup(vs, job_id="j1")["state"] == "ok"
    repo = vmware.open_repo()
    (ver, m), = repo.backups()["u-web"]
    old = "20200101-000000"
    repo.save_manifest("u-web", old, {**m, "time": 1577836800, "brought_back": int(__import__("time").time())})
    assert vmware.run_backup(vs, job_id="j1")["state"] == "ok"
    assert old in [v for v, _ in vmware.open_repo().backups()["u-web"]]
