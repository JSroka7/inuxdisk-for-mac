"""Mount SMB shares through the macOS NetFS framework.

Unlike ``mount_smbfs``, this never exposes the password in the process list,
and unlike AppleScript it never opens a dialog.
"""

from __future__ import annotations

import ctypes
import os
import subprocess
from ctypes import c_bool, c_char, c_char_p, c_int, c_int32, c_long, c_uint32, c_void_p

from linuxdisk.errors import LinuxDiskError

_FRAMEWORKS = "/System/Library/Frameworks"
_UTF8 = 0x08000100
_CF_NUMBER_SINT32 = 3
_MNT_RDONLY = 1


class _CoreFoundation:
    """The few CoreFoundation calls needed to talk to NetFS.

    Created objects are deliberately not released: the process is short-lived.
    """

    def __init__(self) -> None:
        self._lib = ctypes.CDLL(f"{_FRAMEWORKS}/CoreFoundation.framework/CoreFoundation")
        self.true = c_void_p.in_dll(self._lib, "kCFBooleanTrue")

    def _call(self, name, restype, argtypes, *args):
        function = getattr(self._lib, name)
        function.restype, function.argtypes = restype, argtypes
        return function(*args)

    def string(self, value: str) -> int:
        argtypes = [c_void_p, c_char_p, c_uint32]
        return self._call(
            "CFStringCreateWithCString", c_void_p, argtypes, None, value.encode(), _UTF8
        )

    def url(self, value: str) -> int:
        argtypes = [c_void_p, c_void_p, c_void_p]
        return self._call(
            "CFURLCreateWithString", c_void_p, argtypes, None, self.string(value), None
        )

    def number(self, value: int) -> int:
        argtypes = [c_void_p, c_long, c_void_p]
        reference = ctypes.byref(c_int32(value))
        return self._call("CFNumberCreate", c_void_p, argtypes, None, _CF_NUMBER_SINT32, reference)

    def mutable_dictionary(self, values: dict[str, object]) -> int:
        """NetFS adds entries of its own, so the dictionary has to be mutable."""
        callbacks = [
            ctypes.addressof(c_char.in_dll(self._lib, f"kCFTypeDictionary{kind}CallBacks"))
            for kind in ("Key", "Value")
        ]
        argtypes = [c_void_p, c_long, c_void_p, c_void_p]
        dictionary = self._call(
            "CFDictionaryCreateMutable", c_void_p, argtypes, None, 0, *callbacks
        )
        for key, value in values.items():
            argtypes = [c_void_p, c_void_p, c_void_p]
            self._call("CFDictionarySetValue", None, argtypes, dictionary, self.string(key), value)
        return dictionary

    def first_string(self, array: c_void_p) -> str:
        item = self._call("CFArrayGetValueAtIndex", c_void_p, [c_void_p, c_long], array, 0)
        buffer = ctypes.create_string_buffer(4096)
        argtypes = [c_void_p, c_char_p, c_long, c_uint32]
        self._call("CFStringGetCString", c_bool, argtypes, item, buffer, len(buffer), _UTF8)
        return buffer.value.decode()


def mount(url: str, user: str, password: str) -> str:
    """Mount ``url`` read-only under /Volumes and return the mount point."""
    cf = _CoreFoundation()
    netfs = ctypes.CDLL(f"{_FRAMEWORKS}/NetFS.framework/NetFS")
    netfs.NetFSMountURLSync.restype = c_int
    netfs.NetFSMountURLSync.argtypes = [c_void_p] * 6 + [ctypes.POINTER(c_void_p)]

    open_options = {"UIOption": cf.string("NoUI"), "ForceNewSession": cf.true}
    mount_options = {"MountFlags": cf.number(_MNT_RDONLY), "SoftMount": cf.true}
    mount_points = c_void_p()
    status = netfs.NetFSMountURLSync(
        cf.url(url),
        None,  # let macOS pick a directory in /Volumes
        cf.string(user),
        cf.string(password),
        cf.mutable_dictionary(open_options),
        cf.mutable_dictionary(mount_options),
        ctypes.byref(mount_points),
    )
    if status or not mount_points:
        raise LinuxDiskError(f"macOS could not mount the share (error {status})")
    return cf.first_string(mount_points)


def unmount(mount_point: str) -> bool:
    if not os.path.ismount(mount_point):
        return True
    result = subprocess.run(["diskutil", "unmount", mount_point], capture_output=True)
    return result.returncode == 0
