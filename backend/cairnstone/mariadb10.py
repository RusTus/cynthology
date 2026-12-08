"""Stand-in for Synology's "MariaDB10" package (needed by ownCloud, Nextcloud, WordPress, ... from the
package sources): Debian's MariaDB, set up the way those packages expect it.

  port 3307 on 127.0.0.1 (Synology's MariaDB 10 port - 3306 stays free for a MariaDB container)
  socket /run/mysqld/mysqld10.sock, clients at /usr/local/mariadb10/bin/{mysql,mysqldump,mysqladmin}
  root password: generated once and kept here (root-only); packages' install questions that ask for
  "the MariaDB root password" get it filled in. Root can also still sign in over the socket as the
  system root user (unix_socket), so nothing is lost if the file is.
"""
import json
import os
import re
import secrets
import subprocess

from fastapi import HTTPException

from .util import DEV, STATE_DIR, write_atomic

STATE = os.path.join(STATE_DIR, "mariadb10.json")
PORT = 3307
SOCKET = "/run/mysqld/mysqld10.sock"
CNF = "/etc/mysql/mariadb.conf.d/90-cairnstone-mariadb10.cnf"
LINKS = {"usr/local/mariadb10/bin/mysql": "/usr/bin/mariadb", "usr/local/mariadb10/bin/mysqldump": "/usr/bin/mariadb-dump",
         "usr/local/mariadb10/bin/mysqladmin": "/usr/bin/mariadb-admin"}
ROOT_KEY_RE = re.compile(r"(mysql|maria|db)[a-z_]*root|root[a-z_]*(mysql|maria)", re.I)


def root_password() -> str:
    try:
        pw = json.load(open(STATE))["root_password"]
        if re.fullmatch(r"[A-Za-z0-9]{16,64}", pw):
            return pw
    except (OSError, ValueError, KeyError, TypeError):
        pass
    pw = secrets.token_urlsafe(24).replace("-", "x").replace("_", "y")
    fd = os.open(STATE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump({"root_password": pw}, f)
    return pw


def setup() -> None:
    """Install and configure (idempotent)."""
    if DEV:
        return
    os.makedirs(os.path.dirname(CNF), exist_ok=True)
    with open(CNF, "w") as f:                    # (before the package: its first start already uses these)
        f.write("# Managed by Cairnstone: Synology-compatible MariaDB 10 for packages (see mariadb10.py)\n"
                f"[mysqld]\nport = {PORT}\nbind-address = 127.0.0.1\nsocket = {SOCKET}\n\n"
                f"[client]\nport = {PORT}\nsocket = {SOCKET}\n")
    env = {**os.environ, "DEBIAN_FRONTEND": "noninteractive"}
    pol = "/usr/sbin/policy-rc.d"
    made = not os.path.exists(pol)
    if made:                                     # (don't let the package start it on 3306 meanwhile)
        write_atomic(pol, "#!/bin/sh\nexit 101\n")
        os.chmod(pol, 0o755)
    try:
        r = subprocess.run(["apt-get", "install", "-y", "-q", "--no-install-recommends", "mariadb-server", "mariadb-client"],
                           capture_output=True, text=True, env=env, timeout=1800)
    finally:
        if made:
            os.remove(pol)
    if r.returncode != 0:
        raise HTTPException(500, "couldn't install MariaDB: " + (r.stderr or r.stdout).strip()[-300:])
    subprocess.run(["systemctl", "enable", "mariadb"], capture_output=True)
    r = subprocess.run(["systemctl", "restart", "mariadb"], capture_output=True, text=True)
    if r.returncode != 0:
        raise HTTPException(500, "MariaDB didn't start: " + subprocess.run(["journalctl", "-u", "mariadb", "-n", "8", "--no-pager"],
                                                                        capture_output=True, text=True).stdout[-400:])
    for link, target in LINKS.items():
        path = "/" + link
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if not os.path.lexists(path) and os.path.exists(target):
            os.symlink(target, path)
    from .pkgweb import php_mariadb_defaults
    php_mariadb_defaults()
    pw = root_password()
    # root keeps socket sign-in for the system's root user, and gets the password for packages
    sql = f"ALTER USER 'root'@'localhost' IDENTIFIED VIA unix_socket OR mysql_native_password USING PASSWORD('{pw}'); FLUSH PRIVILEGES;"
    # (the SQL and the password go in through stdin / the environment: command lines are visible to every account)
    r = subprocess.run(["mariadb", "--protocol=socket", "-S", SOCKET, "-u", "root"], input=sql, capture_output=True, text=True)
    if r.returncode != 0:
        r = subprocess.run(["mariadb", "-S", SOCKET, "-u", "root"], input="SELECT 1", capture_output=True, text=True,
                           env={**os.environ, "MYSQL_PWD": pw})
        if r.returncode != 0:
            raise HTTPException(500, "couldn't set the MariaDB root password: " + r.stderr.strip()[-200:])


def fill_wizard(wizard: dict) -> dict:
    """Answer 'MariaDB root password' questions (any key like wizard_mysql_password_root)."""
    pw = root_password()
    # (SynoCommunity packages read wizard_mysql_password_root - also when their wizard didn't show it)
    return {**wizard, "wizard_mysql_password_root": pw,
            **{k: pw for k in list(wizard) if ROOT_KEY_RE.search(k) and "password" in k.lower()}}


def prefill(wizard_steps: list) -> list:
    """The same for the wizard shown in the browser (as the field's default)."""
    pw = root_password()
    for step in wizard_steps or []:
        for item in (step.get("items", []) if isinstance(step, dict) else []):
            for sub in (item.get("subitems", []) if isinstance(item, dict) else []):
                if isinstance(sub, dict) and ROOT_KEY_RE.search(str(sub.get("key", ""))) and "password" in str(sub.get("key", "")).lower():
                    sub["defaultValue"] = pw
                    sub["desc"] = "Filled in by Cairnstone (its MariaDB 10)"
    return wizard_steps


def info() -> dict:
    running = DEV or subprocess.run(["systemctl", "is-active", "mariadb"], capture_output=True, text=True).stdout.strip() == "active"
    return {"port": PORT, "socket": SOCKET, "user": "root", "password": root_password(), "running": running,
            "note": "Use these in Adminer or phpMyAdmin (server 127.0.0.1:3307). Your MariaDB container, if any, is separate (port 3306)."}


# ---------- conf/resource "mariadb10-db" (DSM's resource worker: a package's database and user) ----------

NAME_OK = re.compile(r"[A-Za-z0-9_]{1,64}")
HOST_OK = re.compile(r"[A-Za-z0-9_.%-]{1,64}")


def _fill(v, wizard: dict) -> str:
    return re.sub(r"\{\{(\w+)\}\}", lambda m: str(wizard.get(m.group(1), "")), str(v if v is not None else ""))


def _on(v, wizard: dict) -> bool:
    return _fill(v, wizard).strip().lower() in ("true", "1", "yes", "on")


def _quote(s: str) -> str:
    return "'" + s.replace("\\", "\\\\").replace("'", "\\'") + "'"


def resource_sql(res: dict, wizard: dict, phase: str) -> list[str]:
    """The SQL for a package's mariadb10-db resource (pure; unit tested). phase: install | upgrade | uninstall.
    An upgrade only adds what's missing - it never changes an existing user's password (the update's
    questions may not even ask for it)."""
    out = []
    db = res.get("create-db") or {}
    grant = res.get("grant-user") or {}
    db_name = _fill(db.get("db-name") or grant.get("db-name", ""), wizard)
    user = _fill(grant.get("user-name", ""), wizard)
    host = _fill(grant.get("host", "localhost"), wizard) or "localhost"
    for v, rx, what in ((db_name, NAME_OK, "database"), (user, NAME_OK, "user"), (host, HOST_OK, "host")):
        if v and not rx.fullmatch(v):
            raise ValueError(f"the package asks for an unusual {what} name {v!r}")
    if phase in ("install", "upgrade"):
        if db and db_name and _on(db.get("flag", "true"), wizard):
            if db.get("db-collision") == "replace":
                out.append(f"DROP DATABASE IF EXISTS `{db_name}`")
            out.append(f"CREATE DATABASE IF NOT EXISTS `{db_name}`")
        if grant and user and _on(grant.get("flag", "true"), wizard):
            pw = _fill(grant.get("user-pw", ""), wizard)
            if pw:
                out.append(f"CREATE USER IF NOT EXISTS {_quote(user)}@{_quote(host)} IDENTIFIED BY {_quote(pw)}")
                if phase == "install":
                    out.append(f"ALTER USER {_quote(user)}@{_quote(host)} IDENTIFIED BY {_quote(pw)}")
            if db_name and (pw or phase == "upgrade"):
                out.append(f"GRANT ALL PRIVILEGES ON `{db_name}`.* TO {_quote(user)}@{_quote(host)}")
            out.append("FLUSH PRIVILEGES")
    else:
        if res.get("drop-user-uninst") and user:
            out.append(f"DROP USER IF EXISTS {_quote(user)}@{_quote(host)}")
        if res.get("drop-db-uninst") and db_name:
            out.append(f"DROP DATABASE IF EXISTS `{db_name}`")
    return out


def apply_resource(base: str, wizard: dict, phase: str) -> None:
    """Create (install/upgrade) or drop (uninstall without keeping data) what a package's conf/resource
    'mariadb10-db' asks for - on a Synology the system's resource worker does this, not the package."""
    try:
        res = json.load(open(os.path.join(base, "conf", "resource"))).get("mariadb10-db")
    except (OSError, ValueError):
        return
    if not res or DEV:
        return
    try:
        sql = resource_sql(res, wizard, phase)
    except ValueError as e:
        raise HTTPException(400, str(e))
    if not sql:
        return
    r = subprocess.run(["mariadb", "--protocol=socket", "-S", SOCKET, "-u", "root"], input=";\n".join(sql) + ";\n",
                       capture_output=True, text=True)
    if r.returncode != 0:
        raise HTTPException(500, "couldn't set up the package's database: " + r.stderr.strip()[-300:])
