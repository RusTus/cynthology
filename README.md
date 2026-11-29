# Cynthology

**Website: <https://cynthology.github.io>** - features, screenshots, install, and the user guide in five languages.

<p align="center"><a href="https://cynthology.github.io"><img src="https://cynthology.github.io/assets/img/files-1600.webp" alt="Cynthology's web desktop with File Station open" width="900"></a></p>

<p align="center">
<img src="https://cynthology.github.io/assets/img/storage-960.webp" alt="Storage Manager" width="290">
<img src="https://cynthology.github.io/assets/img/packages-960.webp" alt="Package Center" width="290">
<img src="https://cynthology.github.io/assets/img/photos-960.webp" alt="Photos" width="290">
</p>

An open-source NAS operating system for any x86-64 box (BYOB), built around a desktop-style
web UI with a Synology DSM-like workflow, but with original code and artwork and only open-source
components. It runs on Debian 13.

> **Version 1.0.** Every release is checked by
> automated tests on real VMs (install, every app, scale tests with 100,000+ files, an hour of use with
> reboots in between, SynoCommunity packages with MariaDB 10 and PHP,
> drive failure and rebuild, reboot during a rebuild, expansion, upgrade from the previous release
> with data), updates are signed and can be
> undone, and the code had a security review. As with any NAS: keep a backup of anything important.
>
> Known limit: packages that ask for root rights get them (the install dialog says so) -
> install those only from sources you trust. (SynoCommunity packages share the group
> "synocommunity", as on a Synology, so they can read each other's data folders; their web folders
> are kept apart.)

## Install

**New to this? Follow the step-by-step guide: [INSTALL.md](INSTALL.md).**
Then the **[user guide](frontend/help/index.md)** (also in Cynthology: Main menu > Help) - getting started, your
files on computers and phones, the apps, moving from a Synology, backups, drive failures, updates, security and
troubleshooting. Also in [Deutsch](frontend/help/de/index.md), [Français](frontend/help/fr/index.md),
[Español](frontend/help/es/index.md) and [Nederlands](frontend/help/nl/index.md) - Help shows the interface's language.

**Requirement: a clean, minimal Debian 13 (trixie) x86-64 install.** This works on any PC,
server, or VM (VMware, Proxmox, Hyper-V, VirtualBox).

1. Install Debian 13 from the [netinst ISO](https://www.debian.org/distrib/netinst) onto your **boot disk only**.
   - At "Software selection", untick the desktop environment and tick only **SSH server**
     and **standard system utilities**.
   - Leave the root password empty, so the user you create gets `sudo`. That user
     becomes the Cynthology administrator.
   - Leave the data drives untouched. Cynthology's Storage Manager sets them up.
2. Log in on the console (or over SSH) and run:
   ```bash
   wget -qO- https://raw.githubusercontent.com/RusTus/cynthology/main/get.sh | sudo bash
   ```
3. Open **`https://<box-ip>:5001`** (or `http://<box-ip>:5000`) and sign in with your Debian user.
   The browser warns once about the self-signed certificate, which is expected. A setup wizard
   then walks you through server name, time zone, HTTPS, and storage.

**Updating:** Control Panel → Update → **Update now**, or `sudo cynthology update` on the NAS. Settings, shares and packages are kept.

<details><summary>Other options</summary>

- A specific release: `curl -fsSL https://raw.githubusercontent.com/RusTus/cynthology/main/get.sh | sudo CYN_VERSION=v1.0.0-beta.1 bash`
- The development code from `main`: `... | sudo CYN_CHANNEL=main bash`
- Offline / manual: download `cynthology-install.tar.gz` from
  [Releases](https://github.com/RusTus/cynthology/releases), then
  `tar xzf cynthology-install.tar.gz && cd cynthology && sudo bash install.sh`
- **All-in-one installer ISO** (Debian 13 + Cynthology in one go, BIOS + UEFI):
  [cynthology-amd64.iso](https://github.com/RusTus/cynthology/releases/latest/download/cynthology-amd64.iso)
  ([sha256](https://github.com/RusTus/cynthology/releases/latest/download/cynthology-amd64.iso.sha256)).
  Boot it, choose **Install Cynthology**, and pick your boot disk when asked where to install.
  It needs internet during install.

</details>

## What works so far

| Area | Status |
|---|---|
| Web desktop: login, taskbar, main menu, draggable windows, widgets | ✅ |
| **Network settings**: DHCP/static IPv4, MTU (jumbo frames), DNS, **link aggregation** (adaptive load balancing, active-backup, LACP); every change is rolled back automatically unless confirmed from the browser within 90 s | ✅ tested incl. failover and a deliberate lock-out |
| **2-step verification** (authenticator app TOTP + backup codes), optional requirement for all admins, sign-in lockout after 5 failed attempts | ✅ |
| HTTPS on 5001 (self-signed or your own certificate), optional HTTP→HTTPS redirect | ✅ |
| First-run setup wizard (server name, time zone/NTP, HTTPS, storage) | ✅ |
| VM guest tools installed automatically (VMware, KVM/Proxmox, Hyper-V) | ✅ |
| Storage Manager: drives, SMART, pools with **Basic / RAID 0 / 1 / 5 / 6 / 10 / SHR / SHR-2**, Btrfs or ext4 | ✅ SHR verified on a real Debian 13 kernel: create, reboot, drive failure, repair, expand |
| SHR expand (add drive, RAID1 tier → RAID5 automatically) / repair (replace failed drive), Btrfs scrub | ✅ |
| **Hot spare**: standby drive per pool; the kernel rebuilds onto it automatically when a drive fails (all SHR tiers) | ✅ verified on a real kernel incl. reboot |
| Shared folders (Btrfs subvolumes), SMB + NFS export, recycle bin | ✅ |
| Snapshots: on demand or hourly/daily/weekly with retention; **browse & restore files** (to original place or as a copy), restore a whole folder (with safety snapshot); Windows **Previous Versions** | ✅ |
| **Snapshot replication** to another Cynthology NAS (btrfs send/receive over SSH, incremental), one-click failover of a replica to a writable shared folder | ✅ |
| **External USB drives**: auto-mount on plug-in as shared folders `usbshare1…` (exFAT, NTFS, FAT32, ext4, Btrfs, XFS; HFS+ read-only), safe eject (refused while in use), format, never offered to Storage Manager; used by Backup | ✅ tested with hot-plugged USB in a VM |
| File Station: browse, upload (drag & drop), download, new folder, rename, copy/move, delete to recycle bin, per-user share permissions | ✅ |
| **Time Machine** for Macs over SMB (Bonjour-discovered, optional size limit); Apple SMB extensions on all shares | ✅ config, streams and Bonjour verified; ⚠️ not yet tried from a real Mac |
| Users & groups (Linux + Samba passwords in sync), admin = `cynthology-admin`/`sudo` group | ✅ |
| Services: SMB, NFS, SSH, WS-Discovery, Bonjour, Docker, rsync | ✅ |
| Resource Monitor (CPU, RAM, network, disk) | ✅ |
| **Backup** (restic): encrypted, versioned backups of shared folders to a USB drive, another NAS/server (SFTP), S3-compatible cloud (Backblaze B2, Wasabi, AWS, MinIO) or a restic REST server; schedules, retention, integrity checks, browse & restore any version, email on failure | ✅ |
| **UPS** (NUT): USB, SNMP or network UPS (incl. a Synology UPS server); safe shutdown after N minutes on battery or at low battery; turn UPS off afterwards; act as UPS server for other devices (Synology-compatible); instant power-failure emails | ✅ |
| Health monitoring + **email alerts** (degraded/rebuilding pool, SMART failure, volume >90% full, certificate expiry) | ✅ |
| **Package Center**: Synology `.spk` packages from SynoCommunity and other sources, Manual Install, install wizards, start/stop/uninstall, **updates** (with automatic rollback if an update fails), **automatic dependency install**, optional nightly auto-update | ✅ tested with real SynoCommunity packages (Gotify, Transmission, Subliminal + Python 3.14) |
| **Size limits** per shared folder and per user home folder (Btrfs quotas), **user home service** (private `home` for every user over SMB and in File Station, with Previous Versions), **encrypted shared folders** (gocryptfs; password or recovery key; optional unlock at boot) | ✅ tested on a VM |
| **Domain/LDAP**: join an Active Directory domain (Windows Server or Samba AD; winbind, stable IDs); domain users and groups in shared-folder permissions, domain sign-in to the web interface (admins = a chosen domain group); clean leave | ✅ tested against a Samba AD domain controller |
| **Shared-folder permissions**: read/write and read-only users and groups (local or domain), applied to Samba and the folder's ACLs | ✅ |
| **Task Scheduler**: your own scripts (as root or a user), S.M.A.R.T. tests (short/extended, drives chosen by serial) and recycle-bin cleanup, hourly/daily/weekly/monthly/at startup, run history, alerts on failure; self-test results and Run test buttons in Storage Manager | ✅ tested on a VM |
| **VPN Server** (WireGuard): devices with QR code / .conf, home-network-only or all traffic, live connection status, NAT to the home network (works alongside Docker), DDNS name as address, firewall hints | ✅ tested on a VM |
| **More file services**: **WebDAV** (HTTP/HTTPS, ports 5005/5006, sign in with the NAS password, same per-folder permissions and recycle bin as File Station), **SFTP for users** (no shell, no tunnels; admins keep SSH), **rsync server** (a module per shared folder, transfers run as the signed-in user, rsync passwords per user) | ✅ tested on a VM |
| **Storage upgrades**: replace a working drive with a bigger one without losing protection (mdadm hot replace; the old drive is wiped afterwards), grow into the new space like SHR (drives join existing tiers, leftovers become a new tier; plain RAID grows its partitions), change RAID 1 → 5 and 5 → 6 while in use, remove a pool (refused while anything uses it), drive temperature and hours in use | ✅ tested on a VM (2 GB → 8 GB drives: 16 GB → 24 GB volume, data checksums intact, survives reboot) |
| **File previews**: thumbnails for photos (incl. iPhone HEIC, rotation respected), videos and PDFs; viewer with swipe/arrow keys for photos, video and music playback with seeking, PDF viewer (pdf.js from Debian, served by the NAS), text viewer/editor; photo thumbnails and lightbox on sharing-link pages too. Decoding runs as an unprivileged sandbox account with memory/CPU limits, never as root | ✅ tested on a VM |
| **Hardware & Power**: drive hibernation (hd-idle; background health checks never wake sleeping drives), power schedule (scheduled shutdown that waits for backups/rebuilds; start-up via the board's clock where supported), Wake-on-LAN for the NAS and for other computers, temperatures and fans | ✅ tested on a VM |
| **Works on phones**: windows fill the screen, side menus become a swipeable tab strip, File Station's folder tree slides in from ☰, tap opens folders, long-press opens the item menu, tables and dialogs fit the screen | ✅ tested at iPhone size |
| **Security Advisor** (Control Panel): ~20 checks - 2-step sign-in for admins, accounts without passwords, firewall and auto-block, HTTPS redirect, certificate expiry and trust, SMB1, unencrypted WebDAV/rsync, wide NFS access, root SSH, Cynthology and Debian security updates, time sync, notifications, failed drives, backups, snapshots and locks, open sharing links - each with a Fix button; re-checks daily and notifies about new findings | ✅ tested on a VM |
| **Backup to another Cynthology** (Backup Vault, restic REST server over HTTPS): one account per sending NAS, each in its own folder; **append-only** so a hacked or ransomware-hit sender can't delete its backup history; certificate pinned on first use. **Immutable snapshots**: lock each new snapshot for N days - nothing can delete it before then (button, retention, deleting the folder) | ✅ tested on a VM (deletes refused with 403, other accounts locked out, repository checks clean) |
| **MariaDB 10 for packages**: packages that need Synology's MariaDB10 (ownCloud, WordPress, ...) get Debian's MariaDB on 127.0.0.1:3307 with Synology's socket and client paths; the root password is generated and filled into the packages' install questions (Info button shows it) | ✅ tested on a VM (database created by a package's installer) |
| **Real PHP 8.3 on request** (Package Center → PHP 8.3 → Install): from packages.sury.org (Debian's PHP maintainer), key fingerprint checked, APT pinned to php8.3 + php-common only; packages that ask for PHP 8.3 get 8.3 pools, the rest stays on 8.4 | ✅ tested on a VM (ownCloud 11 installs and syncs) |
| **Automatic updates** (Update & Restore): nightly or weekly at a chosen time, signature-checked, never while a backup/sync/scan/RAID rebuild/open SMB files are busy (retried hourly), optional Debian updates, notification afterwards | ✅ unit tested |
| **Nextcloud apps** (desktop, Android, iOS) sync with the NAS directly: server address = the web interface; sign-in in the browser (password + 2-step/passkey), each app gets its own revocable password; folder ETags follow changes made anywhere (SMB, File Station); chunked resumable uploads; modification times kept; container data never synced | ✅ tested on a VM with nextcloudcmd 3.16 (two-way changes, 30 MB chunked upload, server-side edits and deletes) |
| **Previous versions** (File Station → right-click): every distinct earlier version of a file or folder in the snapshots (anyone who can open it) and in the backups (admins); download, restore in place (current → recycle bin) or as a dated copy | ✅ tested on a VM (snapshot and restic versions restored) |
| **Replication HA**: the receiving NAS watches the primary (no new replica for N hours, address not answering) and alerts; fail over under the same shared-folder name; fail back with 'Replace the live folder' (the old contents are kept) | ✅ tested on a VM (replica, failback, SMB) |
| **Cloud Sync** (rclone): keep a folder in sync with Google Drive, OneDrive, Dropbox, Box, S3/B2, WebDAV (Nextcloud) or SFTP - NAS→cloud, cloud→NAS (optionally mirroring deletions) or two-way (beta); scheduled, speed limit; sign in on the provider's own page (the token never reaches the browser); SFTP server keys pinned | ✅ tested on a VM (SFTP one- and two-way; Google/Dropbox/OneDrive sign-in start) |
| **Application Privileges**: per service (File Station, sharing links, SMB, WebDAV, SFTP) - everyone, only these users/groups, or everyone except them, optionally only from given networks; administrators always keep access | ✅ tested on a VM (each service refused/allowed as set) |
| **Login Portal**: sign-in page title, welcome message and background (built-in or your own picture); the NAS's own domain name (sharing links use it, external port); HTTP→HTTPS redirect; HSTS (only for that domain, only with a trusted certificate) | ✅ tested on a VM |
| **Passkeys & security keys** (WebAuthn, python-fido2): sign in with Face ID / Touch ID / Windows Hello / a phone / a YubiKey instead of a password, or instead of the 6-digit code; user verification required; bound to the NAS's name (HTTPS with a trusted certificate) | ✅ tested on a VM (virtual authenticator: add, sign in) |
| **Antivirus** (ClamAV, installed on request): scan all or chosen shared folders daily/weekly or by hand; infected files quarantined inside their folder (root only) - restore or delete; signatures update themselves; alerts | ✅ tested on a VM (EICAR found, quarantined, restored, deleted) |
| **SNMP** (net-snmp, installed when turned on): read-only v2c community and/or v3 user (SHA-256 + AES), limited to given networks (default: the local ones); 'public'/'private' refused | ✅ tested on a VM (v2c, v3, wrong passwords and writes refused) |
| **More notification channels + status report**: webhooks (JSON for Home Assistant/n8n/scripts, or Slack-compatible; optional HMAC signature), Gotify, SMS (Twilio); a daily/weekly status report email (health, pools, drives, backups, Cloud Sync, antivirus, updates, alerts) | ✅ tested on a VM (signed webhook received, report delivered) |
| **Universal Search** (magnifier in the top bar): file and folder names - and what's inside text, PDF and Office documents - across the shared folders, from an index (SQLite FTS5) updated hourly; matches highlighted; filter by kind; a result opens File Station at the file; everyone only finds what they can open; PDF text read as 'nobody'; choose folders and whether contents are indexed | ✅ tested on a VM (contents, permissions, opening the result); CI test |
| **Calendar & Contacts** (CalDAV/CardDAV with Radicale, installed from the app): calendars and address books that sync with iPhone/iPad and Mac (built in), Android (DAVx⁵), Thunderbird and other CalDAV/CardDAV apps (`https://<nas>:5001/dav/<user>/`, found via `/.well-known/caldav`); web apps with a month view (repeating events, all-day, several calendars with colors) and contacts (phones, emails, addresses, birthdays); .ics/.vcf import and export (e.g. from Google, Outlook, Apple); runs inside the web server (no port of its own), app passwords for devices, everyone only sees their own, data on a volume (`@cyn-dav`, root only); Application Privileges | ✅ tested on a VM (web app and device see the same, time zones, privacy); CI test |
| **Photos**: a timeline (by month) of the photos and videos in each user's own `home/Photos` folder (only they see it - administrators too) and in shared folders the administrator chooses (default: `photo`); albums, favorites, folders, a full-screen viewer (swipe, arrow keys) with date, camera, size and place (OpenStreetMap link), video playback, download, upload; EXIF/ffprobe details read by a sandboxed worker as `cyn-thumb` (never root), files opened without following links; thumbnails shared with File Station; index updated hourly and on request; Application Privileges. No face recognition - use the Immich app for that | ✅ tested on a VM (personal/shared visibility, planted links ignored, albums); CI test |
| **Migration Assistant** (moving from a Synology or another NAS): over SSH + rsync - no Synology software needed. Confirm the old NAS's SSH key fingerprint, then it finds the shared folders (`/volume*`), users, groups and home folders; optionally reads each folder's permissions from DSM's web API (certificate pinned the same way); creates users (new passwords shown once, as a list), groups and shared folders, and copies in the background with progress; owners kept by user name; never copies setuid bits, device files or Synology metadata (`@eaDir`, `#recycle`...); "Copy what changed" for the final pass before switching over, optionally deleting what was deleted there | ✅ tested on a VM against an "old NAS" container (users, groups, homes, owners, setuid stripped, links not followed, unreadable files reported, re-sync); CI test |
| **Surveillance**: IP cameras (RTSP/HTTP) recorded around the clock by ffmpeg - the stream as it comes, no re-encoding - into 5-minute MP4 files in an admin-only 'surveillance' shared folder; live pictures; recordings by day with a player in the browser (H.264); keep N days / at most N GB per camera; test a camera's address first; each recorder runs as its own restricted account, camera passwords never shown | ✅ tested on a VM (simulated camera: recording, live picture, playback, retention); CI test |
| **Download Station** (aria2; installed from the app): HTTP(S), FTP, BitTorrent and magnet links into shared folders; each user sees their own downloads (admins all) and gets the finished files; speed limits, seeding ratio/time, parallel downloads; runs as its own restricted account in a hardened service (RPC only on 127.0.0.1, token), may only write into the folders downloaded into; Application Privileges | ✅ tested on a VM (download, ownership, other users can't see/remove, refused folders and links); CI test |
| **Active Backup for PCs**: Windows, Mac and Linux computers back themselves up daily (restic, only changes) to the Backup Vault in append-only mode - a computer can't delete or change its old backups, so ransomware on it can't take them along; per-computer setup script (Windows scheduled task as SYSTEM with volume shadow copies, macOS launchd, Linux systemd timer; restic fetched once from its GitHub release, SHA-256-checked, served on your network; HTTPS pinned to the NAS certificate); versions, browse and restore into a shared folder; retention by the NAS; overdue warnings | ✅ tested on a VM (Linux computer: setup script, backup, browse, restore, deleting refused); CI test |
| **Virtual Machine Manager** (QEMU/KVM, libvirt; installed from the app): Windows/Linux VMs with disks on your pools (root-only folder, copy-on-write off), installer image or imported disk (VMware/VirtualBox/Hyper-V/Proxmox images), UEFI + TPM 2.0 for Windows 11, on your network or behind the NAS, console in the browser (noVNC through an authenticated WebSocket), Btrfs snapshots of the whole VM (go back), start with the NAS | ✅ tested on a VM (create, console shows the VM's screen, snapshot + go back, edit, delete); CI test |
| **Update rollback** (Update & Restore): before every update the installed version and its settings are saved (newest 2 kept); if the new version doesn't answer within 3 minutes it goes back by itself and tells you; "Go back to <version>" by hand any time | ✅ tested on a VM (broken update undone by itself, manual go-back) |
| **Configuration backup & restore** (Control Panel → Update & Restore): one encrypted file with users and passwords (same user IDs), groups, 2-step sign-in, shared folders and permissions, sharing links and all service settings; restore shows what's inside and lets you pick; firewall rules come back switched off | ✅ tested on a VM (delete user + share, restore, SMB/web sign-in work) |
| **Sharing links** (File Station → right-click → Share link): files or folders for people without an account, with optional password, expiry and download limit; folder links can be browsed and downloaded as zip; links stop working when the owner loses access | ✅ tested on a VM |
| **Phone notifications**: ntfy (ntfy.sh or your own server), Telegram, Discord and Pushover besides email, each with its own minimum level; every alert (drives, pools, volumes, backups, UPS, replication, tasks, firewall) goes to all of them | ✅ tested on a VM (ntfy path end to end) |
| **Resource Monitor history**: CPU, memory, network, disk I/O, load and temperature for the last hour up to a year (10-second samples for a day, 5-minute averages for a month, hourly for a year; written once a minute to spare SSDs), volume usage over time, hover readouts | ✅ tested on a VM |
| **Log Center**: system log (journal, by service/priority/text), sign-in history (successes, failures, lockouts, auto-blocks), **SMB file access log** per shared folder (who opened, changed, renamed or deleted what), CSV export | ✅ tested on a VM |
| **Firewall** (nftables): rules per service/port and source, default allow or deny, safe apply with automatic rollback, refuses rules that would lock you out; **auto-block** of addresses with repeated failed sign-ins | ✅ tested on a VM |
| **External Access**: DDNS (DuckDNS, Cloudflare, No-IP, Dynu, any dyndns2) and free **Let's Encrypt** certificates with automatic renewal | DDNS ✅ · Let's Encrypt: deploy/renewal path tested, issuing needs a public name |
| **SAN Manager (iSCSI)**: LUNs (thin with space reclaim, or thick; instant clone on Btrfs), **online LUN expansion**, **LUN snapshots** (scheduled, revert, clone a snapshot as a new LUN) and **LUN replication** to another Cynthology (incremental, failover to a LUN there) and targets with allowed initiators and CHAP; **VMware VAAI** block primitives (ATS, XCOPY, WRITE SAME, UNMAP) work with ESXi out of the box, no plugin | ✅ tested with an iSCSI initiator: VAAI pages, UNMAP reclaim, CHAP/ACLs, reboot |
| **SSD cache** (LVM dm-cache): read-only (1-4 SSDs, mirrored by default or striped) or read-write (2 mirrored SSDs); hit rate, usage, safe removal (write-back flushed first) | ✅ tested: create, reboot, SSD failure, removal |
| **File Station**: folder tree, back/forward, path bar, search, list/icon view, sortable columns, Create/Upload/Action menus, right-click menu, shortcuts, zip download of folders, Copy/Move to, folder upload | ✅ |
| **Languages**: English, Deutsch, Français, Español, Nederlands, including help texts (Personal settings → Language) | ✅ |
| **Import existing pools** after a reinstall or when moving drives to a new box (arrays re-assembled, volume mounted, shared folders restored), or **erase** drives that hold old data | ✅ tested: SHR with hot spare, reinstall, reboot |
| **DSM package stand-ins**: packages needing WebStation, PHP 8.x, Apache 2.4, Perl, Node.js v20 or Container Manager install (Debian's versions, set up automatically); their web services (e.g. Adminer, AriaNg) are published at `http://<nas>/<name>/` | ✅ tested on a VM (Adminer, AriaNg) |
| **Immich** (one-click app): the closest thing to Synology Photos - phone backup, timeline, faces, places, shared albums; photos in the `immich` shared folder, existing `photo` folder addable read-only | ✅ tested on a VM |
| **Synology alternatives** (Package Center): open-source replacements for DSM's own apps in one place (Photos → PhotoPrism, Drive → Nextcloud, Surveillance Station → Frigate, Active Backup → UrBackup, Office → ONLYOFFICE, MariaDB/phpMyAdmin, DNS → Pi-hole/AdGuard, …), installed as SynoCommunity packages, one-click containers or built-in apps | ✅ |
| **Web Station**: nginx + PHP 8.4 (FPM, common extensions) installed on demand; websites from the `web` shared folder, name- or port-based virtual hosts, HTTPS with the NAS certificate, reverse proxy, PHP settings | ✅ tested on Debian 13 |
| **Container Manager**: containers (start/stop/logs/details, live CPU & memory), images (pull, Docker Hub search, run wizard with ports, shared-folder mappings, env, restart policy), **Compose projects** in the `docker` shared folder (create/edit/start/stop/update/logs), Docker data on a storage pool | ✅ |

## How SHR works here

`backend/cyn/raidplan.py` cuts mixed-size drives into tiers at each distinct drive size. Each
tier becomes its own mdadm array (RAID 5/6 when enough drives reach it, otherwise a mirror), and
LVM joins the arrays into one volume, which is then formatted Btrfs. Example: 4+4+8+8 TB gives
16 TB usable with SHR, 12 TB with RAID 5.

## How .spk compatibility works

`backend/cyn/spk.py` reads the public SPK format (INFO, package.tgz, scripts, conf, wizard)
and reproduces the DSM 7 environment on Debian: `/var/packages/<pkg>` with
`target/var/home/tmp/etc` on `/volume1/@app*`, a dedicated user per `conf/privilege`,
`SYNOPKG_*` variables, `usr-local-linker`, `data-share` (shared folder + ACL), static and
scripted (`install_uifile.sh`) wizards, and a systemd unit per package. Small shims for
`synopkg`, `synoshare` and friends are in `rootfs/usr/lib/cynthology/syno-shims`.

Packages that depend on Synology's own building blocks get **stand-ins** (`pkgweb.py`):
WebStation (Cynthology's Web Station), PHP 8.2/8.3/8.4 (Debian's PHP 8.4), Apache 2.4,
Perl, Node.js v20 (from Debian) and ContainerManager/Docker. They are installed automatically
with the package and registered under `/var/packages/<name>` like on DSM. A package's
`webservice` resource is published by Web Station at `http://<nas>/<alias>/`: static files
directly, PHP through its own PHP-FPM pool running as the package's account, and Apache-type
apps through Apache so their `.htaccess` rules still apply.

It cannot run Synology's own closed packages (Synology Photos, Active Backup and so on),
or anything needing an older PHP (7.x/8.0/8.1), Synology's MariaDB 10 package or Node.js 18.
Those show as "Not compatible". Packages built for ARM are refused.

## Develop without a NAS

```bash
pip install fastapi uvicorn psutil pytest
cd backend
CYN_DEV=1 uvicorn cynthology.main:app --reload --port 5000   # log in as admin / admin, drives are mocked
python -m pytest tests
```

## Security

The web interface runs as root (like DSM), so the code treats everything users can influence as
untrusted: File Station re-checks paths right before writing and never writes through links users
planted, downloads of web pages/scripts are forced to save instead of opening, values that end up in
config files (smb.conf, exports, nginx, network, systemd units) are validated, the `docker` shared
folder (compose files run as root) is for administrators only, ordinary users can't use SSH for
port forwarding, and sign-ins are rate-limited and logged. Found something? Please open an issue
(or, for anything serious, a private security advisory on GitHub).

## Making a release

Releases can be signed with minisign so that every NAS refuses tampered or unsigned updates -
see [SIGNING.md](SIGNING.md) for the one-time setup.

Push a tag like `v1.0.0-beta.2` (or run **Actions → Release ISO** by hand). GitHub Actions
builds the ISO by remastering the official Debian netinst (`image/build-iso.sh`) and publishes
it, so the Download links above always point at the newest release.

## Roadmap


SSD cache · i18n.

## License

Cynthology is free software: you can redistribute it and/or modify it under the terms of the
[GNU General Public License version 3](LICENSE) (GPL-3.0) as published by the Free Software Foundation.
It comes with ABSOLUTELY NO WARRANTY. Synology and DSM are trademarks of Synology Inc.; Cynthology is not
affiliated with Synology.
