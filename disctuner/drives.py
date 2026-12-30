"""Optical drives: listing, tray control."""

from __future__ import annotations

import ctypes
import json
import re
import string
from ctypes import wintypes
from dataclasses import dataclass

from .procs import powershell, run

_LETTER = re.compile(r"^\s*([A-Za-z]):?[\\/]?\s*$")


class DriveError(RuntimeError):
    """Windows would not tell us about, or move, the drive."""


@dataclass(frozen=True)
class Drive:
    letter: str  # "E:"
    name: str

    @property
    def label(self) -> str:
        return f"{self.letter}  {self.name}"


def normalize_letter(value: str) -> str:
    """'e', 'E:' and 'E:\\' all become 'E:'. Anything else is rejected before it reaches a shell."""
    match = _LETTER.match(value)
    if not match:
        raise ValueError(f"not a drive letter: {value!r}")
    return match.group(1).upper() + ":"


def optical_letters() -> list[str]:
    """Letters of the optical drives. Cheap enough to poll, so a drive plugged in later shows up by itself."""
    kernel32 = ctypes.windll.kernel32
    mask = kernel32.GetLogicalDrives()
    drive_cdrom = 5
    return [
        f"{letter}:" for bit, letter in enumerate(string.ascii_uppercase)
        if mask >> bit & 1 and kernel32.GetDriveTypeW(f"{letter}:\\") == drive_cdrom
    ]


def disc_token(letter: str) -> tuple[int, int]:
    """Changes whenever a disc goes in or out. Windows keeps count, so asking does not spin the disc up."""
    check_verify = 0x2D0800  # IOCTL_STORAGE_CHECK_VERIFY2, which needs no access rights
    share_all, open_existing = 7, 3
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateFileW.restype = wintypes.HANDLE
    handle = wintypes.HANDLE(kernel32.CreateFileW(f"\\\\.\\{normalize_letter(letter)}", 0, share_all, None, open_existing, 0, None))
    if handle.value == wintypes.HANDLE(-1).value:
        return ctypes.get_last_error(), 0
    try:
        count, returned = wintypes.DWORD(), wintypes.DWORD()
        ok = kernel32.DeviceIoControl(handle, check_verify, None, 0, ctypes.byref(count), ctypes.sizeof(count),
                                      ctypes.byref(returned), None)
        return (0 if ok else ctypes.get_last_error()), count.value
    finally:
        kernel32.CloseHandle(handle)


def list_drives() -> list[Drive]:
    result = run(
        powershell(["-Command", "Get-CimInstance Win32_CDROMDrive | Select-Object Drive, Name | ConvertTo-Json -Compress"]),
        timeout=30,
    )
    if not result.ok:
        raise DriveError(result.tail() or "Windows could not list optical drives.")
    text = result.stdout.strip()
    if not text:
        return []
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise DriveError(f"Unreadable drive list: {text[:120]}") from exc
    entries = data if isinstance(data, list) else [data]
    drives = [Drive(normalize_letter(e["Drive"]), (e.get("Name") or "Optical drive").strip()) for e in entries if e.get("Drive")]
    return sorted(drives, key=lambda d: d.letter)


def eject(letter: str) -> None:
    letter = normalize_letter(letter)
    script = f"(New-Object -ComObject Shell.Application).NameSpace(17).ParseName('{letter}').InvokeVerb('Eject')"
    result = run(powershell(["-Command", script]), timeout=30)
    if not result.ok:
        raise DriveError(result.tail() or f"{letter} would not eject.")


def close_tray(letter: str) -> None:
    letter = normalize_letter(letter)
    script = (
        "$m = New-Object -ComObject IMAPI2.MsftDiscMaster2;"
        "foreach ($id in $m) {"
        "  $r = New-Object -ComObject IMAPI2.MsftDiscRecorder2; $r.InitializeDiscRecorder($id);"
        f"  if ($r.VolumePathNames -contains '{letter}\\') {{ $r.CloseTray(); exit 0 }}"
        "}"
        "exit 1"
    )
    result = run(powershell(["-Command", script]), timeout=30)
    if not result.ok:
        raise DriveError(f"{letter} could not close its tray. Push it in by hand.")
