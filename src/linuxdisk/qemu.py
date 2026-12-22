"""QEMU command lines for the helper VM."""

from __future__ import annotations

import shutil
from pathlib import Path

from linuxdisk import paths
from linuxdisk.errors import LinuxDiskError

GUEST_ADDRESS = "10.0.2.15"
SMB_PORT = 445


def find_executable(name: str) -> str:
    executable = shutil.which(name) or shutil.which(name, path="/opt/homebrew/bin")
    if not executable:
        raise LinuxDiskError(f"{name} not found; install it with: brew install qemu")
    return executable


def base_command(kernel: Path, initramfs: Path, cmdline: str, memory_mb: int) -> list[str]:
    return [
        find_executable("qemu-system-aarch64"),
        *("-machine", "virt", "-accel", "hvf", "-cpu", "host"),
        *("-smp", "2", "-m", str(memory_mb)),
        *("-display", "none", "-monitor", "none", "-serial", "stdio", "-no-reboot"),
        *("-kernel", str(kernel), "-initrd", str(initramfs)),
        *("-append", f"console=ttyAMA0 quiet {cmdline}"),
    ]


def session_command(nbd_socket: Path, control_socket: Path, smb_port: int) -> list[str]:
    """Command that boots the helper VM with the user's disk attached."""
    cmdline = "root=/dev/vda rootfstype=ext4 modules=ext4,virtio_blk init=/sbin/linuxdisk-init"
    network = (
        "user,model=virtio-net-pci,restrict=on,"
        f"hostfwd=tcp:127.0.0.1:{smb_port}-{GUEST_ADDRESS}:{SMB_PORT}"
    )
    return [
        # Unlocking LUKS2 (Argon2) can need more than 1 GB; unused memory is not allocated.
        *base_command(paths.KERNEL, paths.INITRAMFS, cmdline, memory_mb=2560),
        # /dev/vda: the system image; changes are discarded on shutdown.
        *("-drive", f"if=none,id=system,format=qcow2,snapshot=on,file={paths.SYSTEM_IMAGE}"),
        *("-device", "virtio-blk-pci,drive=system,addr=0x5"),
        # /dev/vdb: the user's disk.
        "-blockdev",
        f"driver=nbd,server.type=unix,server.path={nbd_socket},node-name=disk,read-only=on",
        *("-device", "virtio-blk-pci,drive=disk,addr=0x6"),
        # No outbound network access; SMB is reachable from this Mac only.
        *("-nic", network),
        *("-device", "virtio-serial-pci"),
        *("-chardev", f"socket,id=control,path={control_socket},server=on,wait=off"),
        *("-device", "virtserialport,chardev=control,name=linuxdisk"),
    ]
