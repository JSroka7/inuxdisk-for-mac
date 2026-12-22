"""Locations of bundled files and per-user state."""

from pathlib import Path

PACKAGE_DIR = Path(__file__).resolve().parent
GUEST_DIR = PACKAGE_DIR / "guest"
OPEN_DEVICE_SCRIPT = PACKAGE_DIR / "open_device.pl"
DISK_SERVER_SCRIPT = PACKAGE_DIR / "disk_server.py"

IMAGE_DIR = Path.home() / "Library/Application Support/linuxdisk"
SYSTEM_IMAGE = IMAGE_DIR / "system.qcow2"
KERNEL = IMAGE_DIR / "vmlinuz-virt"
INITRAMFS = IMAGE_DIR / "initramfs-virt"

SESSIONS_DIR = Path.home() / "Library/Caches/linuxdisk"
