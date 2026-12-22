import unittest
from pathlib import Path
from unittest import mock

from linuxdisk import qemu


class SessionCommandTest(unittest.TestCase):
    def setUp(self):
        with mock.patch.object(qemu, "find_executable", side_effect=lambda name: name):
            command = qemu.session_command(Path("/tmp/nbd.sock"), Path("/tmp/control.sock"), 1234)
        self.options = " ".join(command)

    def test_attaches_the_disk_read_only(self):
        self.assertIn("server.path=/tmp/nbd.sock,node-name=disk,read-only=on", self.options)

    def test_never_modifies_the_system_image(self):
        self.assertIn("snapshot=on", self.options)

    def test_isolates_the_network(self):
        self.assertIn("restrict=on", self.options)
        self.assertIn("hostfwd=tcp:127.0.0.1:1234-", self.options)


if __name__ == "__main__":
    unittest.main()
