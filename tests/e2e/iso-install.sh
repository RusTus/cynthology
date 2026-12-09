#!/bin/bash
# Install Debian 13 + Cairnstone from the installer ISO (image/build-iso.sh), unattended, in a VM - then boot the
# installed system and check that Cairnstone runs. What a person does with the ISO, minus the typing: the few
# questions the ISO still asks (user, password, disk) are answered on the kernel command line.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
W=/tmp/iso-e2e
mkdir -p "$W"
ISO="$ROOT/dist/cynthology-amd64.iso"
[ -f "$ISO" ] || ISO_OUT_NAME=cynthology-amd64.iso "$ROOT/image/build-iso.sh" ci
echo "==> kernel and initrd from the ISO"
xorriso -osirrox on -indev "$ISO" -extract /install.amd/vmlinuz "$W/vmlinuz" -extract /install.amd/initrd.gz "$W/initrd.gz" 2>/dev/null
chmod u+w "$W"/vmlinuz "$W"/initrd.gz
rm -f "$W/disk.qcow2"
qemu-img create -f qcow2 "$W/disk.qcow2" 24G >/dev/null
ACCEL=$([ -w /dev/kvm ] && echo "-accel kvm -cpu host" || echo "-accel tcg")
# (the answers the ISO leaves to the person, plus auto/priority so nothing else is asked)
ARGS="auto=true priority=critical file=/cdrom/cynthology/image/preseed.cfg debian-installer/locale=en_US.UTF-8 \
keyboard-configuration/xkb-keymap=us netcfg/choose_interface=auto netcfg/get_hostname=cyniso netcfg/get_domain=local \
passwd/user-fullname=NAS passwd/username=nasadmin passwd/user-password=Passw0rd!iso passwd/user-password-again=Passw0rd!iso \
user-setup/allow-password-weak=true partman-auto/disk=/dev/vda partman-auto/method=regular partman-auto/choose_recipe=atomic \
partman-partitioning/confirm_write_new_label=true partman/choose_partition=finish partman/confirm=true \
partman/confirm_nooverwrite=true partman-lvm/device_remove_lvm=true partman-md/device_remove_md=true \
grub-installer/bootdev=/dev/vda debian-installer/exit/poweroff=true console=ttyS0,115200n8 ---"
echo "==> installing (Debian + Cairnstone) - this takes a while"
timeout 3600 qemu-system-x86_64 -machine q35 $ACCEL -smp 4 -m 4096 -nographic -no-reboot \
  -kernel "$W/vmlinuz" -initrd "$W/initrd.gz" -append "$ARGS" \
  -drive file="$W/disk.qcow2",if=virtio -cdrom "$ISO" \
  -netdev user,id=n0 -device virtio-net,netdev=n0 > "$W/install.log" 2>&1 || { tail -50 "$W/install.log"; exit 1; }
echo "==> booting the installed system"
qemu-system-x86_64 -machine q35 $ACCEL -smp 4 -m 4096 -nographic \
  -drive file="$W/disk.qcow2",if=virtio \
  -netdev user,id=n0,hostfwd=tcp::2223-:22,hostfwd=tcp::5100-:5000 -device virtio-net,netdev=n0 > "$W/boot.log" 2>&1 &
echo $! > "$W/qemu.pid"
for i in $(seq 1 120); do
  code=$(curl -s -o /dev/null -w "%{http_code}" http://127.0.0.1:5100/ || true)
  if [ "$code" = 200 ] || [ "$code" = 302 ] || [ "$code" = 307 ]; then
    echo "==> Cairnstone answers on :5000 (HTTP $code) after the ISO install"; break
  fi
  sleep 5
done
SSH="sshpass -p Passw0rd!iso ssh -p 2223 -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o ConnectTimeout=10 nasadmin@127.0.0.1"
if ! { [ "${code:-}" = 200 ] || [ "${code:-}" = 302 ] || [ "${code:-}" = 307 ]; }; then
  echo "Cairnstone isn't answering - the install log from the VM:"
  $SSH "echo 'Passw0rd!iso' | sudo -S sh -c 'cat /var/log/cairnstone-install.log; echo ---- installer syslog; grep -iE \"in-target|late_command|cynthology\" /var/log/installer/syslog | tail -80'" > "$W/cynthology-install.log" 2>&1 || true
  tail -120 "$W/cynthology-install.log"; echo "--- /etc/issue"; $SSH cat /etc/issue || true
  exit 1
fi
$SSH 'grep -qE "Cairnstone (NAS )?installed" /var/log/cairnstone-install.log && ! grep -q "NOT installed" /etc/issue && systemctl is-active cairnstone-ui' \
  || { $SSH 'sudo -S tail -60 /var/log/cairnstone-install.log' <<< 'Passw0rd!iso' || true; exit 1; }
echo "==> ISO install OK"
kill "$(cat "$W/qemu.pid")" 2>/dev/null || true
