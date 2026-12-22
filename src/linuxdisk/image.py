"""Build the helper VM's system image from the official Alpine Linux ISO."""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import tempfile
import threading
import urllib.request
from pathlib import Path
from typing import Callable

from linuxdisk import paths, qemu
from linuxdisk.errors import LinuxDiskError

ISO_URL = (
    "https://dl-cdn.alpinelinux.org/alpine/v3.25/releases/aarch64/alpine-virt-3.25.1-aarch64.iso"
)
ISO_SHA256 = "cf1d3e11b10a910f56c09f5c72209f895ad568cc1bf05518958c3d1675bd4ebd"
BOOT_FILES = (paths.KERNEL.name, paths.INITRAMFS.name)
BUILD_TIMEOUT = 600

_MOUNT_SHARED = (
    "mkdir -p /tmp/shared; modprobe 9pnet_virtio; "
    "mount -t 9p -o trans=virtio,version=9p2000.L shared /tmp/shared"
)


class SerialConsole:
    """Drive a VM through its serial console."""

    def __init__(self, command: list[str], log: Path, timeout: float) -> None:
        self._log = log.open("wb")
        self._output = b""
        self._process = subprocess.Popen(
            command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self._log
        )
        self._watchdog = threading.Timer(timeout, self._process.kill)
        self._watchdog.start()

    def __enter__(self) -> SerialConsole:
        return self

    def __exit__(self, *_: object) -> None:
        self._process.kill()
        self._process.communicate()
        self._watchdog.cancel()
        self._log.close()

    def send(self, line: str) -> None:
        assert self._process.stdin
        self._process.stdin.write(f"{line}\n".encode())
        self._process.stdin.flush()

    def expect(self, *markers: str) -> str:
        """Wait until one of ``markers`` is printed and return it."""
        assert self._process.stdout
        while True:
            for marker in markers:
                _, found, rest = self._output.partition(marker.encode())
                if found:
                    self._output = rest
                    return marker
            chunk = os.read(self._process.stdout.fileno(), 4096)
            if not chunk:
                raise LinuxDiskError(f"the VM exited unexpectedly; see {self._log.name}")
            self._log.write(chunk)
            self._output += chunk

    def run(self, command: str) -> None:
        # The quotes keep the echoed command line from matching the markers.
        self.send(f"{command} && echo RESULT_'OK' || echo RESULT_'FAILED'")
        if self.expect("RESULT_OK", "RESULT_FAILED") != "RESULT_OK":
            raise LinuxDiskError(f"a command in the VM failed; see {self._log.name}")


def build(report: Callable[[str], None]) -> None:
    """Create or replace the system image."""
    paths.IMAGE_DIR.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=paths.IMAGE_DIR, prefix="build-") as temporary:
        work_dir = Path(temporary)
        iso = work_dir / "alpine.iso"
        report("Downloading Alpine Linux...")
        _download_iso(iso)
        report("Building the helper VM...")
        _install(work_dir, iso)
        for name in (*BOOT_FILES, paths.SYSTEM_IMAGE.name):
            os.replace(work_dir / name, paths.IMAGE_DIR / name)


def _download_iso(target: Path) -> None:
    try:
        with urllib.request.urlopen(ISO_URL, timeout=30) as response, target.open("wb") as file:
            shutil.copyfileobj(response, file)
    except OSError as error:
        raise LinuxDiskError(f"could not download Alpine Linux: {error}") from error
    if hashlib.sha256(target.read_bytes()).hexdigest() != ISO_SHA256:
        raise LinuxDiskError("the Alpine Linux download has an unexpected checksum")


def _install(work_dir: Path, iso: Path) -> None:
    live_dir, shared_dir = work_dir / "live", work_dir / "shared"
    live_dir.mkdir()
    shutil.copytree(paths.GUEST_DIR, shared_dir)
    subprocess.run(
        ["bsdtar", "-xf", iso, "-C", live_dir, "--strip-components=1"]
        + [f"boot/{name}" for name in BOOT_FILES],
        check=True,
    )
    system_image = work_dir / paths.SYSTEM_IMAGE.name
    subprocess.run(
        [qemu.find_executable("qemu-img"), "create", "-q", "-f", "qcow2", system_image, "2G"],
        check=True,
    )
    kernel, initramfs = (live_dir / name for name in BOOT_FILES)
    command = [
        *qemu.base_command(kernel, initramfs, "modules=loop,squashfs,virtio_blk", memory_mb=1024),
        *("-drive", f"if=virtio,format=qcow2,file={system_image}"),
        *("-drive", f"if=virtio,format=raw,readonly=on,file={iso}"),
        *("-nic", "user,model=virtio-net-pci"),
        *("-virtfs", f"local,path={shared_dir},mount_tag=shared,security_model=none"),
    ]
    with SerialConsole(command, paths.IMAGE_DIR / "build.log", BUILD_TIMEOUT) as console:
        console.expect("login:")
        console.send("root")
        console.expect("~#")
        console.run("ip link set eth0 up; udhcpc -q -i eth0")
        console.run(f"{_MOUNT_SHARED} && sh /tmp/shared/install.sh /tmp/shared")
    for name in BOOT_FILES:
        os.replace(shared_dir / name, work_dir / name)
