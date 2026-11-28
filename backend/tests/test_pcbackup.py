"""Active Backup setup scripts: valid, carry the right credentials and checks, quote safely."""
import subprocess

import pytest

from cynthology.pcbackup import DEFAULT_PATHS, render_script

AGENT = {"version": "0.20.0", "files": {p: {"sha256": c * 64} for p, c in
                                        (("windows-amd64", "a"), ("darwin-arm64", "b"), ("darwin-amd64", "c"), ("linux-amd64", "d"), ("linux-arm64", "e"))}}
DEV = {"name": "anna-pc", "rest_password": "rest'pw", "repo_password": "repo'pw$x", "time": "12:30"}
PEM = "-----BEGIN CERTIFICATE-----\nMIIB\n-----END CERTIFICATE-----"


@pytest.mark.parametrize("os_", ["mac", "linux"])
def test_unix_scripts_are_valid_shell(os_, tmp_path):
    s = render_script(os_, {**DEV, "paths": DEFAULT_PATHS[os_]}, "192.168.1.10", 6281, PEM, AGENT)
    f = tmp_path / "s.sh"
    f.write_text(s)
    assert subprocess.run(["sh", "-n", str(f)]).returncode == 0
    assert "--cacert" in s and "BEGIN CERTIFICATE" in s and ("d" * 64) in s and ("b" * 64) in s
    assert "'repo'\\''pw$x'" in s                       # (single-quoted, so $x isn't expanded)
    assert "http://192.168.1.10:5000/api/pcbackup/agent/" in s
    assert "rest:https://pc-anna-pc:rest" in s


def test_windows_script():
    s = render_script("windows", {**DEV, "paths": ["C:\\Users", "D:\\Work"]}, "nas.local", 6281, PEM, AGENT)
    assert "--use-fs-snapshot" in s and "Register-ScheduledTask" in s and "NT AUTHORITY\\SYSTEM" in s and "ServiceAccount" in s
    assert ("A" * 64) in s                              # (hash compared upper-case, as Get-FileHash prints it)
    assert "'repo''pw$x'" in s and "'C:\\Users' 'D:\\Work'" in s
    assert "\r\n" in s


def test_trusted_certificate_isnt_pinned():
    s = render_script("linux", {**DEV, "paths": ["/home"]}, "nas.example.com", 6281, "", AGENT)
    assert "--cacert" not in s and "nas.pem" not in s
