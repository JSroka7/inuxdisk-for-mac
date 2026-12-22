import contextlib
import errno
import os
import socket
import struct
import tempfile
import threading
import unittest
from unittest import mock

from linuxdisk import disk_server
from linuxdisk.disk_server import Disk, NbdConnection

CONTENT = os.urandom(3 * 4096 + 512)
READ, WRITE, DISCONNECT, TRIM = 0, 1, 2, 4


class DiskTestCase(unittest.TestCase):
    def setUp(self):
        # Writable on purpose: the server itself must never write.
        self.file = tempfile.TemporaryFile()  # noqa: SIM115
        self.addCleanup(self.file.close)
        self.file.write(CONTENT)
        self.file.flush()
        self.disk = Disk(self.file.fileno())


class DiskTest(DiskTestCase):
    def test_reads_any_range(self):
        for offset, length in ((0, 512), (100, 7), (4000, 5000), (len(CONTENT) - 1, 1), (0, 0)):
            with self.subTest(offset=offset, length=length):
                expected = CONTENT[offset : offset + length]
                self.assertEqual(self.disk.read(offset, length), expected)

    def test_rejects_reads_past_the_end(self):
        with self.assertRaises(OSError):
            self.disk.read(len(CONTENT) - 1, 2)


class NbdConnectionTest(DiskTestCase):
    def setUp(self):
        super().setUp()
        self.client, server = socket.socketpair()
        self.client.settimeout(5)
        self.addCleanup(self.client.close)
        self.input = self.client.makefile("rb")
        self.addCleanup(self.input.close)
        self.addCleanup(server.close)
        silence = mock.patch.object(disk_server, "print", create=True)
        silence.start()
        self.addCleanup(silence.stop)
        self.thread = threading.Thread(target=self.serve, args=(server,), daemon=True)
        self.thread.start()
        self.assertEqual(self.input.read(18), b"NBDMAGICIHAVEOPT\x00\x03")
        self.client.sendall(struct.pack(">I", 3))

    def serve(self, connection):
        # The client hanging up at the end of a test is expected.
        with contextlib.suppress(EOFError, OSError):
            NbdConnection(connection, self.disk).serve()

    def negotiate(self, option):
        """Send an option and return the (type, data) replies up to the final one."""
        self.client.sendall(b"IHAVEOPT" + struct.pack(">II", option, 6) + bytes(6))
        replies = []
        while True:
            _, _, kind, length = struct.unpack(">QIII", self.input.read(20))
            replies.append((kind, self.input.read(length)))
            if kind != disk_server.REPLY_INFO:
                return replies

    def request(self, command, offset=0, length=0, payload=b""):
        header = struct.pack(">IHHQQI", 0x25609513, 0, command, 42, offset, length)
        self.client.sendall(header + payload)

    def reply(self, length=0):
        _, error, cookie = struct.unpack(">IIQ", self.input.read(16))
        self.assertEqual(cookie, 42)
        return error, b"" if error else self.input.read(length)

    def test_announces_a_read_only_export(self):
        export = self.negotiate(disk_server.OPT_GO)[0][1]
        _, size, flags = struct.unpack(">HQH", export)
        self.assertEqual(size, len(CONTENT))
        self.assertTrue(flags & 0b10, "read-only flag is missing")

    def test_declines_unknown_options(self):
        self.assertEqual(self.negotiate(8), [(disk_server.REPLY_UNSUPPORTED, b"")])

    def test_reads(self):
        self.negotiate(disk_server.OPT_GO)
        self.request(READ, 1000, 5000)
        self.assertEqual(self.reply(5000), (0, CONTENT[1000:6000]))

    def test_refuses_to_modify_the_disk(self):
        self.negotiate(disk_server.OPT_GO)
        self.request(WRITE, 0, 512, bytes(512))
        self.assertEqual(self.reply(), (errno.EPERM, b""))
        self.request(TRIM, 0, 512)
        self.assertEqual(self.reply(), (errno.EPERM, b""))
        self.file.seek(0)
        self.assertEqual(self.file.read(), CONTENT)

    def test_reports_invalid_reads_and_keeps_serving(self):
        self.negotiate(disk_server.OPT_GO)
        self.request(READ, len(CONTENT), 512)
        self.assertEqual(self.reply(), (errno.EINVAL, b""))
        self.request(READ, 0, 512)
        self.assertEqual(self.reply(512), (0, CONTENT[:512]))

    def test_disconnects_cleanly(self):
        self.negotiate(disk_server.OPT_GO)
        self.request(DISCONNECT)
        self.thread.join(5)
        self.assertFalse(self.thread.is_alive())


if __name__ == "__main__":
    unittest.main()
