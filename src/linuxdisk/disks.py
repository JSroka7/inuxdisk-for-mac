"""Discover partitions on external disks via ``diskutil``."""

from __future__ import annotations

import plistlib
import re
import subprocess
from dataclasses import dataclass
from typing import Any

from linuxdisk.errors import LinuxDiskError

# GPT partition type GUIDs, which is what older macOS versions report.
_LINUX_TYPE_GUIDS = {
    "0FC63DAF-8483-4772-8E79-3D69D8477DE4",  # filesystem data
    "933AC7E1-2EB4-4F13-B844-0E14E2AEF915",  # /home
    "4F68BCE3-E8CD-4DB1-96E7-FBCAF984B709",  # root (x86-64)
    "B921B045-1DF0-41C3-AF44-4C6F280D3FAE",  # root (arm64)
    "CA7D7CCB-63ED-4C53-861C-1742536059CC",  # LUKS
    "E6D6D379-F507-44C2-A23C-238F2A3DF928",  # LVM
    "A19D880F-05FC-4D3B-A006-743F0F84911E",  # RAID
}


@dataclass(frozen=True)
class Partition:
    identifier: str
    content: str
    size: int
    name: str = ""

    @property
    def is_linux(self) -> bool:
        if self.content.upper() in _LINUX_TYPE_GUIDS:
            return True
        return self.content.startswith("Linux") and "swap" not in self.content.lower()

    def __str__(self) -> str:
        kind = "Linux" if self.content.upper() in _LINUX_TYPE_GUIDS else self.content
        return f"{self.identifier:10} {self.size / 1e9:8.1f} GB  {kind}  {self.name}".rstrip()


def normalize_identifier(value: str) -> str:
    """Turn ``/dev/disk5s6``, ``rdisk5s6`` or ``disk5s6`` into ``disk5s6``."""
    match = re.fullmatch(r"(?:/dev/)?r?(disk\d+(?:s\d+)?)", value)
    if not match:
        raise LinuxDiskError(f"'{value}' is not a disk identifier; expected something like disk5s6")
    return match.group(1)


def list_external_partitions() -> list[Partition]:
    disks = _diskutil("list", "-plist", "external")["AllDisksAndPartitions"]
    entries = [entry for disk in disks for entry in disk.get("Partitions") or [disk]]
    return [
        Partition(
            identifier=entry["DeviceIdentifier"],
            content=entry.get("Content") or "Unknown",
            size=entry.get("Size", 0),
            name=entry.get("VolumeName", ""),
        )
        for entry in entries
    ]


def ensure_external(identifier: str) -> None:
    """Refuse missing disks and the Mac's own internal storage."""
    try:
        info = _diskutil("info", "-plist", identifier)
    except subprocess.CalledProcessError:
        raise LinuxDiskError(f"{identifier} does not exist") from None
    if info.get("Internal") and info.get("BusProtocol") != "Disk Image":
        raise LinuxDiskError(f"{identifier} is an internal disk; only external disks are supported")


def _diskutil(*args: str) -> dict[str, Any]:
    result = subprocess.run(["diskutil", *args], capture_output=True, check=True)
    return plistlib.loads(result.stdout)
