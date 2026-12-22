# linuxdisk for Mac

Browse Linux disks in Finder on Apple Silicon Macs. Strictly read-only, with no kernel
extensions and no changes to macOS security settings.

```console
$ linuxdisk
  1) disk5s5         1.1 GB  Linux Filesystem
  2) disk5s6       148.0 GB  Linux Filesystem
Partition number: 2
Mac password:
Found filesystem: ext4
Mounted read-only at /Volumes/Linux-disk5s6
```

macOS cannot read Linux filesystems. linuxdisk boots a tiny Linux VM that can, and shares the
files back to your Mac as a network volume. In testing, mounting took a few seconds.

## Features

- **Read-only by design.** The disk is opened read-only, and the code that serves it to the VM
  has no way to write.
- **Minimal root access.** One [short script](src/linuxdisk/open_device.pl) opens the disk and
  immediately drops its privileges. Everything else runs as your user.
- **Works with real Linux setups:** ext4, btrfs and XFS, including LVM volumes and LUKS encryption.
- **Several disks at once,** each in its own isolated VM.
- **No Python dependencies.** The only requirement is QEMU.

## Requirements

- A Mac with Apple Silicon (developed and tested on macOS 26)
- [Homebrew](https://brew.sh)
- Python 3.9 or newer

## Installation

```sh
brew install qemu pipx
pipx install git+https://github.com/JSroka7/linuxdisk-for-mac.git
linuxdisk setup
```

`linuxdisk setup` downloads [Alpine Linux](https://alpinelinux.org) (about 107 MB), verifies its
checksum and builds the VM image, which takes about 225 MB of disk space. Run it again at any time
to rebuild the image with current Alpine packages.

## Usage

| Command | Description |
|---|---|
| `linuxdisk` | Choose a Linux partition and mount it |
| `linuxdisk disk5s6` | Mount a specific partition |
| `linuxdisk list` | Show all partitions on external disks |
| `linuxdisk status` | Show mounted partitions |
| `linuxdisk stop [DISK...]` | Unmount the given partitions, or all of them |
| `linuxdisk setup` | Build or update the VM image |

Do not use `sudo`; linuxdisk asks for your password when it needs it. If a partition is encrypted,
it also asks for the passphrase.

Before unplugging a disk, run `linuxdisk stop` and then eject the disk as usual.

> [!WARNING]
> If macOS says the disk is not readable, choose **Ignore**. **Initialize** can erase it.

## How it works

```mermaid
flowchart LR
    disk[(Linux disk)] -->|read-only descriptor| server[Disk server]
    server -->|NBD over a Unix socket| vm[Alpine Linux VM]
    vm -->|SMB on 127.0.0.1| finder[Finder]
```

1. `open_device.pl` runs as root, opens the partition read-only, permanently drops root
   privileges and starts the disk server.
2. `disk_server.py` serves the open disk to QEMU over the
   [NBD protocol](https://github.com/NetworkBlockDevice/nbd/blob/master/doc/proto.md). It answers
   write requests with an error.
3. The VM unlocks LUKS and activates LVM if needed, then mounts the filesystem without replaying
   its journal.
4. Samba shares the files, and macOS mounts the share through its NetFS framework.

### Security

- The VM has no outbound network access. Its share is reachable only from your Mac and is protected
  by a random password generated for every mount.
- Changes to the VM image are discarded on shutdown.
- While a partition is mounted, all its files are readable by your macOS user, regardless of their
  Linux permissions.

## Supported formats

| Format | Status |
|---|---|
| ext4, btrfs, XFS | Tested |
| LVM (single disk) | Tested; each volume appears as a folder |
| LUKS | Tested |
| ext2, ext3, F2FS, Linux RAID (mdadm) | May work, untested |
| LVM or btrfs spanning several disks, ZFS | Not supported |

## Limitations

- After a crash or power failure, the most recent changes may exist only in the filesystem's
  journal. linuxdisk does not replay it, so those changes can be missing or inconsistent.
- linuxdisk is not a recovery tool. If a disk is failing, copy it with a tool such as
  [ddrescue](https://www.gnu.org/software/ddrescue/) first.
- Symbolic links that point outside the partition do not work.

## Troubleshooting

**The disk is not listed.** Check `diskutil list external`. If it is missing there too, try another
cable or port, and make sure the disk gets enough power.

**"Operation not permitted".** Allow your terminal app in *System Settings → Privacy & Security →
Full Disk Access*, then restart it.

**Mounting fails.** The error includes the end of the VM log. While a partition is mounted, the full
log is at `~/Library/Caches/linuxdisk/<disk>/vm.log`. The log of `linuxdisk setup` is at
`~/Library/Application Support/linuxdisk/build.log`.

## Uninstalling

```sh
linuxdisk stop
pipx uninstall linuxdisk-for-mac
rm -r ~/Library/Application\ Support/linuxdisk ~/Library/Caches/linuxdisk
```

## Development

Run linuxdisk from a checkout with `bin/linuxdisk`.

```sh
export PYTHONPATH=src
python3 -m unittest tests.test_disks tests.test_disk_server tests.test_qemu  # unit tests
python3 -m unittest tests.integration.test_mount                             # real VMs
ruff check . && ruff format --check .
```

The integration test creates practice disks with every tested format, mounts them all at once,
compares their contents and verifies that the disk images stay byte-identical. It needs a finished
`linuxdisk setup`, but no real disk and no root access.

Changes to `src/linuxdisk/guest` take effect after running `linuxdisk setup` again.

## License

Copyright (C) 2026 JSroka7

linuxdisk is free software: you can redistribute it and/or modify it under the terms of the
[GNU General Public License](LICENSE), version 3 or any later version. It comes without any
warranty.

The VM image is built on your Mac from Alpine Linux packages, which have their own licenses.
