#!/bin/bash
# Cairnstone alpha installer: turns a fresh minimal Debian 13 (trixie) or 12 (bookworm) x86-64
# install into a Cairnstone NAS. Run as root:   bash install.sh
# Web UI afterwards: http://<this-box>:5000  (log in with your Debian user that has sudo, or root)
set -euo pipefail
umask 022   # never inherit a permissive umask (files below hold secrets)

SRC="$(cd "$(dirname "$0")" && pwd)"
DEST=/opt/cairnstone
NOSYSTEMD="${CYN_NO_SYSTEMD:-0}"   # used by CI/container tests
CHROOT="${CYN_CHROOT:-0}"         # set by the ISO installer (late_command): enable services, don't start them
FRESH=1                           # (first install, not an update: offers a restart at the end)
{ [ -e /etc/cairnstone-release ] || [ -e /etc/cynthology-release ]; } && FRESH=0

[ "$(id -u)" = 0 ] || { echo "Run as root (sudo bash install.sh)"; exit 1; }
[ "$(uname -m)" = x86_64 ] || { echo "Cairnstone NAS supports x86-64 (amd64) only"; exit 1; }
. /etc/os-release
case "${ID}:${VERSION_ID:-}" in debian:12|debian:13) ;; *) echo "Warning: tested on Debian 12/13, you have $PRETTY_NAME - continuing" ;; esac

echo "==> Installing packages"
export DEBIAN_FRONTEND=noninteractive
# (a flaky mirror connection must not fail the install: apt retries each download)
printf 'Acquire::Retries "5";\n' > /etc/apt/apt.conf.d/80cairnstone-retries
# (the ISO / a Debian DVD install leaves the install medium in sources.list until the very end - apt refuses it
#  ("no Release file") and nothing would install: packages come from the network mirror instead)
if grep -qs '^deb cdrom:' /etc/apt/sources.list; then sed -i 's|^deb cdrom:|# deb cdrom:|' /etc/apt/sources.list; fi
for f in /etc/apt/sources.list.d/*.sources; do
  [ -f "$f" ] && grep -qs '^URIs: *cdrom:' "$f" && sed -i 's|^Enabled: *yes|Enabled: no|; /^URIs: *cdrom:/i Enabled: no' "$f"
done
apt-get update -q
apt-get install -y -q --no-install-recommends \
  python3 python3-fastapi python3-uvicorn python3-psutil python3-cryptography python3-qrcode libpam0g ca-certificates curl sudo rsync util-linux acl openssl restic openssh-client openssh-server exfatprogs ntfs-3g dosfstools psmisc ifenslave nut-client nut-server \
  mdadm lvm2 thin-provisioning-tools btrfs-progs e2fsprogs gdisk parted smartmontools \
  samba smbclient nfs-kernel-server avahi-daemon \
  docker.io initramfs-tools targetcli-fb python3-rtslib-fb nftables certbot gocryptfs fuse3 cryptsetup-bin winbind libnss-winbind libpam-winbind krb5-user wireguard-tools restic-rest-server python3-bcrypt hd-idle hdparm ethtool python3-pil ffmpeg poppler-utils libjs-pdf rclone python3-fido2 jq python3-websockets gpgv sshpass python3-pyvmomi fuse2fs qemu-utils kbd console-setup-linux pciutils dmidecode
# optional packages whose names differ between Debian releases
for alts in "wsdd2 wsdd" "docker-cli" "docker-compose docker-compose-plugin" "7zip p7zip-full"; do
  for p in $alts; do
    if apt-cache show "$p" >/dev/null 2>&1; then apt-get install -y -q --no-install-recommends "$p" && break; fi
  done
done

# Virtual machine guest tools (clean shutdown from the hypervisor, IP shown in its console)
VIRT=$(systemd-detect-virt 2>/dev/null || true)
VENDOR=$(cat /sys/class/dmi/id/sys_vendor 2>/dev/null || true)
case "$VIRT:$VENDOR" in
  vmware*|*VMware*) apt-get install -y -q open-vm-tools ;;
  kvm*|qemu*|*QEMU*) apt-get install -y -q qemu-guest-agent ;;
  microsoft*|*Microsoft*) apt-get install -y -q hyperv-daemons ;;
esac

# Disk Images (Clonezilla images: browse / make a VM): partclone and the decompressors Clonezilla uses
for p in partclone zstd lz4 lzop; do apt-cache show "$p" >/dev/null 2>&1 && apt-get install -y -q --no-install-recommends "$p" || true; done

# Memory compression (Control Panel > Hardware & Power): zram swap, off until switched on there
apt-cache show systemd-zram-generator >/dev/null 2>&1 && apt-get install -y -q --no-install-recommends systemd-zram-generator || true

# Network card firmware (a card added later must work without a network to fetch it): Realtek,
# Broadcom/QLogic. From Debian's non-free-firmware section, when it is enabled (the installer does).
# Rebuild the start-up image (initramfs) only with room to spare on /boot, and flush it to disk before going on:
# a half-written one stops the NAS from starting at all.
safe_initramfs() {
  cur=$(ls -1 /boot/initrd.img-* 2>/dev/null | xargs -r du -k 2>/dev/null | sort -n | tail -1 | cut -f1)
  free=$(df -Pk /boot 2>/dev/null | awk 'NR==2 {print $4}')
  if [ -n "$cur" ] && [ -n "$free" ] && [ "$free" -lt $(( cur * 2 + 20480 )) ]; then
    echo "Not enough room on /boot to rebuild the start-up image safely (${free} KB free) - skipped" >&2
    return 0
  fi
  update-initramfs -u >/dev/null 2>&1 || echo "update-initramfs failed" >&2
  sync
}

if [ "$VIRT" = none ] || [ -z "$VIRT" ]; then
  for p in firmware-realtek firmware-bnx2 firmware-bnx2x; do
    apt-cache show "$p" >/dev/null 2>&1 && apt-get install -y -q --no-install-recommends "$p" || true
  done
  # CPU microcode (stability and security fixes from Intel / AMD)
  case "$(grep -m1 vendor_id /proc/cpuinfo 2>/dev/null)" in
    *GenuineIntel*) apt-get install -y -q --no-install-recommends intel-microcode || true ;;
    *AuthenticAMD*) apt-get install -y -q --no-install-recommends amd64-microcode || true ;;
  esac
  # Graphics firmware for hardware video transcoding (Jellyfin, Immich, Surveillance)
  for d in /sys/bus/pci/devices/*; do
    case "$(cat "$d/class" 2>/dev/null)" in 0x03*) ;; *) continue ;; esac
    case "$(cat "$d/vendor" 2>/dev/null)" in
      0x8086) for p in firmware-intel-graphics firmware-misc-nonfree; do
                apt-cache show "$p" >/dev/null 2>&1 && { apt-get install -y -q --no-install-recommends "$p" || true; break; }
              done
              # video decode/encode: iHD (Broadwell and newer; the non-free one can also encode), i965 (older)
              for p in intel-media-va-driver-non-free intel-media-va-driver i965-va-driver vainfo; do
                apt-cache show "$p" >/dev/null 2>&1 && apt-get install -y -q --no-install-recommends "$p" || true
              done ;;
      0x1002) for p in firmware-amd-graphics mesa-va-drivers vainfo; do
                apt-cache show "$p" >/dev/null 2>&1 && apt-get install -y -q --no-install-recommends "$p" || true
              done ;;
      # 0x10de NVIDIA: its driver is built for each kernel and needs NVIDIA's container toolkit for apps -
      # offered in Control Panel > Hardware & Power rather than installed unasked
    esac
  done
  # Any other device that asked for firmware the system doesn't have (unusual network, storage or
  # graphics cards): Debian's isenkram finds and installs the package that has it
  if apt-get install -y -q --no-install-recommends isenkram-cli >/dev/null 2>&1; then
    isenkram-autoinstall-firmware >/dev/null 2>&1 || true
  fi
  # (Fan-sensor detection - sensors-detect - was removed: its hardware probing crashed the kernel on a
  # real board. Fans whose driver Linux loads by itself still show in Hardware & Power.) Undo what
  # 1.21.4 ran: the sensor drivers it added to /etc/modules are not loaded at start-up any more.
  if [ -e /var/lib/cairnstone/.sensors-detected ] && grep -qs 'Generated by sensors-detect' /etc/modules; then
    cp /etc/modules /etc/modules.cyn-before-sensors-cleanup
    awk '/Generated by sensors-detect/ {skip=1; next} skip && /^$/ {skip=0} !skip' /etc/modules > /etc/modules.cyn-tmp \
      && mv /etc/modules.cyn-tmp /etc/modules
  fi
  rm -f /var/lib/cairnstone/.sensors-detected
  # Memory test (Control Panel > Hardware & Power > Test memory starts it once at the next restart):
  # GRUB_DEFAULT=saved lets grub-reboot pick it for one start-up; the normal entry stays the default
  if [ -d /boot/grub ] && command -v update-grub >/dev/null 2>&1; then
    NEWGRUB=
    dpkg -s memtest86+ >/dev/null 2>&1 || { apt-get install -y -q --no-install-recommends memtest86+ >/dev/null 2>&1 && NEWGRUB=1; }
    if [ ! -e /etc/default/grub.d/50-cairnstone.cfg ] && grep -qs "^GRUB_DEFAULT=0" /etc/default/grub; then
      mkdir -p /etc/default/grub.d
      printf '# Cairnstone: lets "Test memory" start memtest86+ once (grub-reboot)\nGRUB_DEFAULT=saved\n' > /etc/default/grub.d/50-cairnstone.cfg
      NEWGRUB=1
    fi
    [ -z "$NEWGRUB" ] || update-grub >/dev/null 2>&1 || true
  fi
  # (1.21.91 made RAID arrays start read-only at boot: not any more - take it out of the start-up image again)
  if [ -e /etc/modprobe.d/cairnstone-md.conf ]; then
    rm -f /etc/modprobe.d/cairnstone-md.conf
    [ -n "${CYN_CHROOT:-}" ] || safe_initramfs
  fi
  # Intel 10 GbE (X520 etc.): accept SFP+ modules that aren't Intel-branded - otherwise the port stays down
  if [ ! -e /etc/modprobe.d/cairnstone-ixgbe.conf ]; then
    echo "options ixgbe allow_unsupported_sfp=1" > /etc/modprobe.d/cairnstone-ixgbe.conf
    [ -n "${CYN_CHROOT:-}" ] || safe_initramfs
  fi
fi

# A NAS must be reachable: if Debian set up no network port (the installer's choice had no cable, or
# DHCP didn't answer during the install), let every wired port ask DHCP whenever it has a cable.
IFC=${CYN_TEST_IFC:-/etc/network/interfaces}
SYSNET=${CYN_TEST_SYSNET:-/sys/class/net}
# (no "cat interfaces.d/*" in a pipeline: with pipefail an empty interfaces.d failed it, and every update
#  then appended these again - one more DHCP block per port per update)
SET_UP=$( { cat "$IFC" 2>/dev/null || true; for f in "$(dirname "$IFC")"/interfaces.d/*; do [ -f "$f" ] && cat "$f"; done; } \
  | grep -E '^\s*iface\s' | grep -Ev '^\s*iface\s+lo\s' || true)
if [ -f "$IFC" ] && [ -z "$SET_UP" ]; then
  for d in "$SYSNET"/*; do
    n=$(basename "$d")
    [ -e "$d/device" ] && [ ! -e "$d/wireless" ] || continue
    case "$n" in lo|docker*|veth*|br-*|virbr*|tun*|tap*|wg*|bond*) continue ;; esac
    printf '\nallow-hotplug %s\niface %s inet dhcp\niface %s inet6 auto\n' "$n" "$n" "$n" >> "$IFC"
    echo "    network port $n: DHCP"
  done
fi

# Installed before the rename (as Cynthology): move it to the new names first, keeping every setting
# (rootfs/usr/lib/cairnstone/rename-migrate; rollback moves it back for a release from before)
if [ -d /opt/cynthology ] && [ ! -L /opt/cynthology ] && [ ! -e /var/lib/cairnstone/.renamed ]; then
  echo "==> Moving this NAS from its old name (Cynthology) to Cairnstone NAS"
  # if this install stops before the move is complete, it is undone, so going back to the version
  # installed now (the updater does that by itself) finds everything under the old name
  trap 'rc=$?; if [ $rc != 0 ]; then echo "==> Install failed - moving back to the old name"; python3 "$SRC/rootfs/usr/lib/cairnstone/rename-migrate" back "$SRC" || true; fi' EXIT
  RENAMED=1
  python3 "$SRC/rootfs/usr/lib/cairnstone/rename-migrate" before "$SRC"
fi
echo "==> Installing Cairnstone NAS to $DEST"
mkdir -p "$DEST" /var/lib/cairnstone /etc/exports.d
# state (keys, passwords, configs): only root can list it; nginx may pass through to acme/
chmod 711 /var/lib/cairnstone && chown root:root /var/lib/cairnstone
# files are installed root-owned and not writable by others, whatever the unpacked tarball had
RS="rsync -a --no-owner --no-group --chmod=Dgo-w,Fgo-w"
$RS --delete --exclude .cyn-state --exclude __pycache__ "$SRC/backend" "$SRC/frontend" "$SRC/catalog" "$DEST/"
$RS --keep-dirlinks "$SRC/rootfs/" /
# repair: the DHCP blocks earlier updates appended again and again (see above) - keep the first, and none for a
# port that is set up already; the old file is kept as interfaces.cyn-before-tidy
if [ -f "$IFC" ]; then
  PYTHONPATH="$DEST/backend" python3 -c 'import sys; from cairnstone.netfallback import tidy_file; tidy_file(sys.argv[1])' "$IFC" || true
fi
# repair: older installers (run from a user's own git clone) copied that user's ownership onto
# system folders such as / and /etc. Every folder we install into belongs to root.
(cd "$SRC/rootfs" && find . -type d) | while read -r d; do
  t="/${d#./}"
  if [ -d "$t" ] && [ ! -L "$t" ] && [ "$(stat -c %u "$t")" != 0 ]; then chown root:root "$t" && echo "fixed owner of $t"; fi
done
install -m 755 "$SRC/get.sh" /usr/lib/cairnstone/get.sh   # used by "cairnstone update" and the Update page
# The update-channel switcher's own copy (rootfs/usr/lib/cairnstone/channel): a branch made before channels
# existed replaces get.sh with an older one but doesn't know this file - so the way back always works.
if grep -q 'CYN_BRANCH' "$SRC/get.sh"; then install -m 755 "$SRC/get.sh" /usr/lib/cairnstone/channel-get.sh; fi

apt-get clean || true   # (downloaded .deb files: 90cairnstone stops keeping them from now on)
# thumbnails cached before 1.4.1 may show pictures from encrypted folders: clear the cache once (Photos rebuilds it)
[ -e /var/lib/cairnstone/.thumbs-cleared-1.4.1 ] || { rm -rf /var/lib/cairnstone/thumbs; mkdir -p /var/lib/cairnstone; touch /var/lib/cairnstone/.thumbs-cleared-1.4.1; }
echo "==> Configuring services"
getent group cairnstone-admin >/dev/null || groupadd cairnstone-admin
getent group synocommunity >/dev/null || groupadd -r synocommunity
# the installing user (or, from the ISO, the first user created) becomes a Cairnstone admin
# Who becomes the Cairnstone administrator: the user who ran sudo - or, when the installer runs as root
# (root password set during the Debian install, then `su`), the first regular account on the system.
ADMIN_USER="${SUDO_USER:-}"
if [ -z "$ADMIN_USER" ] || [ "$ADMIN_USER" = root ]; then
  ADMIN_USER=$(awk -F: '$3>=1000 && $3<60000 && $7 !~ /(nologin|false)$/ {print $1; exit}' /etc/passwd)
fi
if [ -n "$ADMIN_USER" ]; then usermod -aG cairnstone-admin,users,sudo "$ADMIN_USER"; fi
# Samba: include the share file Cairnstone manages
touch /etc/samba/cyn-shares.conf
# Global options go right after [global]; the include must be the LAST line, otherwise any
# [global] lines after it would be parsed as options of the last share in the included file.
sed -i -e '/^\s*include = \/etc\/samba\/cyn-shares.conf/d' -e '/^\s*# Cairnstone:/d' -e '/^\s*# Cynthology:/d' \
       -e '/^\s*server min protocol = SMB2_10$/d' -e '/^\s*vfs objects = btrfs$/d' -e '/^\s*map to guest = never$/d' /etc/samba/smb.conf
sed -i -e '/^\s*vfs objects = catia fruit streams_xattr$/d' -e '/^\s*fruit:metadata = stream$/d' -e '/^\s*fruit:model = MacSamba$/d' /etc/samba/smb.conf
# Apple SMB extensions must be on for every share (incl. Debian's [homes]/[printers]) once Time Machine uses them
sed -i '/^\[global\]/a \   # Cairnstone: global options\n   server min protocol = SMB2_10\n   vfs objects = catia fruit streams_xattr\n   fruit:metadata = stream\n   fruit:model = MacSamba' /etc/samba/smb.conf
sed -i 's/^\(\s*\)map to guest = .*/\1map to guest = never/' /etc/samba/smb.conf   # no anonymous fallback
printf '\n# Cairnstone: shared folders (keep this the last line)\ninclude = /etc/samba/cyn-shares.conf\n' >> /etc/samba/smb.conf
sed -i '/^\[homes\]/,/^\[/{s/^\(\s*browseable\s*=\s*\).*/\1no/}' /etc/samba/smb.conf || true
touch /etc/exports.d/cyn.exports
# UPS: NUT runs its event hook as user "nut"; allow exactly that one root helper, nothing else
printf 'nut ALL=(root) NOPASSWD: /usr/lib/cairnstone/ups-event-root\n' > /etc/sudoers.d/cairnstone-ups
chmod 440 /etc/sudoers.d/cairnstone-ups
visudo -cqf /etc/sudoers.d/cairnstone-ups || rm -f /etc/sudoers.d/cairnstone-ups
# Snapshot replication receiver: user "cynrepl" may only run the receive helper (keys get a forced command)
id -u cynrepl >/dev/null 2>&1 || useradd -r -m -d /var/lib/cynrepl -s /bin/sh cynrepl
passwd -l cynrepl >/dev/null 2>&1 || true
# thumbnails are decoded by this account, never by root (see backend preview.py)
id cyn-thumb >/dev/null 2>&1 || useradd -r -M -d /nonexistent -s /usr/sbin/nologin cyn-thumb
install -d -m 700 -o cynrepl -g cynrepl /var/lib/cynrepl/.ssh
touch /var/lib/cynrepl/.ssh/authorized_keys && chown cynrepl:cynrepl /var/lib/cynrepl/.ssh/authorized_keys && chmod 600 /var/lib/cynrepl/.ssh/authorized_keys
printf 'cynrepl ALL=(root) NOPASSWD: /usr/lib/cairnstone/repl-receive\n' > /etc/sudoers.d/cairnstone-repl
chmod 440 /etc/sudoers.d/cairnstone-repl
visudo -cqf /etc/sudoers.d/cairnstone-repl || rm -f /etc/sudoers.d/cairnstone-repl
# /etc/issue shows the web address(es) on the console (refreshed at boot and after network changes)
/usr/lib/cairnstone/update-issue || true
cp "$SRC"/systemd/cairnstone-* "$SRC"/systemd/cyn-usb* "$SRC"/systemd/cyn-cam@.service /etc/systemd/system/
cat "$SRC/VERSION" 2>/dev/null > /etc/cairnstone-release || echo "Cairnstone dev" > /etc/cairnstone-release
# channel, branch and commit of this build (written by get.sh; comes back with a rollback)
[ -f "$SRC/BUILD" ] && install -m 644 "$SRC/BUILD" /etc/cairnstone-build.json

udevadm control --reload-rules 2>/dev/null || true
install -d -m 755 /etc/target   # (the kernel's iSCSI target looks for it at start-up: "db_root: cannot open: /etc/target")
# card readers already plugged in: look for cards going in/out now, not only after a restart (udev rule does it later)
for d in /sys/block/sd*; do
  [ "$(cat "$d/removable" 2>/dev/null)" = 1 ] && readlink -f "$d" | grep -q /usb && [ -w "$d/events_poll_msecs" ] && echo 2000 > "$d/events_poll_msecs" 2>/dev/null || true
done
if [ -n "${RENAMED:-}" ]; then
  python3 /usr/lib/cairnstone/rename-migrate after
  trap - EXIT                 # (from here on a failed update is undone by the rollback, which knows both names)
elif [ -e /var/lib/cairnstone/.renamed ]; then
  python3 /usr/lib/cairnstone/rename-migrate tidy || true    # (an old folder that was still in use last time)
fi
if [ "$CHROOT" = 1 ]; then
  systemctl enable cairnstone-ui cairnstone-snapshots.timer cairnstone-health.timer cairnstone-backup.timer cairnstone-pkgupdate.timer cairnstone-repl.timer cairnstone-scrub.timer cairnstone-ddns.timer cairnstone-cloudsync.timer cairnstone-m365.timer cairnstone-vmware.timer cairnstone-antivirus.timer cairnstone-pcbackup.timer cairnstone-surveillance.timer cairnstone-search.timer cairnstone-photos.timer cairnstone-autoupdate.timer cairnstone-shield.timer cairnstone-issue cairnstone-netfallback cairnstone-vmports cairnstone-firewall cairnstone-unlock cairnstone-power cairnstone-volumes rtslib-fb-targetctl ssh smbd avahi-daemon docker
  systemctl enable wsdd2 2>/dev/null || systemctl enable wsdd 2>/dev/null || true
elif [ "$NOSYSTEMD" != 1 ]; then
  systemctl daemon-reload
  sysctl -q --system >/dev/null 2>&1 || true   # (e.g. no core dumps, /etc/sysctl.d/50-cairnstone-nocore.conf)
  systemctl daemon-reexec 2>/dev/null || true    # (systemd picks up /etc/systemd/system.conf.d)
  systemctl restart systemd-journald 2>/dev/null || true   # (log size limit)
  for m in /sys/block/md*; do [ -e "$m/md/stripe_cache_size" ] && /usr/lib/cairnstone/md-tune "$(basename "$m")"; done
  for h in /sys/class/scsi_host/host*/link_power_management_policy; do { [ -w "$h" ] && echo max_performance > "$h"; } 2>/dev/null || true; done   # (virtual controllers refuse it)
  systemctl enable --now cairnstone-ui cairnstone-snapshots.timer cairnstone-health.timer cairnstone-backup.timer cairnstone-pkgupdate.timer cairnstone-repl.timer cairnstone-scrub.timer cairnstone-ddns.timer cairnstone-cloudsync.timer cairnstone-m365.timer cairnstone-vmware.timer cairnstone-antivirus.timer cairnstone-pcbackup.timer cairnstone-surveillance.timer cairnstone-search.timer cairnstone-photos.timer cairnstone-autoupdate.timer cairnstone-shield.timer cairnstone-issue cairnstone-netfallback cairnstone-vmports cairnstone-firewall cairnstone-unlock cairnstone-power cairnstone-volumes rtslib-fb-targetctl ssh smbd avahi-daemon docker
  systemctl restart cairnstone-ui   # pick up new code when upgrading
  # the console on the NAS's own screen (getty@tty1 drop-in): new code - unless someone is logged in there
  who 2>/dev/null | awk '{print $2}' | grep -qx tty1 || systemctl restart getty@tty1 2>/dev/null || true
  sshd -t 2>/dev/null && systemctl reload ssh 2>/dev/null || true   # (our sshd_config.d drop-in)
  systemctl try-restart cairnstone-webdav 2>/dev/null || true       # (only if WebDAV is on)
  # once: running web servers and packages pick up "can't see other accounts' processes" (cairnstone-procs.conf)
  for u in php8.4-fpm php8.3-fpm apache2 nginx $(systemctl list-units --plain --no-legend 'cyn-pkg-*.service' 2>/dev/null | awk '{print $1}'); do
    [ "$(systemctl show -p ProtectProc --value "$u" 2>/dev/null)" = invisible ] || continue
    cg=$(systemctl show -p ControlGroup --value "$u" 2>/dev/null)
    pid=$(head -n1 "/sys/fs/cgroup$cg/cgroup.procs" 2>/dev/null)     # (any process of it: packages have no main one)
    [ -n "$cg" ] && [ -n "$pid" ] || continue                        # (not running: it gets it when it starts)
    grep -q "hidepid=invisible" "/proc/$pid/mountinfo" 2>/dev/null || systemctl try-restart "$u" 2>/dev/null || true
  done
  systemctl enable --now wsdd2 2>/dev/null || systemctl enable --now wsdd 2>/dev/null || true
fi
# keep this release's own installer (for "go back to this version" after a later update - see rollback)
if [ -f "$SRC/VERSION" ]; then
  install -d -m 700 /var/lib/cairnstone-releases
  tar czf /var/lib/cairnstone-releases/installed-src.tar.gz.new -C "$SRC" --exclude=./.git . \
    && mv /var/lib/cairnstone-releases/installed-src.tar.gz.new /var/lib/cairnstone-releases/installed-src.tar.gz
fi
IP=$(hostname -I 2>/dev/null | awk '{print $1}')
echo
echo "Cairnstone NAS installed.  Open  https://${IP:-<this-box>}:5001  (or http://${IP:-<this-box>}:5000)"
if [ -n "$ADMIN_USER" ]; then
  echo "Sign in as '$ADMIN_USER' (administrator). The browser warns once about the self-signed certificate - that is expected."
else
  echo "No regular user account found. Create one (adduser NAME), then: usermod -aG cairnstone-admin NAME"
fi
# first install from a terminal: a restart starts every service clean and brings up the console on the screen
if [ "$FRESH" = 1 ] && [ "$CHROOT" != 1 ] && [ "$NOSYSTEMD" != 1 ] && [ -z "${CYN_NO_RESTART_PROMPT:-}" ] && { : < /dev/tty; } 2>/dev/null; then
  echo
  echo "A restart finishes the install: every service starts clean, and the NAS's own screen shows the Cairnstone NAS console."
  printf "Restart now? [Y/n] " > /dev/tty
  read -r a < /dev/tty || a=n
  case "$a" in
    n|N|no|No|NO) echo "Restart later with: sudo reboot" ;;
    *) echo "Restarting ..."; systemctl reboot ;;
  esac
fi
