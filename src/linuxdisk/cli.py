"""Command-line interface."""

from __future__ import annotations

import argparse
import getpass
import platform
import subprocess
import sys

from linuxdisk import __version__, disks, image, session
from linuxdisk.errors import LinuxDiskError

EPILOG = """\
commands:
  (none)          choose a Linux partition interactively
  DISK            mount a partition, for example: linuxdisk disk5s6
  list            show all partitions on external disks
  status          show mounted partitions
  stop [DISK...]  unmount the given partitions, or all of them
  setup           build or update the helper VM
"""


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="linuxdisk",
        description="Read Linux disks on a Mac, strictly read-only.",
        epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("command", nargs="?", metavar="COMMAND|DISK")
    parser.add_argument("disks", nargs="*", metavar="DISK", help=argparse.SUPPRESS)
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    args = parser.parse_args()
    if args.disks and args.command != "stop":
        parser.error("only 'stop' accepts more than one argument")

    try:
        _run(args.command, args.disks)
    except LinuxDiskError as error:
        sys.exit(f"Error: {error}")
    except (KeyboardInterrupt, EOFError):
        sys.exit("\nCancelled")


def _run(command: str | None, identifiers: list[str]) -> None:
    if platform.system() != "Darwin" or platform.machine() != "arm64":
        raise LinuxDiskError("linuxdisk requires a Mac with Apple Silicon")
    if command is None:
        _mount(_choose_partition())
    elif command == "list":
        _print_partitions(disks.list_external_partitions())
    elif command == "status":
        _status()
    elif command == "stop":
        _stop([disks.normalize_identifier(value) for value in identifiers])
    elif command == "setup":
        image.build(print)
        print("Done. Connect a disk and run: linuxdisk")
    else:
        _mount(disks.normalize_identifier(command))


def _choose_partition() -> str:
    partitions = [p for p in disks.list_external_partitions() if p.is_linux]
    if not partitions:
        raise LinuxDiskError("no Linux partition found; 'linuxdisk list' shows everything")
    _print_partitions(partitions)
    choice = input("Partition number: ").strip()
    if not choice.isdecimal() or not 1 <= int(choice) <= len(partitions):
        raise LinuxDiskError("invalid choice")
    return partitions[int(choice) - 1].identifier


def _print_partitions(partitions: list[disks.Partition]) -> None:
    if not partitions:
        print("No external disks found")
    for number, partition in enumerate(partitions, start=1):
        print(f"{number:3}) {partition}")


def _mount(identifier: str) -> None:
    mounted = session.start(
        identifier,
        ask_passphrase=lambda: getpass.getpass("Encrypted disk. Passphrase: "),
        report=print,
    )
    print(f"Mounted read-only at {mounted.mount_point}")
    subprocess.run(["open", str(mounted.mount_point)])


def _status() -> None:
    sessions = session.active_sessions()
    if not sessions:
        print("Nothing is mounted")
    for identifier, active in sessions.items():
        print(f"{identifier}: {active.mount_point}")


def _stop(identifiers: list[str]) -> None:
    sessions = session.active_sessions()
    if not sessions and not identifiers:
        print("Nothing is mounted")
    failures = []
    for identifier in identifiers or list(sessions):
        try:
            if identifier not in sessions:
                raise LinuxDiskError(f"{identifier} is not mounted")
            sessions[identifier].stop()
            print(f"{identifier} unmounted")
        except LinuxDiskError as error:
            failures.append(str(error))
    if failures:
        raise LinuxDiskError("; ".join(failures))
