import datetime
import os

os.environ["CYN_DEV"] = "1"

from cynthology import snapshots  # noqa: E402

UTC = datetime.timezone.utc


def make(tmp_path, monkeypatch, schedule="daily", keep=3, existing=()):
    share = {"name": "s", "path": str(tmp_path), "snap_schedule": schedule, "snap_keep": keep}
    monkeypatch.setattr(snapshots.shares_mod, "load", lambda: [share])
    for n in existing:
        os.makedirs(tmp_path / ".snapshots" / n)
    return share


def test_first_run_takes_snapshot(tmp_path, monkeypatch):
    make(tmp_path, monkeypatch)
    assert snapshots.run_due() == ["s"]
    assert len(snapshots.list_snaps({"path": str(tmp_path)})) == 1


def test_not_due_yet(tmp_path, monkeypatch):
    now = datetime.datetime(2026, 11, 25, 12, 0, tzinfo=UTC)
    make(tmp_path, monkeypatch, existing=["@GMT-2026.11.25-01.00.00"])
    assert snapshots.run_due(now) == []


def test_due_with_slack(tmp_path, monkeypatch):
    # hourly timer fires a little early: 23h57m after the last one still counts as a day
    now = datetime.datetime(2026, 11, 26, 0, 57, tzinfo=UTC)
    make(tmp_path, monkeypatch, existing=["@GMT-2026.11.25-01.00.00"])
    assert snapshots.run_due(now) == ["s"]


def test_retention_prunes_oldest(tmp_path, monkeypatch):
    old = [f"@GMT-2026.11.{d:02d}-01.00.00" for d in range(1, 6)]
    share = make(tmp_path, monkeypatch, schedule="off", keep=2, existing=old)
    assert snapshots.prune(share) == 3
    assert snapshots.list_snaps(share) == old[-2:]


def test_keep_zero_keeps_all(tmp_path, monkeypatch):
    old = [f"@GMT-2026.11.{d:02d}-01.00.00" for d in range(1, 6)]
    share = make(tmp_path, monkeypatch, keep=0, existing=old)
    assert snapshots.prune(share) == 0


def test_ignores_foreign_dirs(tmp_path, monkeypatch):
    share = make(tmp_path, monkeypatch, existing=["@GMT-2026.11.01-01.00.00", "manual-backup"])
    assert snapshots.list_snaps(share) == ["@GMT-2026.11.01-01.00.00"]


def test_one_failing_share_doesnt_stop_the_rest(tmp_path, monkeypatch):
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir()
    b.mkdir()
    shares = [{"name": "a", "path": str(a), "snap_schedule": "daily"}, {"name": "b", "path": str(b), "snap_schedule": "daily"}]
    monkeypatch.setattr(snapshots.shares_mod, "load", lambda: shares)
    real, sent = snapshots.take, []
    monkeypatch.setattr(snapshots, "take", lambda s: (_ for _ in ()).throw(OSError("no space")) if s["name"] == "a" else real(s))
    from cynthology import notify
    monkeypatch.setattr(notify, "notify", lambda *a, **k: sent.append(a))
    assert snapshots.run_due() == ["b"]
    assert sent and "a: no space" in sent[0][2]


def test_smart_retention_over_a_year():
    """Hourly snapshots for 400 days, pruned every hour as the timer does."""
    H, D = 3600, 86400
    start = 1_700_000_000
    kept: list[float] = []
    for i in range(400 * 24):
        now = start + i * H
        kept = sorted(snapshots.smart_keep(kept + [now], now))
    now = start + (400 * 24 - 1) * H
    ages = [now - t for t in kept]
    assert len(kept) <= 24 + 31 + 13 + 14                    # (bounded: about 80, not 9600)
    assert sum(a < D for a in ages) >= 24                   # every hour of the last day
    assert len({int(t // D) for t in kept if D <= now - t <= 30 * D}) >= 29     # one a day for a month
    assert 330 * D <= max(ages) <= 366 * D                  # and back about a year
    assert all(a <= 366 * D for a in ages)                  # (older than a year: gone)


def test_smart_retention_is_stable():
    """A snapshot kept for a day/week/month stays kept as long as its tier lasts (no churn)."""
    H = 3600
    start = 1_700_000_000
    kept: list[float] = []
    history = {}
    for i in range(120 * 24):
        now = start + i * H
        before = set(kept)
        kept = sorted(snapshots.smart_keep(kept + [now], now))
        for t in before - set(kept):
            history[t] = now - t
    assert all(age > 86400 for age in history.values())     # (nothing younger than a day is ever pruned)


def test_prune_smart_and_locked(tmp_path, monkeypatch):
    names = [f"@GMT-2026.{m:02d}.{d:02d}-01.00.00" for m in (9, 10, 11) for d in range(1, 29)]
    share = make(tmp_path, monkeypatch, keep=0, existing=names)
    share["snap_retention"] = "smart"
    monkeypatch.setattr(snapshots, "lock_until", lambda s, n: 9e9 if n == "@GMT-2026.09.02-01.00.00" else None)
    now = datetime.datetime(2026, 11, 28, 12, tzinfo=UTC).timestamp()
    gone = snapshots.prune(share, now)
    left = snapshots.list_snaps(share)
    assert gone > 0 and "@GMT-2026.09.02-01.00.00" in left and names[-1] in left
    assert all(n in left for n in names if snapshots.snap_time(n).timestamp() > now - 30 * 86400)   # (dailies of the last month)


def test_enable_all(tmp_path, monkeypatch):
    from cynthology import protection
    shares = [{"name": n, "path": str(tmp_path / n)} for n in ("docs", "downloads", "already")]
    shares[2]["snap_schedule"] = "daily"
    for s in shares:
        os.makedirs(s["path"])
    monkeypatch.setattr(snapshots.shares_mod, "load", lambda: shares)
    monkeypatch.setattr(snapshots.shares_mod, "write_configs", lambda items: None)
    monkeypatch.setattr(snapshots, "supported", lambda s: True)
    monkeypatch.setattr(protection, "exempt", lambda: {"downloads": {}})
    assert snapshots.enable(snapshots.EnableAll())["enabled"] == ["docs"]
    assert shares[0]["snap_schedule"] == "hourly" and shares[0]["snap_retention"] == "smart"
    assert shares[2]["snap_schedule"] == "daily"                                          # (left as chosen)
    assert snapshots.enable(snapshots.EnableAll(shares=["downloads"]))["enabled"] == ["downloads"]   # (asked for by name)
