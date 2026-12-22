"""Line-based control channel between the Mac and the helper VM."""

from __future__ import annotations

import socket
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Callable


class ControlChannel:
    def __init__(self, path: Path, timeout: float, is_alive: Callable[[], bool]) -> None:
        self._socket = self._connect(path, timeout, is_alive)
        self._reader = self._socket.makefile("r", errors="replace")

    def __enter__(self) -> ControlChannel:
        return self

    def __exit__(self, *_: object) -> None:
        self._reader.close()
        self._socket.close()

    def send(self, line: str) -> None:
        self._socket.sendall(f"{line}\n".encode())

    def messages(self, timeout: float) -> Iterator[tuple[str, str]]:
        """Yield ``(keyword, argument)`` pairs until the VM closes the channel."""
        self._socket.settimeout(timeout)
        for line in self._reader:
            keyword, _, argument = line.strip().partition(" ")
            yield keyword, argument

    @staticmethod
    def _connect(path: Path, timeout: float, is_alive: Callable[[], bool]) -> socket.socket:
        deadline = time.monotonic() + timeout
        while True:
            connection = socket.socket(socket.AF_UNIX)
            try:
                connection.connect(str(path))
                return connection
            except OSError:
                connection.close()
                if time.monotonic() > deadline or not is_alive():
                    raise
                time.sleep(0.1)
