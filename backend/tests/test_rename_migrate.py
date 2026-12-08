"""rename-migrate (Cynthology -> Cairnstone) on a copy of an installed system's files, forward and back."""
import os
import subprocess
import sys

HERE = os.path.dirname(__file__)
REPO = os.path.abspath(os.path.join(HERE, "..", ".."))
TOOL = os.path.join(REPO, "rootfs", "usr", "lib", "cairnstone", "rename-migrate")


def put(root, path, text="", mode=0o644):
    p = root / path.lstrip("/")
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)
    os.chmod(p, mode)
    return p


def run(root, *args):
    r = subprocess.run([sys.executable, TOOL, *args], env={**os.environ, "CYN_MIGRATE_ROOT": str(root)},
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    return r.stdout


def old_system(root):
    put(root, "/opt/cynthology/backend/cynthology/main.py", "old")
    put(root, "/usr/lib/cynthology/rollback", "old")
    put(root, "/var/lib/cynthology/shares.json", '[{"name": "web", "write_users": ["@cynthology-admin"]}]')
    put(root, "/var/lib/cynthology/thumbs/x.json", '"cynthology-admin"')                 # (cache: not looked at)
    put(root, "/var/lib/cynthology-rollback/p1/meta.json", "{}")
    put(root, "/etc/cynthology/tls/cert.pem", "CERT")
    put(root, "/etc/cynthology-release", "1.21.66\n")
    put(root, "/etc/systemd/system/cynthology-ui.service",
        "[Service]\nExecStart=/usr/bin/python3 -m cynthology.serve\nWorkingDirectory=/opt/cynthology/backend\n")
    put(root, "/etc/systemd/system/cynthology-backup.timer", "[Timer]\nOnCalendar=hourly\n")
    os.makedirs(root / "etc/systemd/system/timers.target.wants")
    os.symlink("/etc/systemd/system/cynthology-backup.timer", root / "etc/systemd/system/timers.target.wants/cynthology-backup.timer")
    put(root, "/etc/systemd/system/smbd.service.d/cynthology-volumes.conf", "[Unit]\nAfter=cynthology-volumes.service\n")
    put(root, "/etc/systemd/system/cyn-task-3.service",
        "[Service]\nExecStart=/usr/bin/python3 -m cynthology.tasks run 3\nEnvironment=CYN_STATE=/var/lib/cynthology\n")
    put(root, "/etc/nginx/sites-enabled/cynthology-web.conf",
        "ssl_certificate /etc/letsencrypt/live/cynthology/fullchain.pem;\nlocation /cynthology/ { alias /usr/lib/cynthology/x; }\n")
    put(root, "/etc/samba/cyn-shares.conf", "[web]\n   write list = @cynthology-admin\n")
    put(root, "/etc/sudoers.d/cynthology-repl", "cynrepl ALL=(root) NOPASSWD: /usr/lib/cynthology/repl-receive\n", 0o440)
    put(root, "/etc/group", "cynthology-admin:x:1001:alice\n")                           # (groupmod's, not ours)
    put(root, "/etc/libvirt/qemu/vm1.xml", '<cyn:vm xmlns:cyn="https://cynthology.org/vm"/> /var/lib/cynthology/x')
    put(root, "/var/lib/cynrepl/.ssh/authorized_keys", 'command="sudo /usr/lib/cynthology/repl-receive" ssh-ed25519 AAAA\n')
    put(root, "/var/log/cynthology-install.log", "log")
    put(root, "/run/cynthology/foreign/marker", "")
    put(root, "/usr/lib/cynthology/node/22/bin/node", "runtime downloaded for a package")
    put(root, "/etc/nginx/sites-available/cynthology-foo.conf", "server {}")
    os.makedirs(root / "etc/nginx/sites-enabled", exist_ok=True)
    os.symlink("../sites-available/cynthology-foo.conf", root / "etc/nginx/sites-enabled/cynthology-foo.conf")


def test_forward_and_back(tmp_path):
    root = tmp_path
    old_system(root)
    run(root, "before", REPO)
    # state moved, with a link at the old place
    assert (root / "var/lib/cairnstone/shares.json").read_text() == '[{"name": "web", "write_users": ["@cairnstone-admin"]}]'
    assert os.readlink(root / "var/lib/cynthology") == "/var/lib/cairnstone"
    assert (root / "var/lib/cairnstone/thumbs/x.json").read_text() == '"cynthology-admin"'
    assert (root / "var/lib/cairnstone-rollback/p1/meta.json").exists()
    assert (root / "etc/cairnstone/tls/cert.pem").read_text() == "CERT"
    assert (root / "etc/cairnstone-release").read_text() == "1.21.66\n" and os.path.islink(root / "etc/cynthology-release")
    # units renamed, their enabled links with them, contents rewritten
    ui = (root / "etc/systemd/system/cairnstone-ui.service").read_text()
    assert "-m cairnstone.serve" in ui and "/opt/cairnstone/backend" in ui
    assert not (root / "etc/systemd/system/cynthology-ui.service").exists()
    w = root / "etc/systemd/system/timers.target.wants/cairnstone-backup.timer"
    assert os.readlink(w) == "/etc/systemd/system/cairnstone-backup.timer"
    assert not os.path.lexists(root / "etc/systemd/system/timers.target.wants/cynthology-backup.timer")
    assert (root / "etc/systemd/system/smbd.service.d/cairnstone-volumes.conf").read_text() == "[Unit]\nAfter=cairnstone-volumes.service\n"
    task = (root / "etc/systemd/system/cyn-task-3.service").read_text()
    assert "-m cairnstone.tasks" in task and "CYN_STATE=/var/lib/cairnstone" in task
    # names other systems know stay
    site = (root / "etc/nginx/sites-enabled/cairnstone-web.conf").read_text()
    assert "/etc/letsencrypt/live/cynthology/" in site and "location /cynthology/" in site and "/usr/lib/cairnstone/x" in site
    assert "cynthology.org/vm" in (root / "etc/libvirt/qemu/vm1.xml").read_text()
    assert (root / "etc/group").read_text() == "cynthology-admin:x:1001:alice\n"
    assert "@cairnstone-admin" in (root / "etc/samba/cyn-shares.conf").read_text()
    s = root / "etc/sudoers.d/cairnstone-repl"
    assert "/usr/lib/cairnstone/repl-receive" in s.read_text() and (os.stat(s).st_mode & 0o777) == 0o440
    assert "/usr/lib/cairnstone/repl-receive" in (root / "var/lib/cynrepl/.ssh/authorized_keys").read_text()
    assert (root / "var/log/cairnstone-install.log").exists()
    assert os.readlink(root / "run/cairnstone") == "/run/cynthology"

    # the new release's files arrive (install.sh), then: old program folders become links, old command names stay
    put(root, "/opt/cairnstone/backend/cairnstone/main.py", "new")
    put(root, "/usr/lib/cairnstone/rollback", "new")
    put(root, "/usr/local/sbin/cairnstone", "new")
    run(root, "after")
    assert os.readlink(root / "opt/cynthology") == "/opt/cairnstone"
    assert os.readlink(root / "usr/lib/cynthology") == "/usr/lib/cairnstone"
    assert os.readlink(root / "usr/local/sbin/cynthology") == "cairnstone"
    assert (root / "usr/lib/cairnstone/node/22/bin/node").exists()           # (kept: the new release doesn't bring it)
    assert (root / "var/lib/cairnstone/.renamed").exists()
    link = root / "etc/nginx/sites-enabled/cairnstone-foo.conf"
    assert os.readlink(link) == "../sites-available/cairnstone-foo.conf" and link.exists()
    run(root, "after")                                                               # (twice is fine)

    # and back, for an older release
    run(root, "back", "/nonexistent")
    assert (root / "var/lib/cynthology/shares.json").read_text() == '[{"name": "web", "write_users": ["@cynthology-admin"]}]'
    assert not os.path.lexists(root / "var/lib/cairnstone")
    assert (root / "etc/cynthology-release").read_text() == "1.21.66\n"
    assert (root / "opt/cynthology/backend/cairnstone/main.py").exists() and not os.path.lexists(root / "opt/cairnstone")
    assert not os.path.lexists(root / "usr/local/sbin/cynthology")
    assert not os.path.lexists(root / "run/cairnstone")
    assert (root / "usr/lib/cynthology/node/22/bin/node").exists()
    assert not (root / "var/lib/cynthology/.renamed").exists()
    ui = (root / "etc/systemd/system/cynthology-ui.service").read_text()
    assert "/opt/cynthology/backend" in ui
    assert os.readlink(root / "etc/systemd/system/timers.target.wants/cynthology-backup.timer") == "/etc/systemd/system/cynthology-backup.timer"
    assert "@cynthology-admin" in (root / "etc/samba/cyn-shares.conf").read_text()


def test_nothing_to_do_on_a_new_install(tmp_path):
    put(tmp_path, "/etc/systemd/system/cairnstone-ui.service", "x")
    run(tmp_path, "before", REPO)
    assert sorted(os.listdir(tmp_path / "etc/systemd/system")) == ["cairnstone-ui.service"]
