"""Lifecycle of a mounted partition: one helper VM per partition."""

from __future__ import annotations

import json
import os
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from linuxdisk import disks, netfs, paths, qemu
from linuxdisk.control import ControlChannel
from linuxdisk.errors import LinuxDiskError

SMB_USER = "linuxdisk"
BOOT_TIMEOUT = 90
LOG_EXCERPT = 1500


@dataclass
class Session:
    identifier: str
    pid: int
    mount_point: str | None = None

    @property
    def directory(self) -> Path:
        return paths.SESSIONS_DIR / self.identifier

    @property
    def control_socket(self) -> Path:
        return self.directory / "control.sock"

    def is_alive(self) -> bool:
        # Comparing the command line guards against recycled process IDs.
        result = subprocess.run(
            ["ps", "-p", str(self.pid), "-o", "command="], capture_output=True, text=True
        )
        return f"{self.directory}/" in result.stdout

    def save(self) -> None:
        state = {"pid": self.pid, "mount_point": self.mount_point}
        (self.directory / "state.json").write_text(json.dumps(state))

    def stop(self) -> None:
        """Unmount the share and shut the VM down."""
        if self.mount_point and not netfs.unmount(self.mount_point):
            raise LinuxDiskError(f"{self.identifier} is in use; close its files and try again")
        try:
            with ControlChannel(self.control_socket, 2, self.is_alive) as control:
                control.send("STOP")
                for _ in control.messages(timeout=10):
                    pass
        except OSError:
            pass  # not responding; terminated below
        if not self._wait_for_exit():
            self.kill()
        self._remove_directory()

    def kill(self) -> None:
        for kill_signal in (signal.SIGTERM, signal.SIGKILL):
            if not self.is_alive():
                break
            os.kill(self.pid, kill_signal)
            if self._wait_for_exit():
                break
        self._remove_directory()

    def _wait_for_exit(self, timeout: float = 3) -> bool:
        deadline = time.monotonic() + timeout
        while self.is_alive():
            if time.monotonic() > deadline:
                return False
            time.sleep(0.1)
        return True

    def _remove_directory(self) -> None:
        shutil.rmtree(self.directory, ignore_errors=True)


def active_sessions() -> dict[str, Session]:
    """Return running sessions and clean up after crashed ones."""
    sessions = {}
    for state_file in sorted(paths.SESSIONS_DIR.glob("*/state.json")):
        session = Session(state_file.parent.name, **json.loads(state_file.read_text()))
        if session.is_alive():
            sessions[session.identifier] = session
        else:
            if session.mount_point:
                netfs.unmount(session.mount_point)
            shutil.rmtree(session.directory, ignore_errors=True)
    return sessions


def start(
    identifier: str, ask_passphrase: Callable[[], str], report: Callable[[str], None]
) -> Session:
    """Mount a partition read-only and return its session."""
    if os.getuid() == 0:
        raise LinuxDiskError("run linuxdisk without sudo; it asks for your password when needed")
    if not paths.SYSTEM_IMAGE.exists():
        raise LinuxDiskError("the helper VM is not set up yet; run: linuxdisk setup")
    if identifier in active_sessions():
        raise LinuxDiskError(f"{identifier} is already mounted")
    disks.ensure_external(identifier)

    port = _free_port()
    session = _launch(identifier, port)
    try:
        session.save()
        session.mount_point = _mount(session, port, ask_passphrase, report)
        session.save()
    except OSError as error:
        raise LinuxDiskError(f"the helper VM failed: {error}\n{_log_excerpt(session)}") from error
    finally:
        if not session.mount_point:
            session.kill()
    return session


def _launch(identifier: str, port: int) -> Session:
    directory = paths.SESSIONS_DIR / identifier
    shutil.rmtree(directory, ignore_errors=True)
    directory.mkdir(parents=True, mode=0o700)

    device = f"/dev/r{identifier}"
    nbd_socket = directory / "nbd.sock"
    # -p names the password being requested, so it is not mistaken for a LUKS passphrase.
    sudo = [] if os.access(device, os.R_OK) else ["sudo", "-p", "Mac password: "]
    command = [
        *sudo,
        *("/usr/bin/perl", str(paths.OPEN_DEVICE_SCRIPT)),
        *(device, str(os.getuid()), str(os.getgid()), str(directory / "vm.log")),
        *(sys.executable, "-I", str(paths.DISK_SERVER_SCRIPT), str(nbd_socket)),
        *qemu.session_command(nbd_socket, directory / "control.sock", port),
    ]
    try:
        result = subprocess.run(command, stdout=subprocess.PIPE, text=True, check=True)
    except BaseException as error:
        shutil.rmtree(directory, ignore_errors=True)
        if isinstance(error, subprocess.CalledProcessError):
            raise LinuxDiskError(f"could not open {identifier}") from None
        raise
    return Session(identifier, pid=int(result.stdout))


def _mount(
    session: Session, port: int, ask_passphrase: Callable[[], str], report: Callable[[str], None]
) -> str:
    share = f"Linux-{session.identifier}"
    password = secrets.token_hex(16)
    with ControlChannel(session.control_socket, 15, session.is_alive) as control:
        control.send(password)
        control.send(share)
        _wait_until_ready(control, session, ask_passphrase, report)
    # macOS identifies SMB servers by host name, so every session needs its own.
    host = f"{share.lower()}.localhost"
    return netfs.mount(f"smb://{host}:{port}/{share}", SMB_USER, password)


def _wait_until_ready(
    control: ControlChannel,
    session: Session,
    ask_passphrase: Callable[[], str],
    report: Callable[[str], None],
) -> None:
    for keyword, argument in control.messages(timeout=BOOT_TIMEOUT):
        if keyword == "READY":
            return
        if keyword == "PASSPHRASE":
            control.send(ask_passphrase())
        elif keyword == "FILESYSTEM":
            report(f"Found filesystem: {argument}")
        elif keyword == "WARNING":
            report(f"Warning: {argument}")
        elif keyword == "ERROR":
            raise LinuxDiskError(argument)
    raise LinuxDiskError(f"the helper VM exited unexpectedly\n{_log_excerpt(session)}")


def _log_excerpt(session: Session) -> str:
    try:
        return (session.directory / "vm.log").read_text(errors="replace")[-LOG_EXCERPT:]
    except OSError:
        return ""


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]
