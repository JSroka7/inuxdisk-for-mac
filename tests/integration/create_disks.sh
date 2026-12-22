#!/bin/sh
# Runs in a throwaway VM: formats /dev/vdb to /dev/vdf with sample data.
set -ex

fill() {
    device=$1
    mount "$device" /media
    mkdir -p "/media/home/jožko/Čučoriedky ľšťžý" /media/private
    echo "ahoj žltý kôň" >"/media/home/jožko/Čučoriedky ľšťžý/poznámka.txt"
    echo "special characters" >"/media/home/a:b?.txt"
    echo "secret" >/media/private/secret.txt
    chmod 600 /media/private/secret.txt
    chmod 700 /media/private
    dd if=/dev/urandom of=/media/large.bin bs=1M count=50
    (cd /media && sha256sum large.bin >large.sha256)
    umount /media
}

mkdir -p /run/lock /run/lvm /run/cryptsetup
for module in ext4 btrfs xfs dm_mod dm_crypt; do modprobe "$module"; done
mdev -s
ip link set eth0 up
udhcpc -q -i eth0
apk add e2fsprogs btrfs-progs xfsprogs

mkfs.ext4 -q /dev/vdb
fill /dev/vdb

mkfs.btrfs -q /dev/vdc
fill /dev/vdc

mkfs.xfs -q /dev/vdd
fill /dev/vdd

pvcreate /dev/vde
vgcreate test /dev/vde
for volume in root home; do lvcreate -an -Zn -L 300M -n "$volume" test; done
vgchange -ay --sysinit test
vgmknodes
for volume in root home; do
    mkfs.ext4 -q "/dev/test/$volume"
    fill "/dev/test/$volume"
done
vgchange -an test

printf test-passphrase | cryptsetup luksFormat -q --key-file=- /dev/vdf
printf test-passphrase | cryptsetup open --key-file=- /dev/vdf crypt
mkfs.ext4 -q /dev/mapper/crypt
fill /dev/mapper/crypt
cryptsetup close crypt

# Leave the ext4 disk mounted when the VM is killed to simulate a power failure.
mount /dev/vdb /media
echo "written before the power failure" >/media/last.txt
sync
