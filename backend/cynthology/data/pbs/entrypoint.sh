#!/bin/sh
# Starts Proxmox Backup Server's two daemons (normally systemd units) in the container.
set -e
[ -e /etc/proxmox-backup/.cyn-init ] || { cp -an /etc/proxmox-backup.dist/. /etc/proxmox-backup/; touch /etc/proxmox-backup/.cyn-init; }
mkdir -p /run/proxmox-backup /var/log/proxmox-backup/api /var/log/proxmox-backup/tasks /var/lib/proxmox-backup
chown -R backup:backup /run/proxmox-backup /var/log/proxmox-backup /var/lib/proxmox-backup /etc/proxmox-backup
chmod 0700 /etc/proxmox-backup
LIB=/usr/lib/x86_64-linux-gnu/proxmox-backup
[ -x $LIB/proxmox-backup-api ] || LIB=$(dirname "$(find /usr/lib -name proxmox-backup-api -type f | head -1)")
$LIB/proxmox-backup-api &
API=$!
for i in $(seq 60); do [ -S /run/proxmox-backup/api.sock ] || [ -e /etc/proxmox-backup/proxy.pem ] && break; sleep 1; done
su -s /bin/sh backup -c "$LIB/proxmox-backup-proxy" &
PROXY=$!
trap 'kill $API $PROXY 2>/dev/null; wait' TERM INT
wait $PROXY
