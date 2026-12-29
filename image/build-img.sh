#!/bin/bash
# Build the ready-to-boot Cairnstone disk image: Debian 13 with Cairnstone already installed, for writing to a USB
# stick or SSD with Rufus, balenaEtcher or dd. Boots on BIOS and UEFI PCs and needs no screen or keyboard: every wired
# port gets an address by DHCP, the console is also on the first serial port (115200 baud), and the first visit to
# https://<box>:5001 creates the administrator account. The system grows to fill its disk on the first start.
#
# Needs root, mmdebstrap, sgdisk (gdisk), dosfstools, mtools, e2fsprogs, zerofree, xz, a loop device and internet.
# Usage: sudo image/build-img.sh [version]   -> dist/cynthology-<version>-amd64.img.xz (+ .sha256)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
VERSION="${1:-$(git -C "$ROOT" describe --tags --always 2>/dev/null || echo dev)}"
SIZE="${IMG_SIZE:-6G}"
MIRROR="${DEBIAN_MIRROR:-http://deb.debian.org/debian}"
NAME="${IMG_OUT_NAME:-cynthology-$VERSION-amd64.img}"
OUT="$ROOT/dist/$NAME"
[ "$(id -u)" = 0 ] || { echo "Run as root"; exit 1; }
mkdir -p "$ROOT/dist"
WORK="$(mktemp -d)"; MNT="$WORK/root"; LOOP=""

cleanup() {
  set +e
  for m in dev/pts dev proc sys run ""; do mountpoint -q "$MNT/$m" && umount -l "$MNT/$m"; done
  [ -n "$LOOP" ] && losetup -d "$LOOP"
  rm -rf "$WORK"
}
trap cleanup EXIT

echo "==> Disk ($SIZE): BIOS boot, EFI, system"
rm -f "$OUT" "$OUT.xz"
truncate -s "$SIZE" "$OUT"
sgdisk -Z -n1:2048:+1M -t1:ef02 -c1:bios -n2:0:+255M -t2:ef00 -c2:EFI -n3:0:0 -t3:8300 -c3:cairnstone "$OUT" >/dev/null
LOOP=$(losetup -fP --show "$OUT")
partx -a "$LOOP" 2>/dev/null || true
for i in 1 2 3; do                    # (containers without udev: make the partition nodes ourselves)
  [ -b "${LOOP}p$i" ] || { d=$(cat "/sys/block/$(basename "$LOOP")/$(basename "$LOOP")p$i/dev"); mknod "${LOOP}p$i" b "${d%%:*}" "${d##*:}"; }
done
mkfs.vfat -F32 -n EFI "${LOOP}p2" >/dev/null
mkfs.ext4 -q -L cairnstone -O ^orphan_file "${LOOP}p3"
mkdir -p "$MNT"; mount "${LOOP}p3" "$MNT"
mkdir -p "$MNT/boot/efi"

echo "==> Debian 13"
mmdebstrap --variant=important --components="main contrib non-free-firmware" --skip=check/empty \
  --include=linux-image-amd64,systemd-sysv,initramfs-tools,ifupdown,dhcpcd-base,openssh-server,sudo,ca-certificates,curl,rsync,cloud-guest-utils,e2fsprogs,dosfstools,locales,zstd,xz-utils,firmware-realtek,firmware-bnx2,firmware-bnx2x,firmware-misc-nonfree,grub-pc-bin,grub-efi-amd64-bin,grub2-common,efibootmgr \
  trixie "$MNT" "$MIRROR"

for m in dev dev/pts proc sys run; do
  mkdir -p "$MNT/$m"; mount --bind "/$m" "$MNT/$m"
  mount --make-rslave "$MNT/$m"         # (mounts the build machine adds later don't appear in here and block the unmount)
done
in_root() { chroot "$MNT" env -u SUDO_USER -u SUDO_UID -u SUDO_GID -u SUDO_COMMAND DEBIAN_FRONTEND=noninteractive LC_ALL=C.UTF-8 "$@"; }

echo "==> System settings"
echo cairnstone > "$MNT/etc/hostname"
printf '127.0.0.1\tlocalhost\n127.0.1.1\tcairnstone.local cairnstone\n::1\tlocalhost ip6-localhost ip6-loopback\n' > "$MNT/etc/hosts"
cat > "$MNT/etc/fstab" <<EOF
# <file system> <mount point> <type> <options> <dump> <pass>
UUID=$(blkid -s UUID -o value "${LOOP}p3") / ext4 errors=remount-ro 0 1
UUID=$(blkid -s UUID -o value "${LOOP}p2") /boot/efi vfat umask=0077,nofail 0 1
EOF
cat > "$MNT/etc/apt/sources.list" <<EOF
deb http://deb.debian.org/debian trixie main contrib non-free-firmware
deb http://deb.debian.org/debian trixie-updates main contrib non-free-firmware
deb http://security.debian.org/debian-security trixie-security main contrib non-free-firmware
EOF
rm -f "$MNT/etc/apt/sources.list.d/"*.sources "$MNT/etc/apt/sources.list.d/"*.list 2>/dev/null || true
printf 'source /etc/network/interfaces.d/*\n\nauto lo\niface lo inet loopback\n' > "$MNT/etc/network/interfaces"
echo "LANG=C.UTF-8" > "$MNT/etc/default/locale"
ln -sf /usr/share/zoneinfo/Etc/UTC "$MNT/etc/localtime"; echo Etc/UTC > "$MNT/etc/timezone"
# boot menu and messages on the screen AND the first serial port (boxes without a screen: a USB-serial cable)
cat > "$MNT/etc/default/grub" <<'EOF'
GRUB_DEFAULT=0
GRUB_TIMEOUT=3
GRUB_DISTRIBUTOR="Cairnstone NAS (Debian 13)"
GRUB_CMDLINE_LINUX_DEFAULT="quiet"
GRUB_CMDLINE_LINUX="console=tty0 console=ttyS0,115200n8"
GRUB_TERMINAL="console serial"
GRUB_SERIAL_COMMAND="serial --unit=0 --speed=115200"
GRUB_DISABLE_OS_PROBER=true
EOF

echo "==> Cairnstone $VERSION"
mkdir -p "$MNT/opt/cairnstone-src"
git -C "$ROOT" archive --format=tar HEAD | tar x -C "$MNT/opt/cairnstone-src"
echo "$VERSION" > "$MNT/opt/cairnstone-src/VERSION"
git -C "$ROOT" rev-parse HEAD > "$MNT/opt/cairnstone-src/COMMIT" 2>/dev/null || true
cp /etc/resolv.conf "$MNT/etc/resolv.conf"
in_root env CYN_CHROOT=1 bash /opt/cairnstone-src/install.sh
# (install.sh set up the BUILD machine's network ports: the box's own are found on its first start)
printf 'source /etc/network/interfaces.d/*\n\nauto lo\niface lo inet loopback\n' > "$MNT/etc/network/interfaces"
rm -f "$MNT"/etc/network/interfaces.cyn-*
install -m 755 "$ROOT/image/firstboot.sh" "$MNT/usr/lib/cairnstone/firstboot"
install -m 644 "$ROOT/image/cairnstone-firstboot.service" "$MNT/etc/systemd/system/cairnstone-firstboot.service"
in_root systemctl enable cairnstone-firstboot.service
mkdir -p "$MNT/var/lib/cairnstone"; date -Is > "$MNT/var/lib/cairnstone/first-account"   # (the browser makes the admin)

echo "==> Boot loader (BIOS + UEFI)"
in_root grub-install --target=i386-pc --recheck "$LOOP"
# UEFI: the "removable media" loader EFI/BOOT/BOOTX64.EFI, put on the FAT partition with mtools (no vfat mount
# needed - build containers often have none). It finds the system partition by UUID and reads /boot/grub/grub.cfg.
U3=$(blkid -s UUID -o value "${LOOP}p3")
mkdir -p "$MNT/boot/grub/x86_64-efi"
cp "$MNT"/usr/lib/grub/x86_64-efi/*.mod "$MNT"/usr/lib/grub/x86_64-efi/*.lst "$MNT/boot/grub/x86_64-efi/"
printf 'search --no-floppy --fs-uuid --set=root %s\nset prefix=($root)/boot/grub\n' "$U3" > "$MNT/tmp/early.cfg"
in_root grub-mkimage -O x86_64-efi -o /tmp/BOOTX64.EFI -c /tmp/early.cfg -p /boot/grub \
  part_gpt part_msdos ext2 fat search search_fs_uuid normal configfile echo linux gzio all_video efi_gop serial terminal
export MTOOLS_SKIP_CHECK=1
mmd -i "${LOOP}p2" ::/EFI ::/EFI/BOOT
mcopy -i "${LOOP}p2" "$MNT/tmp/BOOTX64.EFI" ::/EFI/BOOT/BOOTX64.EFI
in_root update-initramfs -u -k all
# (grub-mkconfig writes root=UUID only if it can see the UUID link)
[ -e "/dev/disk/by-uuid/$U3" ] || { mkdir -p /dev/disk/by-uuid; ln -sf "${LOOP}p3" "/dev/disk/by-uuid/$U3"; }
in_root update-grub
# (grub-mkconfig names the build machine's loop device if it can't map the disk: always the UUID)
grep -q "root=UUID=" "$MNT/boot/grub/grub.cfg" || { echo "grub.cfg has no root=UUID"; exit 1; }

echo "==> Tidy: nothing of the build machine, nothing that must differ per box"
rm -f "$MNT"/etc/ssh/ssh_host_*                       # (firstboot makes this box's own)
: > "$MNT/etc/machine-id"; rm -f "$MNT/var/lib/dbus/machine-id"    # (systemd makes one on the first start)
rm -f "$MNT/var/lib/systemd/random-seed" "$MNT/etc/resolv.conf"
rm -rf "$MNT/etc/cairnstone/tls" "$MNT/var/lib/cairnstone/tls" 2>/dev/null || true   # (made on the first start)
in_root apt-get clean
rm -rf "$MNT"/var/lib/apt/lists/* "$MNT"/var/log/*.log "$MNT"/var/log/apt/* "$MNT"/tmp/* "$MNT"/root/.bash_history
find "$MNT/var/log" -type f \( -name '*.gz' -o -name '*.1' \) -delete
find "$MNT/var/log/journal" -mindepth 1 -delete 2>/dev/null || true
echo "    used: $(du -shx "$MNT" 2>/dev/null | cut -f1)"

for m in dev/pts dev proc sys run; do umount -R "$MNT/$m" 2>/dev/null || { sleep 2; umount -R "$MNT/$m"; }; done
umount "$MNT"
e2fsck -fy "${LOOP}p3" >/dev/null || [ $? -le 1 ]
zerofree "${LOOP}p3"                                  # (free space compresses to nothing)
losetup -d "$LOOP"; LOOP=""

echo "==> Compressing"
xz -T0 -6 -f "$OUT"
(cd "$ROOT/dist" && sha256sum "$NAME.xz" > "$NAME.xz.sha256")
ls -la "$OUT.xz"
echo "==> $OUT.xz"
