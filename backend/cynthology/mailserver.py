"""Mail Server (main menu > Mail Server): email for the NAS's users on your own domain.

Debian's packages, configured here - nothing of Synology's:
  Postfix   receives mail for the domain (port 25) and sends what users write (submission 587 / 465 with their NAS
            password), directly or through a relay ("smarthost" - many home connections can't send on port 25)
  Dovecot   keeps each person's mailbox (Maildir under <volume>/@mail/<user>, a Btrfs subvolume: snapshots work)
            and serves it over IMAP (993, or 143 with STARTTLS); filters (Sieve, port 4190)
  OpenDKIM  signs outgoing mail (DKIM) - the DNS helper shows the record to publish
  SOGo      webmail, calendars and contacts (CalDAV/CardDAV) and ActiveSync for phones, at https://<nas>/SOGo through
            Web Station's nginx (memcached and a MariaDB database of its own)

Who has a mailbox: the NAS's local users (all, or the ones chosen) as <user>@<domain>, plus aliases. Their mail
password is their NAS password: Dovecot and Postfix check it through PAM like every other sign-in; SOGo (which can't
use PAM) gets the account's password hash from /etc/shadow, kept in step whenever a password changes.
State: <state>/mail/config.json (root only, relay password included).
"""
import grp
import json
import os
import pwd
import re
import secrets
import shutil
import subprocess
import time

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field

from .auth import current_user, require_admin
from .util import DEV, STATE_DIR, run, write_atomic

router = APIRouter(prefix="/api/mail", tags=["mail"])
DIR = os.path.join(STATE_DIR, "mail")
CFG = os.path.join(DIR, "config.json")
ROOT = os.path.join(STATE_DIR, "root") if DEV else "/"
PACKAGES = ["postfix", "dovecot-imapd", "dovecot-lmtpd", "dovecot-sieve", "dovecot-managesieved", "sogo", "sogo-activesync",
            "memcached", "opendkim", "opendkim-tools", "mariadb-server", "rspamd", "redis-server"]
VIRUS_PACKAGES = ["clamav-daemon", "clamav-freshclam"]
SPAM_LEVELS = {"relaxed": (8, 6, 20), "normal": (6, 4, 15), "strict": (4.5, 3, 10)}   # (to Junk, greylist, refuse)
TLS_CERT, TLS_KEY = "/etc/cynthology/tls/cert.pem", "/etc/cynthology/tls/key.pem"
SOGO_PORT = 20000
LOCAL_SUBMIT = 10587                 # (SOGo sends here: localhost only, the person's own password)
DKIM_SELECTOR = "cyn"
DOMAIN_RE = re.compile(r"(?=.{1,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}")
LOCAL_RE = re.compile(r"[a-z0-9][a-z0-9._+-]{0,63}")
# The mail server's own Redis (on a socket, not port 6379 - that may be taken by a Redis package or container)
REDIS_SOCK = "/run/cyn-mail-redis/redis.sock"
REDIS_UNIT = "cyn-mail-redis"
REDIS_SERVICE = f"""[Unit]
Description=Cynthology mail server Redis (spam learning)
After=network.target

[Service]
User=redis
Group=redis
RuntimeDirectory=cyn-mail-redis
RuntimeDirectoryMode=0750
StateDirectory=cyn-mail-redis
ExecStart=/usr/bin/redis-server --port 0 --unixsocket {REDIS_SOCK} --unixsocketperm 770 --dir /var/lib/cyn-mail-redis --save 900 1 --maxmemory 256mb --maxmemory-policy volatile-ttl --supervised systemd --daemonize no
Type=notify
Restart=on-failure

[Install]
WantedBy=multi-user.target
"""
SERVICES = ["postfix", "dovecot", "opendkim", "memcached", "mariadb", "sogo"]
DEFAULTS = {"enabled": False, "domain": "", "hostname": "", "users": [], "all_users": True, "pool_id": None,
            "relay": {"host": "", "port": 587, "user": "", "password": ""}, "max_mb": 50, "aliases": {},
            "db_password": "", "webmail": True, "spam": True, "spam_level": "normal", "greylist": False, "virus": False}


def config() -> dict:
    try:
        c = json.load(open(CFG))
    except (OSError, ValueError):
        c = {}
    out = {**DEFAULTS, **{k: v for k, v in c.items() if k in DEFAULTS}}
    out["relay"] = {**DEFAULTS["relay"], **(c.get("relay") or {})}
    return out


def save(c: dict) -> None:
    os.makedirs(DIR, mode=0o700, exist_ok=True)
    tmp = CFG + ".tmp"
    with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
        json.dump(c, f, indent=1)
    os.replace(tmp, CFG)


def installed() -> bool:
    return DEV or all(os.path.exists(p) for p in ("/usr/sbin/postfix", "/usr/sbin/dovecot", "/usr/sbin/sogod", "/usr/sbin/opendkim"))


# ---------- who has a mailbox ----------

def local_users() -> list[str]:
    from .users import MIN_UID
    if DEV:
        return ["admin", "alice", "bob"]
    return sorted(p.pw_name for p in pwd.getpwall() if MIN_UID <= p.pw_uid < 60000 and LOCAL_RE.fullmatch(p.pw_name))


def mail_users(c: dict) -> list[str]:
    users = local_users()
    return users if c["all_users"] else [u for u in users if u in set(c["users"])]


def aliases(c: dict) -> dict[str, list[str]]:
    """alias (local part) -> NAS users it goes to (only users with a mailbox)."""
    have = set(mail_users(c))
    out = {}
    for a, to in (c.get("aliases") or {}).items():
        if LOCAL_RE.fullmatch(a) and a not in have:
            t = [u for u in to if u in have]
            if t:
                out[a] = t
    return out


# ---------- configuration files (pure: unit tested) ----------

def postfix_main(c: dict, mail_root: str) -> str:
    host = c["hostname"] or f"mail.{c['domain']}"
    lines = [
        "# Generated by Cynthology Mail Server. Changes here are overwritten.",
        "compatibility_level = 3.6",
        f"myhostname = {host}",
        f"mydomain = {c['domain']}",
        "myorigin = $mydomain",
        "mydestination = localhost",
        "mynetworks = 127.0.0.0/8 [::1]/128",
        "inet_interfaces = all",
        "inet_protocols = all",
        "biff = no",
        "append_dot_mydomain = no",
        "smtpd_banner = $myhostname ESMTP",
        "alias_maps = hash:/etc/aliases",
        "alias_database = hash:/etc/aliases",
        f"virtual_mailbox_domains = {c['domain']}",
        "virtual_mailbox_maps = texthash:/etc/postfix/cyn-mailboxes",
        "virtual_alias_maps = texthash:/etc/postfix/cyn-aliases",
        "virtual_transport = lmtp:unix:private/dovecot-lmtp",
        f"message_size_limit = {int(c['max_mb']) << 20}",
        "mailbox_size_limit = 0",
        "recipient_delimiter = +",
        f"smtpd_tls_cert_file = {TLS_CERT}",
        f"smtpd_tls_key_file = {TLS_KEY}",
        "smtpd_tls_security_level = may",
        "smtpd_tls_auth_only = yes",
        "smtpd_tls_mandatory_protocols = >=TLSv1.2",
        "smtpd_tls_protocols = >=TLSv1.2",
        "smtp_tls_security_level = may",
        "smtp_tls_loglevel = 1",
        "smtpd_sasl_type = dovecot",
        "smtpd_sasl_path = private/auth",
        "smtpd_sasl_auth_enable = no",
        "smtpd_helo_required = yes",
        "disable_vrfy_command = yes",
        "smtpd_sender_login_maps = texthash:/etc/postfix/cyn-senders",
        # port 25: mail for our domain only (never an open relay); authenticated sending is on 587/465
        "smtpd_relay_restrictions = permit_mynetworks, permit_sasl_authenticated, reject_unauth_destination",
        "smtpd_recipient_restrictions = reject_non_fqdn_recipient, reject_unknown_recipient_domain, "
        "permit_sasl_authenticated, reject_unauth_destination, reject_unlisted_recipient",
        "smtpd_milters = " + ("inet:127.0.0.1:11332, " if _spam(c) else "") + "inet:127.0.0.1:8891",
        "non_smtpd_milters = inet:127.0.0.1:8891",
        "milter_protocol = 6",
        "milter_mail_macros = i {mail_addr} {client_addr} {client_name} {auth_authen}",
        "milter_default_action = accept",
    ]
    r = c["relay"]
    if r.get("host"):
        lines += [f"relayhost = [{r['host']}]:{int(r.get('port') or 587)}", "smtp_tls_security_level = encrypt"]
        if r.get("user"):
            lines += ["smtp_sasl_auth_enable = yes", "smtp_sasl_password_maps = texthash:/etc/postfix/cyn-relay",
                      "smtp_sasl_security_options = noanonymous", "smtp_sasl_tls_security_options = noanonymous"]
    return "\n".join(lines) + "\n"


SUBMIT_OPTS = ["smtpd_sasl_auth_enable=yes", "smtpd_client_restrictions=permit_sasl_authenticated,reject",
               "smtpd_sender_restrictions=reject_sender_login_mismatch", "smtpd_recipient_restrictions=permit_sasl_authenticated,reject",
               "smtpd_relay_restrictions=permit_sasl_authenticated,reject", "milter_macro_daemon_name=ORIGINATING"]


def postfix_master() -> list[tuple[str, str, list[str]]]:
    """(service/type, master.cf line, -o options) of the extra listeners."""
    return [
        ("submission/inet", "submission inet n - y - - smtpd", ["syslog_name=postfix/submission", "smtpd_tls_security_level=encrypt", *SUBMIT_OPTS]),
        ("submissions/inet", "submissions inet n - y - - smtpd", ["syslog_name=postfix/submissions", "smtpd_tls_wrappermode=yes", *SUBMIT_OPTS]),
        (f"127.0.0.1:{LOCAL_SUBMIT}/inet", f"127.0.0.1:{LOCAL_SUBMIT} inet n - y - - smtpd",
         ["syslog_name=postfix/webmail", "smtpd_tls_security_level=none", "smtpd_tls_auth_only=no", *SUBMIT_OPTS]),
    ]


def maps(c: dict) -> dict[str, str]:
    """The texthash tables: mailboxes, aliases, who may send as which address."""
    users, d = mail_users(c), c["domain"]
    al = aliases(c)
    return {
        "cyn-mailboxes": "".join(f"{u}@{d} OK\n" for u in users),
        "cyn-aliases": "".join(f"{a}@{d} {', '.join(f'{u}@{d}' for u in to)}\n" for a, to in sorted(al.items()))
        + "".join(f"{a}@{d} {users[0]}@{d}\n" for a in ("postmaster", "abuse") if a not in al and users and a not in users),
        "cyn-senders": "".join(f"{u}@{d} {u}\n" for u in users)
        + "".join(f"{a}@{d} {', '.join(to)}\n" for a, to in sorted(al.items())),
    }


SIEVE_DIR = "/etc/dovecot/sieve"


def dovecot_spam(c: dict) -> tuple[str, str]:
    """(imap plugins, settings): spam goes to Junk; moving mail into / out of Junk teaches the spam filter."""
    if not _spam(c):
        return "", ""
    plugins = "  mail_plugins {\n    imap_sieve = yes\n  }\n"
    conf = f"""
# spam filter (Rspamd): marked mail goes to Junk; moving mail in or out of Junk teaches it
sieve_script spam_to_junk {{
  type = before
  path = {SIEVE_DIR}/spam-to-junk.sieve
}}
sieve_plugins {{
  sieve_imapsieve = yes
  sieve_extprograms = yes
}}
sieve_global_extensions {{
  vnd.dovecot.pipe = yes
}}
sieve_pipe_bin_dir = {SIEVE_DIR}/bin
mailbox Junk {{
  sieve_script learn_spam {{
    type = before
    cause = copy
    path = {SIEVE_DIR}/learn-spam.sieve
  }}
}}
imapsieve_from Junk {{
  sieve_script learn_ham {{
    type = before
    cause = copy
    path = {SIEVE_DIR}/learn-ham.sieve
  }}
}}
"""
    return plugins, conf


SIEVE_FILES = {
    "spam-to-junk.sieve": 'require ["fileinto"];\nif anyof (header :contains "X-Spam-Status" "Yes,", header :is "X-Spam" "Yes") {\n  fileinto "Junk";\n  stop;\n}\n',
    "learn-spam.sieve": 'require ["vnd.dovecot.pipe", "copy", "imapsieve"];\npipe :copy "rspamd-learn" ["spam"];\n',
    "learn-ham.sieve": 'require ["vnd.dovecot.pipe", "copy", "imapsieve", "environment", "variables"];\n'
                       'if environment :matches "imap.mailbox" "*" {\n  set "mailbox" "${1}";\n}\n'
                       'if string "${mailbox}" "Trash" {\n  stop;\n}\npipe :copy "rspamd-learn" ["ham"];\n',
}
LEARN_SCRIPT = "#!/bin/sh\n# (Dovecot runs this as the mail user when mail is moved into / out of Junk)\ncase \"$1\" in spam|ham) ;; *) exit 0;; esac\n" \
               "exec /usr/bin/rspamc -h 127.0.0.1:11334 \"learn_$1\"\n"


def rspamd_files(c: dict) -> dict[str, str]:
    """/etc/rspamd/local.d/* (pure)."""
    junk, grey, refuse = SPAM_LEVELS.get(c.get("spam_level") or "normal", SPAM_LEVELS["normal"])
    return {
        "worker-proxy.inc": 'milter = yes;\ntimeout = 120s;\nbind_socket = "127.0.0.1:11332";\nupstream "local" {\n  default = yes;\n  self_scan = yes;\n}\n',
        "worker-controller.inc": 'bind_socket = "127.0.0.1:11334";\n',
        "redis.conf": f'servers = "{REDIS_SOCK}";\n',
        "classifier-bayes.conf": 'backend = "redis";\nautolearn = true;\n',
        "actions.conf": f"reject = {refuse};\nadd_header = {junk};\ngreylist = {grey if c.get('greylist') else 'null'};\n",
        "greylist.conf": f"enabled = {'true' if c.get('greylist') else 'false'};\n",
        "milter_headers.conf": 'use = ["x-spamd-bar", "x-spam-level", "x-spam-status", "authentication-results"];\n'
                               'authenticated_headers = ["authentication-results"];\n',
        "dkim_signing.conf": "enabled = false;\n",          # (OpenDKIM signs)
        "arc.conf": "enabled = false;\n",
        "antivirus.conf": ('clamav {\n  action = "reject";\n  message = "This message contains a virus: ${VIRUS}";\n  scan_mime_parts = true;\n'
                           '  symbol = "CLAM_VIRUS";\n  type = "clamav";\n  servers = "/run/clamav/clamd.ctl";\n}\n') if c.get("virus") else "",
    }


def spam_installed() -> bool:
    return DEV or (os.path.exists("/usr/bin/rspamd") and os.path.exists("/usr/bin/redis-server"))


def _spam(c: dict) -> bool:
    """Spam filtering is on and its programs are there (a Mail Server installed before 1.21.3 lacks them)."""
    return bool(c.get("spam")) and spam_installed()


def virus_installed() -> bool:
    return DEV or os.path.exists("/usr/sbin/clamd")


def dovecot_conf(c: dict, mail_root: str, vmail: tuple[int, int]) -> str:
    uid, gid = vmail
    imap_plugins, spam = dovecot_spam(c)
    return f"""# Generated by Cynthology Mail Server. Changes here are overwritten.
dovecot_config_version = 2.4.1
dovecot_storage_version = 2.4.1
protocols = imap lmtp sieve
listen = *, ::
login_trusted_networks = 127.0.0.1/8 ::1
ssl = required
ssl_server_cert_file = {TLS_CERT}
ssl_server_key_file = {TLS_KEY}
ssl_min_protocol = TLSv1.2
auth_mechanisms = plain login
auth_username_format = %{{user | username | lower}}
first_valid_uid = {uid}
last_valid_uid = {uid}
mail_uid = {uid}
mail_gid = {gid}
mail_driver = maildir
mail_home = {mail_root}/%{{user | username | lower}}
mail_path = ~/Maildir
mail_inbox_path = ~/Maildir

# the NAS password (PAM); only people with a mailbox (the user list) get in
passdb pam {{
}}
userdb passwd-file {{
  passwd_file_path = /etc/dovecot/cyn-users
  fields {{
    uid = {uid}
    gid = {gid}
    home = {mail_root}/%{{user | username | lower}}
  }}
}}

namespace inbox {{
  inbox = yes
  separator = /
  mailbox Drafts {{
    special_use = \\Drafts
    auto = subscribe
  }}
  mailbox Sent {{
    special_use = \\Sent
    auto = subscribe
  }}
  mailbox Trash {{
    special_use = \\Trash
    auto = subscribe
  }}
  mailbox Junk {{
    special_use = \\Junk
    auto = subscribe
  }}
  mailbox Archive {{
    special_use = \\Archive
    auto = create
  }}
}}

service lmtp {{
  unix_listener /var/spool/postfix/private/dovecot-lmtp {{
    mode = 0600
    user = postfix
    group = postfix
  }}
}}
service auth {{
  unix_listener /var/spool/postfix/private/auth {{
    mode = 0660
    user = postfix
    group = postfix
  }}
}}
service imap-login {{
  inet_listener imap {{
    port = 143
  }}
  inet_listener imaps {{
    port = 993
  }}
}}
protocol lmtp {{
  mail_plugins {{
    sieve = yes
  }}
}}
protocol imap {{
  mail_max_userip_connections = 50
{imap_plugins}}}
{spam}"""


def dovecot_users(c: dict, mail_root: str) -> str:
    return "".join(f"{u}:::::{mail_root}/{u}::\n" for u in mail_users(c))


def opendkim_conf(c: dict) -> str:
    return f"""# Generated by Cynthology Mail Server. Changes here are overwritten.
Syslog yes
UMask 007
Mode sv
Canonicalization relaxed/simple
Domain {c['domain']}
Selector {DKIM_SELECTOR}
KeyFile /etc/opendkim/keys/{c['domain']}/{DKIM_SELECTOR}.private
Socket inet:8891@127.0.0.1
PidFile /run/opendkim/opendkim.pid
OversignHeaders From
TrustAnchorFile /usr/share/dns/root.key
UserID opendkim
InternalHosts 127.0.0.1, ::1
"""


def db_port() -> int:
    """The port MariaDB listens on here (3306, or 3307 when the MariaDB 10 stand-in for Synology packages is set up)."""
    if DEV:
        return 3306
    r = subprocess.run(["mariadb", "--protocol=socket", "-u", "root", "-N", "-B", "-e", "SELECT @@port"], capture_output=True, text=True)
    try:
        return int(r.stdout.strip())
    except ValueError:
        return 3306


def sogo_conf(c: dict, port: int = 3306) -> str:
    db = f"mysql://sogo:{c['db_password']}@127.0.0.1:{port}/sogo"
    return f"""/* Generated by Cynthology Mail Server. Changes here are overwritten. */
{{
  SOGoProfileURL = "{db}/sogo_user_profile";
  OCSFolderInfoURL = "{db}/sogo_folder_info";
  OCSSessionsFolderURL = "{db}/sogo_sessions_folder";
  OCSEMailAlarmsFolderURL = "{db}/sogo_alarms_folder";
  OCSStoreURL = "{db}/sogo_store";
  OCSAclURL = "{db}/sogo_acl";
  OCSCacheFolderURL = "{db}/sogo_cache_folder";
  SOGoUserSources = (
    {{
      type = sql;
      id = nas;
      viewURL = "{db}/sogo_users";
      canAuthenticate = YES;
      isAddressBook = YES;
      displayName = "NAS users";
      userPasswordAlgorithm = crypt;
    }}
  );
  SOGoMailDomain = "{c['domain']}";
  SOGoIMAPServer = "imap://127.0.0.1:143/?tls=NO";
  SOGoSMTPServer = "smtp://127.0.0.1:{LOCAL_SUBMIT}";
  SOGoSMTPAuthenticationType = PLAIN;
  SOGoSieveServer = "sieve://127.0.0.1:4190/?tls=NO";
  SOGoMailingMechanism = smtp;
  SOGoDraftsFolderName = Drafts;
  SOGoSentFolderName = Sent;
  SOGoTrashFolderName = Trash;
  SOGoJunkFolderName = Junk;
  SOGoMemcachedHost = "127.0.0.1";
  SOGoEnableEMailAlarms = YES;
  SOGoTimeZone = "{_timezone()}";
  SOGoLanguage = English;
  SOGoPageTitle = "Mail";
  SOGoVacationEnabled = YES;
  SOGoForwardEnabled = YES;
  SOGoSieveScriptsEnabled = YES;
  SOGoMailAuxiliaryUserAccountsEnabled = NO;
  SOGoPasswordChangeEnabled = NO;
  SOGoMaximumFailedLoginCount = 10;
  SOGoMaximumFailedLoginInterval = 600;
  SOGoFailedLoginBlockInterval = 600;
  WOPort = "127.0.0.1:{SOGO_PORT}";
  WOWorkersCount = 4;
  SOGoMaximumPingInterval = 3540;
  SOGoMaximumSyncInterval = 3540;
  SOGoInternalSyncInterval = 30;
  WOWatchDogRequestTimeout = 60;
  SxVMemLimit = 512;
  NGImap4ConnectionStringSeparator = "/";
}}
"""


def _timezone() -> str:
    try:
        return os.path.realpath("/etc/localtime").split("zoneinfo/", 1)[1]
    except (IndexError, OSError):
        return "UTC"


def nginx_lines() -> list[str]:
    """Locations for Web Station's default HTTPS server (webmail, phones, calendar/contacts apps)."""
    c = config()
    if not (c["enabled"] and c["webmail"] and installed()):
        return []
    be = f"http://127.0.0.1:{SOGO_PORT}"
    hdr = ("proxy_set_header Host $host; proxy_set_header x-webobjects-server-protocol HTTP/1.0; "
           "proxy_set_header x-webobjects-remote-host $remote_addr; proxy_set_header x-webobjects-server-port $server_port; "
           "proxy_set_header x-webobjects-server-name $host; proxy_set_header x-webobjects-server-url $scheme://$host; "
           "proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;")
    import glob
    res = next(iter(sorted(glob.glob("/usr/lib/*/GNUstep/SOGo/WebServerResources") + glob.glob("/usr/lib/GNUstep/SOGo/WebServerResources"))),
               "/usr/lib/x86_64-linux-gnu/GNUstep/SOGo/WebServerResources") + "/"
    return [
        "    # Mail Server: webmail, calendars, contacts (SOGo)",
        f"    location ^~ /SOGo.woa/WebServerResources/ {{ alias {res}; expires 7d; }}",
        f"    location ^~ /SOGo/WebServerResources/ {{ alias {res}; expires 7d; }}",
        f"    location ^~ /SOGo {{ proxy_pass {be}; {hdr} client_max_body_size {int(c['max_mb'])}m; proxy_read_timeout 600s; proxy_buffering off; }}",
        f"    location ^~ /Microsoft-Server-ActiveSync {{ proxy_pass {be}/SOGo/Microsoft-Server-ActiveSync; {hdr} "
        f"client_max_body_size {int(c['max_mb'])}m; proxy_read_timeout 3660s; proxy_buffering off; }}",
        "    location = /.well-known/caldav { return 301 /SOGo/dav; }",
        "    location = /.well-known/carddav { return 301 /SOGo/dav; }",
        "    location = /mail { return 301 /SOGo/; }",
    ]


# ---------- applying ----------

def vmail() -> tuple[int, int]:
    if DEV:
        return 5000, 5000
    try:
        p = pwd.getpwnam("vmail")
    except KeyError:
        run(["useradd", "--system", "--home-dir", "/nonexistent", "--no-create-home", "--shell", "/usr/sbin/nologin", "vmail"])
        p = pwd.getpwnam("vmail")
    return p.pw_uid, p.pw_gid


def mail_root(c: dict) -> str:
    from .storage import load_pools
    pool = next((p for p in load_pools() if p["id"] == c["pool_id"]), None)
    if not pool:
        raise HTTPException(400, "choose the volume for the mailboxes")
    return os.path.join(ROOT, pool["mount"].lstrip("/"), "@mail")


def _ensure_mail_root(path: str, ids: tuple[int, int]) -> None:
    if DEV:
        os.makedirs(path, exist_ok=True)
        return
    if os.path.islink(path):
        raise HTTPException(409, f"{path} is a link - refusing to use it")
    if not os.path.isdir(path):
        fs = subprocess.run(["stat", "-f", "-c", "%T", os.path.dirname(path)], capture_output=True, text=True).stdout.strip()
        if fs == "btrfs":
            run(["btrfs", "subvolume", "create", path])
        else:
            os.mkdir(path)
    os.chown(path, *ids)
    os.chmod(path, 0o700)


def _w(path: str, text: str, mode: int = 0o644, owner: tuple[int, int] | None = None) -> None:
    full = os.path.join(ROOT, path.lstrip("/"))
    os.makedirs(os.path.dirname(full), exist_ok=True)
    write_atomic(full, text)
    if not DEV:
        os.chmod(full, mode)
        if owner:
            os.chown(full, *owner)


def _sql(statements: str) -> None:
    if DEV:
        return
    run(["mariadb", "--protocol=socket", "-u", "root"], input=statements)


def _sql_str(s: str) -> str:
    return "'" + s.replace("\\", "\\\\").replace("'", "''") + "'"


def setup_db(c: dict) -> None:
    _sql(f"""CREATE DATABASE IF NOT EXISTS sogo CHARACTER SET utf8mb4;
CREATE USER IF NOT EXISTS 'sogo'@'localhost' IDENTIFIED BY {_sql_str(c['db_password'])};
CREATE USER IF NOT EXISTS 'sogo'@'127.0.0.1' IDENTIFIED BY {_sql_str(c['db_password'])};
ALTER USER 'sogo'@'localhost' IDENTIFIED BY {_sql_str(c['db_password'])};
ALTER USER 'sogo'@'127.0.0.1' IDENTIFIED BY {_sql_str(c['db_password'])};
GRANT ALL PRIVILEGES ON sogo.* TO 'sogo'@'localhost';
GRANT ALL PRIVILEGES ON sogo.* TO 'sogo'@'127.0.0.1';
CREATE TABLE IF NOT EXISTS sogo.sogo_users (c_uid VARCHAR(128) PRIMARY KEY, c_name VARCHAR(128) NOT NULL,
  c_password VARCHAR(512) NOT NULL, c_cn VARCHAR(256), mail VARCHAR(320));
FLUSH PRIVILEGES;
""")


def sync_users(c: dict | None = None) -> int:
    """SOGo's user table from the NAS accounts with a mailbox: name, full name, address and the password hash
    (/etc/shadow) - so webmail takes the NAS password. Run whenever a password or the user list changes."""
    c = c or config()
    if DEV or not (c["enabled"] and installed() and c["domain"]):
        return 0
    hashes = {}
    try:
        for ln in open("/etc/shadow"):
            parts = ln.rstrip("\n").split(":")
            if len(parts) > 1:
                hashes[parts[0]] = parts[1]
    except OSError:
        return 0
    rows = []
    for u in mail_users(c):
        h = hashes.get(u, "")
        if not h.startswith("$"):
            continue                                   # (locked or no password: no webmail)
        try:
            cn = pwd.getpwnam(u).pw_gecos.split(",")[0] or u
        except KeyError:
            continue
        rows.append(f"({_sql_str(u)}, {_sql_str(u)}, {_sql_str(h)}, {_sql_str(cn)}, {_sql_str(f'{u}@' + c['domain'])})")
    _sql("START TRANSACTION;\nDELETE FROM sogo.sogo_users;\n"
         + (f"INSERT INTO sogo.sogo_users (c_uid, c_name, c_password, c_cn, mail) VALUES {', '.join(rows)};\n" if rows else "")
         + "COMMIT;\n")
    return len(rows)


def dkim_key(c: dict) -> str:
    """The DKIM key for the domain (made once). -> the public part for DNS."""
    d = c["domain"]
    kdir = os.path.join(ROOT, "etc/opendkim/keys", d)
    priv = os.path.join(kdir, f"{DKIM_SELECTOR}.private")
    txt = os.path.join(kdir, f"{DKIM_SELECTOR}.txt")
    if not DEV and not os.path.exists(priv):
        os.makedirs(kdir, mode=0o750, exist_ok=True)
        run(["opendkim-genkey", "-b", "2048", "-d", d, "-s", DKIM_SELECTOR, "-D", kdir])
        run(["chown", "-R", "opendkim:opendkim", os.path.join(ROOT, "etc/opendkim/keys")])
        os.chmod(priv, 0o600)
    try:
        raw = open(txt).read()
    except OSError:
        return ""
    return "".join(re.findall(r'"([^"]*)"', raw))


def apply(c: dict | None = None) -> None:
    c = c or config()
    if not c["domain"]:
        raise HTTPException(400, "enter the mail domain first")
    ids = vmail()
    root = mail_root(c)
    _ensure_mail_root(root, ids)
    if not c["db_password"]:
        c["db_password"] = secrets.token_urlsafe(24)
        save(c)
    _w("/etc/postfix/main.cf", postfix_main(c, root))
    for name, text in maps(c).items():
        _w(f"/etc/postfix/{name}", text)
    r = c["relay"]
    _w("/etc/postfix/cyn-relay", f"[{r['host']}]:{int(r.get('port') or 587)} {r['user']}:{r['password']}\n" if r.get("host") and r.get("user") else "", 0o600)
    _w("/etc/dovecot/dovecot.conf", dovecot_conf(c, root, ids))
    _w("/etc/dovecot/cyn-users", dovecot_users(c, root), 0o640, (0, grp.getgrnam("dovecot").gr_gid) if not DEV else None)
    _w("/etc/opendkim.conf", opendkim_conf(c))
    for name, text in rspamd_files(c).items():
        _w(f"/etc/rspamd/local.d/{name}", text)
    for name, text in SIEVE_FILES.items():
        _w(f"{SIEVE_DIR}/{name}", text)
    _w(f"{SIEVE_DIR}/bin/rspamd-learn", LEARN_SCRIPT, 0o755)
    _w("/etc/sogo/sogo.conf", sogo_conf(c, db_port()), 0o640, (0, grp.getgrnam("sogo").gr_gid) if not DEV else None)
    if DEV:
        return
    for svc, line, opts in postfix_master():
        run(["postconf", "-M", f"{svc}={line}"])
        for o in opts:
            run(["postconf", "-P", f"{svc}/{o}"])
    dkim_key(c)
    setup_db(c)
    for name in SIEVE_FILES:                       # (compiled here: the mail user can't write in /etc)
        t = subprocess.run(["sievec", f"{SIEVE_DIR}/{name}"], capture_output=True, text=True)
        if t.returncode != 0:
            raise HTTPException(400, f"the {name} filter didn't compile: " + (t.stderr or t.stdout).strip()[-300:])
    if c.get("virus") and not virus_installed():
        raise HTTPException(400, "virus scanning needs ClamAV - install it first (Spam & viruses)")
    t = subprocess.run(["postfix", "check"], capture_output=True, text=True)
    if t.returncode != 0:
        raise HTTPException(400, "Postfix rejected the settings: " + (t.stderr or t.stdout).strip()[-300:])
    t = subprocess.run(["doveconf", "-n"], capture_output=True, text=True)
    if t.returncode != 0:
        raise HTTPException(400, "Dovecot rejected the settings: " + (t.stderr or t.stdout).strip()[-300:])
    # (a busy boot - everything starting at once - must not leave mail down: more time to start, and another try)
    for svc in ("postfix", "dovecot", "sogo", "opendkim"):
        _w(f"/etc/systemd/system/{svc}.service.d/cynthology.conf",
           "[Service]\nTimeoutStartSec=5min\nRestart=on-failure\nRestartSec=15s\n\n[Unit]\nStartLimitIntervalSec=0\n")
    run(["systemctl", "daemon-reload"], check=False)
    if _spam(c):
        _w(f"/etc/systemd/system/{REDIS_UNIT}.service", REDIS_SERVICE)
        run(["usermod", "-aG", "redis", "_rspamd"], check=False)
    for svc in SERVICES + ([REDIS_UNIT, "rspamd"] if _spam(c) else []) + (["clamav-daemon", "clamav-freshclam"] if c.get("virus") else []):
        run(["systemctl", "enable", svc], check=False)
        run(["systemctl", "restart", svc], check=False)
    if not _spam(c):
        run(["systemctl", "disable", "--now", "rspamd", REDIS_UNIT], check=False)
    if not c.get("virus") and virus_installed():
        run(["systemctl", "disable", "--now", "clamav-daemon"], check=False)
    sync_users(c)
    _web(True)


def _web(on: bool) -> None:
    """Webmail through Web Station's nginx (installed / set up if needed)."""
    from . import webstation
    if DEV:
        return
    if on and not webstation.installed():
        webstation.install_now()
    if webstation.installed():
        try:
            webstation.apply(webstation.load())
        except HTTPException:
            pass


def stop() -> None:
    if DEV:
        return
    for svc in ("sogo", "opendkim", "dovecot", "postfix"):
        run(["systemctl", "disable", "--now", svc], check=False)
    _web(False)


# ---------- DNS ----------

def dns_records(c: dict) -> list[dict]:
    if not c["domain"]:
        return []
    d, host = c["domain"], c["hostname"] or f"mail.{c['domain']}"
    try:
        from .ddns import public_ip
        ip = "" if DEV else public_ip()
    except Exception:  # noqa: BLE001
        ip = ""
    dk = dkim_key(c) if installed() else ""
    out = [{"type": "A", "name": host, "value": ip or "<this NAS's public IP address>", "why": "the mail server's address"},
           {"type": "MX", "name": d, "value": f"10 {host}", "why": "where mail for the domain is delivered"},
           {"type": "TXT", "name": d, "value": "v=spf1 mx -all" if not c["relay"].get("host") else f"v=spf1 mx include:<{c['relay']['host']}'s SPF> -all",
            "why": "which servers may send mail for the domain (SPF)"},
           {"type": "TXT", "name": f"_dmarc.{d}", "value": f"v=DMARC1; p=quarantine; rua=mailto:postmaster@{d}", "why": "what receivers do with mail that fails SPF/DKIM (DMARC)"},
           {"type": "SRV", "name": f"_imaps._tcp.{d}", "value": f"0 1 993 {host}", "why": "mail apps find the IMAP server"},
           {"type": "SRV", "name": f"_submissions._tcp.{d}", "value": f"0 1 465 {host}", "why": "mail apps find the sending server"},
           {"type": "PTR", "name": ip or "<public IP>", "value": host, "why": "reverse DNS - set at your internet provider; without it many receivers refuse your mail"}]
    if dk:
        out.insert(3, {"type": "TXT", "name": f"{DKIM_SELECTOR}._domainkey.{d}", "value": dk, "why": "the key receivers check signatures with (DKIM)"})
    return out


# ---------- API ----------

class Settings(BaseModel):
    domain: str = Field(max_length=253)
    hostname: str = Field("", max_length=253)
    all_users: bool = True
    users: list[str] = Field([], max_length=2000)
    pool_id: int | None = None
    max_mb: int = Field(50, ge=1, le=500)
    relay_host: str = Field("", max_length=253)
    relay_port: int = Field(587, ge=1, le=65535)
    relay_user: str = Field("", max_length=256)
    relay_password: str | None = Field(None, max_length=512)       # (None: keep the stored one)
    aliases: dict[str, list[str]] = Field({}, max_length=500)
    webmail: bool = True
    spam: bool = True
    spam_level: str = Field("normal", pattern="^(relaxed|normal|strict)$")
    greylist: bool = False
    virus: bool = False


def _public(c: dict) -> dict:
    r = c["relay"]
    return {**{k: v for k, v in c.items() if k not in ("relay", "db_password")},
            "relay": {"host": r["host"], "port": r["port"], "user": r["user"], "has_password": bool(r.get("password"))}}


def _active(unit: str) -> bool:
    return False if DEV else subprocess.run(["systemctl", "is-active", "--quiet", unit]).returncode == 0


@router.get("")
def overview(_=Depends(require_admin)):
    c = config()
    from .storage import load_pools
    queue = 0
    if not DEV and installed() and shutil.which("postqueue"):
        out = subprocess.run(["postqueue", "-j"], capture_output=True, text=True).stdout
        queue = len([ln for ln in out.splitlines() if ln.strip()])
    svcs = SERVICES + (["rspamd", REDIS_UNIT] if _spam(c) else []) + (["clamav-daemon"] if c.get("virus") else [])
    return {"config": _public(c), "installed": installed(), "services": {s: _active(s) for s in svcs},
            "virus_installed": virus_installed(), "spam_installed": spam_installed(), "spam_stats": spam_stats() if c.get("enabled") and _spam(c) else None,
            "users": local_users(), "mail_users": mail_users(c) if c["domain"] else [], "queue": queue,
            "pools": [{"id": p["id"], "label": p["label"], "mount": p["mount"]} for p in load_pools()]}


@router.post("/install")
def install(_=Depends(require_admin)):
    from . import containers as ct
    if DEV:
        return {"job": None}
    script = ("set -e; export DEBIAN_FRONTEND=noninteractive; "
              "echo 'postfix postfix/main_mailer_type select No configuration' | debconf-set-selections; apt-get update -q; "
              "P=/usr/sbin/policy-rc.d; if [ ! -e $P ]; then printf '#!/bin/sh\\nexit 101\\n' > $P; chmod 755 $P; trap 'rm -f $P' EXIT; fi; "
              "R=$(dpkg -s redis-server >/dev/null 2>&1 && echo y || true); "
              f"apt-get install -y -q --no-install-recommends {' '.join(PACKAGES)}; "
              # (the mail server runs its own Redis on a socket; Debian's would want port 6379)
              "[ -n \"$R\" ] || systemctl disable redis-server >/dev/null 2>&1 || true; echo 'Mail Server installed.'")
    return {"job": ct.start_job("Install Mail Server", ["sh", "-c", script])}


def spam_stats() -> dict | None:
    """What the spam filter has seen (rspamc stat)."""
    if DEV or not shutil.which("rspamc"):
        return None
    try:
        r = subprocess.run(["rspamc", "-h", "127.0.0.1:11334", "-j", "stat"], capture_output=True, text=True, timeout=10)
        d = json.loads(r.stdout)
    except (ValueError, subprocess.TimeoutExpired):
        return None
    acts = d.get("actions") or {}
    files = {x.get("symbol"): int(x.get("revision") or 0) for x in d.get("statfiles") or [] if isinstance(x, dict)}
    return {"scanned": int(d.get("scanned") or 0), "junk": int(acts.get("add header") or 0) + int(acts.get("rewrite subject") or 0),
            "refused": int(acts.get("reject") or 0), "greylisted": int(acts.get("greylist") or 0),
            "learned_spam": files.get("BAYES_SPAM", 0), "learned_ham": files.get("BAYES_HAM", 0)}


@router.post("/spam/install")
def install_spam(_=Depends(require_admin)):
    """Rspamd + Redis, for a Mail Server installed before the spam filter came along."""
    from . import containers as ct
    if DEV:
        return {"job": None}
    script = ("set -e; export DEBIAN_FRONTEND=noninteractive; apt-get update -q; "
              "R=$(dpkg -s redis-server >/dev/null 2>&1 && echo y || true); "
              "apt-get install -y -q --no-install-recommends rspamd redis-server; "
              "[ -n \"$R\" ] || systemctl disable --now redis-server >/dev/null 2>&1 || true; "
              "echo 'Spam filter installed.'")
    return {"job": ct.start_job("Install spam filter", ["sh", "-c", script])}


@router.post("/virus/install")
def install_virus(_=Depends(require_admin)):
    """ClamAV for mail (its scanner stays in memory: about 1 GB of RAM)."""
    from . import containers as ct
    if DEV:
        return {"job": None}
    script = ("set -e; export DEBIAN_FRONTEND=noninteractive; apt-get update -q; "
              f"apt-get install -y -q --no-install-recommends {' '.join(VIRUS_PACKAGES)}; "
              "systemctl enable --now clamav-freshclam; echo 'Waiting for the first virus signatures...'; "
              "for i in $(seq 1 60); do [ -e /var/lib/clamav/main.cvd ] || [ -e /var/lib/clamav/main.cld ] && break; sleep 10; done; "
              "systemctl enable --now clamav-daemon; echo 'ClamAV installed.'")
    return {"job": ct.start_job("Install ClamAV for mail", ["sh", "-c", script])}


@router.put("/settings")
def put_settings(b: Settings, _=Depends(require_admin)):
    domain = b.domain.strip().lower().rstrip(".")
    host = b.hostname.strip().lower().rstrip(".")
    if not DOMAIN_RE.fullmatch(domain):
        raise HTTPException(400, "enter the mail domain, e.g. example.com")
    if host and not DOMAIN_RE.fullmatch(host):
        raise HTTPException(400, "the mail server's name must be a full host name, e.g. mail.example.com")
    rh = b.relay_host.strip().lower()
    if rh and not DOMAIN_RE.fullmatch(rh):
        raise HTTPException(400, "the relay server must be a host name, e.g. smtp.provider.com")
    if any(ch in (b.relay_user + (b.relay_password or "")) for ch in "\n\r") or " " in b.relay_user:
        raise HTTPException(400, "the relay user or password has characters that can't be used")
    known = set(local_users())
    al = {}
    for a, to in b.aliases.items():
        a = a.strip().lower()
        if not LOCAL_RE.fullmatch(a) or a in known:
            raise HTTPException(400, f"'{a}' can't be an alias (letters, digits, . _ + -; not a user's own name)")
        if not to or any(u not in known for u in to):
            raise HTTPException(400, f"alias '{a}': choose NAS users to deliver to")
        al[a] = sorted(set(to))
    c = config()
    c.update(domain=domain, hostname=host, all_users=b.all_users, users=sorted(u for u in b.users if u in known),
             pool_id=b.pool_id, max_mb=b.max_mb, aliases=al, webmail=b.webmail, spam=b.spam, spam_level=b.spam_level,
             greylist=b.greylist, virus=b.virus)
    if b.virus and not virus_installed():
        raise HTTPException(400, "virus scanning needs ClamAV - install it first (Spam & viruses)")
    c["relay"].update(host=rh, port=b.relay_port, user=b.relay_user.strip())
    if b.relay_password is not None:
        c["relay"]["password"] = b.relay_password
    if not rh:
        c["relay"].update(user="", password="")
    save(c)
    if c["enabled"]:
        apply(c)
    return _public(c)


class Enabled(BaseModel):
    enabled: bool


@router.post("/enabled")
def set_enabled(b: Enabled, _=Depends(require_admin)):
    c = config()
    if b.enabled and not installed():
        raise HTTPException(400, "install the Mail Server first")
    c["enabled"] = b.enabled
    save(c)
    if b.enabled:
        apply(c)
    else:
        stop()
    return _public(c)


@router.get("/dns")
def get_dns(_=Depends(require_admin)):
    return {"records": dns_records(config())}


@router.get("/log")
def mail_log(_=Depends(require_admin)):
    if DEV:
        return {"log": ""}
    r = subprocess.run(["journalctl", "-u", "postfix@-", "-u", "dovecot", "-u", "sogo", "-u", "opendkim", "-n", "300",
                        "--no-pager", "-o", "short-iso"], capture_output=True, text=True)
    return {"log": r.stdout[-60000:]}


class TestMail(BaseModel):
    to: str = Field(max_length=320)


@router.post("/test")
def test_mail(b: TestMail, user=Depends(require_admin)):
    """A test message from postmaster@<domain> to an address (checks delivery and, outside, DKIM/SPF)."""
    c = config()
    if not (c["enabled"] and c["domain"]):
        raise HTTPException(400, "turn the Mail Server on first")
    to = b.to.strip()
    if not re.fullmatch(r"[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9.-]{1,253}", to):
        raise HTTPException(400, "enter one email address")
    msg = (f"From: Cynthology Mail Server <postmaster@{c['domain']}>\nTo: <{to}>\nSubject: Test message from your NAS\n"
           f"Date: {time.strftime('%a, %d %b %Y %H:%M:%S %z')}\n\nThis is a test message sent by {user['user']} from the Mail Server.\n")
    if not DEV:
        run(["/usr/sbin/sendmail", "-f", f"postmaster@{c['domain']}", "--", to], input=msg)
    return {"ok": True}


# ---------- for each person: My Mail ----------

def _mailbox_size(path: str) -> int | None:
    if DEV:
        return 734003200
    try:
        out = subprocess.run(["du", "-sb", path], capture_output=True, text=True, timeout=15).stdout
        return int(out.split()[0])
    except (subprocess.TimeoutExpired, ValueError, IndexError):
        return None


def _web_host(request: Request) -> str:
    """The NAS's name as this person reaches it (for calendar/contacts set-up), if it looks like a host name."""
    h = (request.url.hostname or "").lower()
    return h if (DOMAIN_RE.fullmatch(h) or re.fullmatch(r"[0-9.]+|[0-9a-f:]+|[a-z0-9-]+", h)) else ""


@router.get("/me")
def me(request: Request, user=Depends(current_user)):
    """The signed-in person's own mailbox: addresses, size, how to connect apps."""
    c = config()
    u = user["user"]
    if not (c["enabled"] and c["domain"] and installed()) or u not in mail_users(c):
        return {"mailbox": False}
    d = c["domain"]
    al = sorted(f"{a}@{d}" for a, to in aliases(c).items() if u in to)
    host = c["hostname"] or f"mail.{d}"
    return {"mailbox": True, "user": u, "address": f"{u}@{d}", "aliases": al, "mail_host": host,
            "web_host": _web_host(request), "webmail": bool(c["webmail"]), "spam": _spam(c),
            "size": _mailbox_size(os.path.join(mail_root(c), u)), "max_mb": c["max_mb"]}


def _x(v) -> str:
    return str(v).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def apple_profile(user: str, address: str, mail_host: str, web_host: str, dav: bool) -> str:
    """An Apple configuration profile (iPhone, iPad, Mac): mail, and calendars + contacts when webmail is on.
    It holds no password - the device asks for it."""
    import uuid
    ns = uuid.uuid5(uuid.NAMESPACE_DNS, f"{address}.cynthology")
    uid = lambda k: str(uuid.uuid5(ns, k)).upper()       # (stable: installing it again replaces it)
    rev = ".".join(reversed(address.split("@")[1].split(".")))

    def dct(d: dict) -> str:
        out = []
        for k, v in d.items():
            out.append(f"<key>{_x(k)}</key>")
            if isinstance(v, bool):
                out.append("<true/>" if v else "<false/>")
            elif isinstance(v, int):
                out.append(f"<integer>{v}</integer>")
            else:
                out.append(f"<string>{_x(v)}</string>")
        return "<dict>" + "".join(out) + "</dict>"

    payloads = [dct({
        "PayloadType": "com.apple.mail.managed", "PayloadVersion": 1, "PayloadIdentifier": f"{rev}.cynthology.mail.{user}",
        "PayloadUUID": uid("mail"), "PayloadDisplayName": address,
        "EmailAccountDescription": address, "EmailAccountType": "EmailTypeIMAP", "EmailAddress": address,
        "IncomingMailServerHostName": mail_host, "IncomingMailServerPortNumber": 993, "IncomingMailServerUseSSL": True,
        "IncomingMailServerUsername": user, "IncomingMailServerAuthentication": "EmailAuthPassword",
        "OutgoingMailServerHostName": mail_host, "OutgoingMailServerPortNumber": 587, "OutgoingMailServerUseSSL": True,
        "OutgoingMailServerUsername": user, "OutgoingMailServerAuthentication": "EmailAuthPassword",
        "OutgoingPasswordSameAsIncomingPassword": True})]
    if dav and web_host:
        for kind, typ in (("CalDAV", "com.apple.caldav.account"), ("CardDAV", "com.apple.carddav.account")):
            payloads.append(dct({
                "PayloadType": typ, "PayloadVersion": 1, "PayloadIdentifier": f"{rev}.cynthology.{kind.lower()}.{user}",
                "PayloadUUID": uid(kind), "PayloadDisplayName": f"{address} ({'calendars' if kind == 'CalDAV' else 'contacts'})",
                f"{kind}AccountDescription": address, f"{kind}HostName": web_host, f"{kind}Port": 443, f"{kind}UseSSL": True,
                f"{kind}Username": user, f"{kind}PrincipalURL": f"https://{web_host}/SOGo/dav/{user}/"}))
    top = dct({"PayloadType": "Configuration", "PayloadVersion": 1, "PayloadIdentifier": f"{rev}.cynthology.{user}",
               "PayloadUUID": uid("profile"), "PayloadDisplayName": f"Mail - {address}",
               "PayloadDescription": "Mail, calendars and contacts on your Cynthology NAS", "PayloadRemovalDisallowed": False})
    return ('<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" '
            '"http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n<plist version="1.0">'
            + top[:-len("</dict>")] + "<key>PayloadContent</key><array>" + "".join(payloads) + "</array></dict></plist>\n")


@router.get("/me/apple-profile")
def me_apple_profile(request: Request, user=Depends(current_user)):
    info = me(request, user)
    if not info["mailbox"]:
        raise HTTPException(404, "you don't have a mailbox on this NAS")
    body = apple_profile(info["user"], info["address"], info["mail_host"], info["web_host"], info["webmail"])
    return Response(body, media_type="application/x-apple-aspen-config",
                    headers={"Content-Disposition": f'attachment; filename="mail-{info["user"]}.mobileconfig"'})


# ---------- bringing mailboxes over from another server ----------

class ImportAccount(BaseModel):
    login: str = Field(min_length=1, max_length=320)
    password: str = Field(min_length=1, max_length=1024)
    user: str


class ImportReq(BaseModel):
    host: str
    port: int = Field(993, ge=1, le=65535)
    security: str = Field("ssl", pattern="^(ssl|starttls)$")
    accounts: list[ImportAccount] = Field(min_length=1, max_length=500)


@router.get("/import")
def import_status(_=Depends(require_admin)):
    from . import mailimport
    return mailimport.status()


@router.post("/import")
def import_start(b: ImportReq, _=Depends(require_admin)):
    from . import mailimport
    c = config()
    if not (c["enabled"] and installed()):
        raise HTTPException(400, "turn the Mail Server on first")
    host = b.host.strip().lower().rstrip(".")
    if not DOMAIN_RE.fullmatch(host):
        raise HTTPException(400, "enter the other server's name, e.g. imap.example.com")
    if mailimport.running():
        raise HTTPException(409, "an import is already running")
    have = set(mail_users(c))
    for a in b.accounts:
        if a.user not in have:
            raise HTTPException(400, f"'{a.user}' doesn't have a mailbox here")
        if any(ch in a.login + a.password for ch in "\r\n\0"):
            raise HTTPException(400, "a user name or password has characters that can't be used")
    mailimport.start({"host": host, "port": b.port, "security": b.security,
                      "accounts": [a.model_dump() for a in b.accounts]})
    return {"ok": True}


@router.post("/import/stop")
def import_stop(_=Depends(require_admin)):
    from . import mailimport
    mailimport.stop()
    return {"ok": True}
