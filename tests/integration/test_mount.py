"""Mount practice disks of every supported kind at once and verify their contents.

Requires Apple Silicon, QEMU and a finished ``linuxdisk setup``. The disks are
attached writable and the test asserts that their images stay byte-identical.
"""

import hashlib
import os
import shutil
import subprocess
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from linuxdisk import paths, qemu, session
from linuxdisk.image import SerialConsole

KINDS = ("ext4", "btrfs", "xfs", "lvm", "luks")
PASSPHRASES = ("wrong", "test-passphrase")


def sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as file:
        while chunk := file.read(1 << 20):
            digest.update(chunk)
    return digest.hexdigest()


def create_disks(directory):
    images = {kind: directory / f"{kind}.img" for kind in KINDS}
    for image in images.values():
        with image.open("wb") as file:
            file.truncate(800 * 1024 * 1024)
    shutil.copy(Path(__file__).with_name("create_disks.sh"), directory)
    cmdline = "root=/dev/vda rootfstype=ext4 modules=ext4,virtio_blk init=/bin/sh"
    system = f"if=virtio,format=qcow2,snapshot=on,file={paths.SYSTEM_IMAGE}"
    command = [
        *qemu.base_command(paths.KERNEL, paths.INITRAMFS, cmdline, memory_mb=2560),
        *("-drive", system),
        *(arg for i in images.values() for arg in ("-drive", f"if=virtio,format=raw,file={i}")),
        *("-nic", "user,model=virtio-net-pci"),
        *("-virtfs", f"local,path={directory},mount_tag=shared,security_model=none"),
    ]
    with SerialConsole(command, directory / "create.log", timeout=120) as console:
        console.expect("~ #")
        console.run(
            "mount -o remount,rw /; mount -t proc proc /proc; mkdir -p /run/shared; "
            "modprobe 9pnet_virtio; "
            "mount -t 9p -o trans=virtio,version=9p2000.L shared /run/shared"
        )
        console.run("sh /run/shared/create_disks.sh")
    return images


def attach(image):
    command = ["hdiutil", "attach", "-nomount", "-imagekey", "diskimage-class=CRawDiskImage", image]
    output = subprocess.run(command, capture_output=True, text=True, check=True).stdout
    return output.split()[0].replace("/dev/", "")


class MountTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        directory = tempfile.TemporaryDirectory(prefix="linuxdisk-test-")
        cls.addClassCleanup(directory.cleanup)
        cls.images = create_disks(Path(directory.name))
        cls.checksums = {kind: sha256(image) for kind, image in cls.images.items()}
        cls.identifiers = {}
        for kind, image in cls.images.items():
            identifier = cls.identifiers[kind] = attach(image)
            cls.addClassCleanup(subprocess.run, ["hdiutil", "detach", "-quiet", identifier])
        cls.addClassCleanup(cls.stop_all)
        with ThreadPoolExecutor() as pool:
            cls.mounts = dict(zip(KINDS, pool.map(cls.mount, KINDS)))

    @classmethod
    def mount(cls, kind):
        passphrases = iter(PASSPHRASES)
        started = session.start(cls.identifiers[kind], lambda: next(passphrases), lambda _: None)
        return Path(started.mount_point)

    @classmethod
    def stop_all(cls):
        active = session.active_sessions()
        for identifier in cls.identifiers.values():
            if identifier in active:
                active[identifier].stop()

    def test_1_contents(self):
        roots = {**self.mounts, "lvm": self.mounts["lvm"] / "home"}
        for kind, root in roots.items():
            with self.subTest(kind):
                note = root / "home/jožko/Čučoriedky ľšťžý/poznámka.txt"
                self.assertEqual(note.read_text(), "ahoj žltý kôň\n")
                self.assertEqual((root / "private/secret.txt").read_text(), "secret\n")
                self.assertIn("a:b?.txt", os.listdir(root / "home"))
                expected = (root / "large.sha256").read_text().split()[0]
                self.assertEqual(sha256(root / "large.bin"), expected)

    def test_2_lvm_volumes_are_separate_folders(self):
        self.assertEqual({"home", "root"}, set(os.listdir(self.mounts["lvm"])))

    def test_3_writes_are_refused(self):
        for kind, root in self.mounts.items():
            with self.subTest(kind), self.assertRaises(OSError):
                (root / "new.txt").write_text("must fail")

    def test_4_disks_are_unchanged_after_unmounting(self):
        self.stop_all()
        for kind, image in self.images.items():
            with self.subTest(kind):
                self.assertFalse(self.mounts[kind].exists())
                self.assertEqual(sha256(image), self.checksums[kind])


if __name__ == "__main__":
    unittest.main()
