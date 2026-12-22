"""Serve an already opened disk to QEMU over NBD, strictly read-only.

QEMU insists on opening block devices itself, which would require running it as
root. Instead, a small privileged helper opens the device read-only and hands
the descriptor to this unprivileged process. There is no code path that writes
to the disk: write requests are answered with EPERM.

This file runs as a standalone script and therefore only uses the standard library.
Protocol: https://github.com/NetworkBlockDevice/nbd/blob/master/doc/proto.md
"""

from __future__ import annotations

import errno
import fcntl
import os
import signal
import socket
import stat
import struct
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import BinaryIO

DISK_FD = 3
ALIGNMENT = 4096  # raw macOS devices only accept block-aligned reads
MAX_REQUEST = 32 * 1024 * 1024

DKIOCGETBLOCKSIZE = 0x40046418
DKIOCGETBLOCKCOUNT = 0x40086419

HANDSHAKE_FLAGS = 0b11  # fixed newstyle, no zero padding
EXPORT_FLAGS = 0b11  # flags are valid, export is read-only
OPT_ABORT, OPT_INFO, OPT_GO = 2, 6, 7
REPLY_ACK, REPLY_INFO, REPLY_UNSUPPORTED = 1, 3, 0x80000001
INFO_EXPORT, INFO_BLOCK_SIZE = 0, 3
CMD_READ, CMD_WRITE, CMD_DISCONNECT = 0, 1, 2
OPTION_REPLY_MAGIC = 0x3E889045565A9
SIMPLE_REPLY_MAGIC = 0x67446698


class Disk:
    """Random-access reads from a file or raw device descriptor."""

    def __init__(self, fd: int) -> None:
        self._fd = fd
        self.size = self._detect_size()

    def read(self, offset: int, length: int) -> bytes:
        if offset + length > self.size:
            raise OSError(errno.EINVAL, "read past the end of the disk")
        start = offset - offset % ALIGNMENT
        end = min(-(-(offset + length) // ALIGNMENT) * ALIGNMENT, self.size)
        data = bytearray()
        while len(data) < end - start:
            chunk = os.pread(self._fd, end - start - len(data), start + len(data))
            if not chunk:
                raise OSError(errno.EIO, "unexpected end of disk")
            data += chunk
        return bytes(data[offset - start : offset - start + length])

    def _detect_size(self) -> int:
        info = os.fstat(self._fd)
        if stat.S_ISREG(info.st_mode):
            return info.st_size
        (block_size,) = struct.unpack("I", fcntl.ioctl(self._fd, DKIOCGETBLOCKSIZE, bytes(4)))
        (block_count,) = struct.unpack("Q", fcntl.ioctl(self._fd, DKIOCGETBLOCKCOUNT, bytes(8)))
        return block_size * block_count


class NbdConnection:
    """One NBD client session."""

    def __init__(self, connection: socket.socket, disk: Disk) -> None:
        self._connection = connection
        self._input: BinaryIO = connection.makefile("rb")
        self._disk = disk
        self._send_lock = threading.Lock()

    def serve(self) -> None:
        if self._negotiate():
            self._handle_requests()

    def _negotiate(self) -> bool:
        self._send(b"NBDMAGIC" + b"IHAVEOPT" + struct.pack(">H", HANDSHAKE_FLAGS))
        self._receive(4)  # client flags
        while True:
            _, option, length = struct.unpack(">8sII", self._receive(16))
            self._receive(length)
            if option in (OPT_INFO, OPT_GO):
                export = struct.pack(">HQH", INFO_EXPORT, self._disk.size, EXPORT_FLAGS)
                blocks = struct.pack(">HIII", INFO_BLOCK_SIZE, 1, ALIGNMENT, MAX_REQUEST)
                self._reply_option(option, REPLY_INFO, export)
                self._reply_option(option, REPLY_INFO, blocks)
                self._reply_option(option, REPLY_ACK)
                if option == OPT_GO:
                    return True
            elif option == OPT_ABORT:
                self._reply_option(option, REPLY_ACK)
                return False
            else:
                self._reply_option(option, REPLY_UNSUPPORTED)

    def _handle_requests(self) -> None:
        with ThreadPoolExecutor(max_workers=8) as pool:
            while True:
                request = struct.unpack(">IHHQQI", self._receive(28))
                _, _, command, cookie, offset, length = request
                if command == CMD_READ and length <= MAX_REQUEST:
                    pool.submit(self._read, cookie, offset, length)
                elif command == CMD_DISCONNECT:
                    return
                else:
                    if command == CMD_WRITE:
                        self._receive(length)  # discard the payload
                    self._reply(cookie, errno.EPERM)

    def _read(self, cookie: int, offset: int, length: int) -> None:
        try:
            data = self._disk.read(offset, length)
        except OSError as error:
            print(f"read of {length} bytes at {offset} failed: {error}", flush=True)
            code = errno.EINVAL if error.errno == errno.EINVAL else errno.EIO
            self._reply(cookie, code)
        else:
            self._reply(cookie, 0, data)

    def _reply(self, cookie: int, error: int, data: bytes = b"") -> None:
        self._send(struct.pack(">IIQ", SIMPLE_REPLY_MAGIC, error, cookie) + data)

    def _reply_option(self, option: int, kind: int, data: bytes = b"") -> None:
        self._send(struct.pack(">QIII", OPTION_REPLY_MAGIC, option, kind, len(data)) + data)

    def _send(self, data: bytes) -> None:
        with self._send_lock:
            self._connection.sendall(data)

    def _receive(self, length: int) -> bytes:
        data = self._input.read(length)
        if len(data) != length:
            raise EOFError("client disconnected")
        return data


def serve_one_client(listener: socket.socket, disk: Disk) -> None:
    connection, _ = listener.accept()
    with connection:
        try:
            NbdConnection(connection, disk).serve()
        except (EOFError, OSError) as error:
            print(f"NBD connection closed: {error}", flush=True)


def main() -> None:
    """Usage: disk_server.py SOCKET QEMU_COMMAND [ARG...]"""
    socket_path, *qemu_command = sys.argv[1:]
    disk = Disk(DISK_FD)
    with socket.socket(socket.AF_UNIX) as listener:
        listener.bind(socket_path)
        listener.listen(1)
        qemu = subprocess.Popen(qemu_command)
        signal.signal(signal.SIGTERM, lambda *_: qemu.terminate())
        threading.Thread(target=serve_one_client, args=(listener, disk), daemon=True).start()
        exit_code = qemu.wait()
    # Skip interpreter shutdown, which would wait for reads stuck on a dead disk.
    os._exit(exit_code if exit_code >= 0 else 1)


if __name__ == "__main__":
    main()
