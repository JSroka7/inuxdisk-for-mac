#!/bin/sh
# Runs once in the live Alpine system: installs the helper VM onto /dev/vda.
# Usage: install.sh SHARED_DIR
set -eux

shared=$1
target=/mnt
mirror=https://dl-cdn.alpinelinux.org/alpine/v3.25

printf '%s\n' "$mirror/main" "$mirror/community" >/etc/apk/repositories
apk add --update-cache e2fsprogs
modprobe ext4
mkfs.ext4 -q -F /dev/vda
mount -t ext4 /dev/vda "$target"

mkdir -p "$target/etc/apk" "$target/etc/mkinitfs" "$target/proc" "$target/dev"
cp -r /etc/apk/keys /etc/apk/repositories "$target/etc/apk/"
echo 'features="base ext4 virtio"' >"$target/etc/mkinitfs/mkinitfs.conf"
mount -t proc proc "$target/proc"
mount --bind /dev "$target/dev"

apk --root "$target" --initdb add \
    alpine-base linux-virt blkid cryptsetup lvm2 mdadm samba-server samba-common-tools
rm -rf "$target"/boot/dtbs*
chroot "$target" adduser -D -H -s /sbin/nologin linuxdisk
install -m 755 "$shared/init" "$target/sbin/linuxdisk-init"
install -m 644 "$shared/smb.conf" "$target/etc/samba/smb.conf"
chroot "$target" mkinitfs "$(ls "$target/lib/modules")"
cp "$target/boot/vmlinuz-virt" "$target/boot/initramfs-virt" "$shared/"

umount "$target/proc" "$target/dev" "$target"
sync
