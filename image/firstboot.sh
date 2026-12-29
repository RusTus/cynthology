#!/bin/bash
# First start of a ready-to-boot Cairnstone image (image/build-img.sh): the system grows to fill its disk, gets its
# own identity (SSH host keys; systemd makes the machine id) and every wired port asks for an address (DHCP).
# Runs once, before the network and the web interface come up.
set -u
DONE=/var/lib/cairnstone/firstboot-done
[ -e "$DONE" ] && exit 0
log() { echo "cairnstone-firstboot: $*"; }

# 1. the system partition fills the stick/SSD it was written to (the image is only a few GB)
ROOTDEV=$(findmnt -no SOURCE /)
PK=$(lsblk -no PKNAME "$ROOTDEV" 2>/dev/null | head -n1)
PART=$(cat "/sys/class/block/$(basename "$ROOTDEV")/partition" 2>/dev/null)
if [ -n "$PK" ] && [ -n "$PART" ]; then
  if growpart "/dev/$PK" "$PART"; then resize2fs "$ROOTDEV" && log "system partition grown to fill /dev/$PK"
  else log "system partition already fills /dev/$PK (or could not grow)"; fi
fi

# 2. its own SSH host keys (every copy of the image would otherwise share them)
rm -f /etc/ssh/ssh_host_*key*
ssh-keygen -A && log "new SSH host keys"

# 3. network: every wired port on DHCP - change it later in Control Panel > Network
udevadm settle -t 30 2>/dev/null || true      # (ports have their final names - enp1s0, not eth0)
if ! grep -qE '^(auto|allow-hotplug) +[^l]' /etc/network/interfaces 2>/dev/null; then
  {
    printf '# This file describes the network interfaces available on your system\n'
    printf '# and how to activate them. For more information, see interfaces(5).\n\n'
    printf 'source /etc/network/interfaces.d/*\n\n# The loopback network interface\nauto lo\niface lo inet loopback\n'
    for n in /sys/class/net/*; do
      name=$(basename "$n")
      [ -e "$n/device" ] || continue          # (real ports only: not lo, bridges, docker)
      [ -d "$n/wireless" ] && continue        # (Wi-Fi isn't supported)
      [ "$(cat "$n/type" 2>/dev/null)" = 1 ] || continue
      printf '\n# Wired port %s\nallow-hotplug %s\niface %s inet dhcp\n' "$name" "$name" "$name"
      log "port $name: DHCP" >&2              # (stdout is the file being written)
      UP="${UP:-} $name"
    done
  } > /etc/network/interfaces.new && mv /etc/network/interfaces.new /etc/network/interfaces
  # (the ports were announced before this file had them - "allow-hotplug" only acts on that announcement:
  #  bring them up now, as later starts will by themselves)
  for name in ${UP:-}; do systemctl --no-block start "ifup@$name.service" 2>/dev/null || true; done
fi

mkdir -p "$(dirname "$DONE")"
date -Is > "$DONE"
