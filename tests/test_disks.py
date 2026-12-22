import unittest
from unittest import mock

from linuxdisk import disks
from linuxdisk.disks import Partition
from linuxdisk.errors import LinuxDiskError


class NormalizeIdentifierTest(unittest.TestCase):
    def test_accepts_common_spellings(self):
        for value in ("disk5s6", "rdisk5s6", "/dev/disk5s6", "/dev/rdisk5s6"):
            self.assertEqual(disks.normalize_identifier(value), "disk5s6")
        self.assertEqual(disks.normalize_identifier("disk5"), "disk5")

    def test_rejects_anything_else(self):
        for value in ("", "sda1", "disk", "disk5s6/../disk0", "disk5s6\n", "-disk5"):
            with self.subTest(value), self.assertRaises(LinuxDiskError):
                disks.normalize_identifier(value)


class PartitionTest(unittest.TestCase):
    def test_recognizes_linux_partitions(self):
        for content in (
            "Linux",
            "Linux Filesystem",
            "Linux_LVM",
            "0FC63DAF-8483-4772-8E79-3D69D8477DE4",
        ):
            with self.subTest(content):
                self.assertTrue(Partition("disk5s6", content, 0).is_linux)

    def test_ignores_other_partitions(self):
        for content in ("EFI", "Linux Swap", "Linux_Swap", "Apple_APFS", "Unknown"):
            with self.subTest(content):
                self.assertFalse(Partition("disk5s6", content, 0).is_linux)


class ListExternalPartitionsTest(unittest.TestCase):
    def test_lists_partitions_and_unpartitioned_disks(self):
        listing = {
            "AllDisksAndPartitions": [
                {
                    "DeviceIdentifier": "disk5",
                    "Partitions": [
                        {"DeviceIdentifier": "disk5s1", "Content": "EFI", "Size": 1},
                        {"DeviceIdentifier": "disk5s2", "Content": "Linux", "Size": 2},
                    ],
                },
                {"DeviceIdentifier": "disk6", "Content": "", "Size": 3},
            ]
        }
        with mock.patch.object(disks, "_diskutil", return_value=listing):
            partitions = disks.list_external_partitions()
        self.assertEqual(
            partitions,
            [
                Partition("disk5s1", "EFI", 1),
                Partition("disk5s2", "Linux", 2),
                Partition("disk6", "Unknown", 3),
            ],
        )


class EnsureExternalTest(unittest.TestCase):
    def check(self, **info):
        with mock.patch.object(disks, "_diskutil", return_value=info):
            disks.ensure_external("disk0s2")

    def test_refuses_internal_disks(self):
        with self.assertRaises(LinuxDiskError):
            self.check(Internal=True, BusProtocol="Apple Fabric")

    def test_allows_external_disks_and_images(self):
        self.check(Internal=False, BusProtocol="USB")
        self.check(Internal=True, BusProtocol="Disk Image")


if __name__ == "__main__":
    unittest.main()
