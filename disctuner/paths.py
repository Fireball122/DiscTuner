"""Where DiscTuner's parts and DiscImageStudio live, and the few settings it remembers."""

from __future__ import annotations

import json
import os
from pathlib import Path

APP_NAME = "DiscTuner"
APP_DIR = Path(__file__).resolve().parent.parent
RUNTIME_DIR = APP_DIR / "runtime"  # disc-probe's Windows package: its code plus the Python that runs both programs

ENV_DISCPROBE = "DISCTUNER_DISCPROBE"
ENV_DIS_EXE = "DISCTUNER_DIS_EXE"


class ToolNotFound(RuntimeError):
    """A required part is missing; the message says what to do about it."""


def local_app_data() -> Path:
    base = os.environ.get("LOCALAPPDATA")
    return Path(base) if base else Path.home() / "AppData" / "Local"


def data_dir() -> Path:
    return local_app_data() / APP_NAME


def write_json(path: Path, document) -> None:
    """Replace the file in one step, so a crash never leaves half a file for another program to read."""
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(path.name + ".disctuner-tmp")
    try:
        partial.write_text(json.dumps(document, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(partial, path)
    finally:
        partial.unlink(missing_ok=True)


def _settings_file() -> Path:
    return data_dir() / "settings.json"


def load_settings() -> dict:
    try:
        data = json.loads(_settings_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def save_setting(key: str, value) -> None:
    write_json(_settings_file(), {**load_settings(), key: value})


def find_discprobe() -> Path:
    """The disc-probe folder: the measurement and burn tooling DiscTuner drives."""
    for candidate in (os.environ.get(ENV_DISCPROBE), RUNTIME_DIR):
        if candidate and (Path(candidate) / "discprobe" / "__main__.py").is_file():
            return Path(candidate)
    raise ToolNotFound("DiscTuner's measuring engine is missing from its folder. Install DiscTuner again.")


def studio_install_dir() -> Path:
    """Where DiscTuner puts DiscImageStudio when it downloads it."""
    return local_app_data() / "Programs" / "DiscImageStudio"


def find_dis_exe() -> Path | None:
    """DiscImageStudio's executable, or None when it is not on this PC (or somewhere unusual)."""
    for candidate in (os.environ.get(ENV_DIS_EXE), load_settings().get("dis_exe")):
        if candidate and Path(candidate).is_file():
            return Path(candidate)
    for folder in (studio_install_dir(), Path.home() / "Downloads", Path.home() / "Desktop"):
        try:
            matches = sorted(folder.glob("DiscImageStudio*.exe"), key=lambda p: p.stat().st_mtime, reverse=True)
        except OSError:
            continue
        if matches:
            return matches[0]
    return None


def dis_data_dir() -> Path:
    """DiscImageStudio's own data folder: user presets and the Recent list."""
    return local_app_data() / "DiscImageStudio"


def dis_presets_file() -> Path:
    return dis_data_dir() / "disc-presets.json"


def documents_dir() -> Path:
    """The Documents folder as Windows knows it; OneDrive's folder backup moves it away from ~/Documents."""
    if os.name == "nt":
        try:
            import ctypes
            from ctypes import wintypes

            class _Guid(ctypes.Structure):
                _fields_ = [("d1", wintypes.DWORD), ("d2", wintypes.WORD), ("d3", wintypes.WORD), ("d4", ctypes.c_ubyte * 8)]

            # FOLDERID_Documents {FDD39AD0-238F-46AF-ADB4-6C85480369C7}
            guid = _Guid(0xFDD39AD0, 0x238F, 0x46AF, (ctypes.c_ubyte * 8)(0xAD, 0xB4, 0x6C, 0x85, 0x48, 0x03, 0x69, 0xC7))
            out = ctypes.c_wchar_p()
            shell32 = ctypes.windll.shell32
            shell32.SHGetKnownFolderPath.argtypes = [ctypes.POINTER(_Guid), wintypes.DWORD, wintypes.HANDLE, ctypes.POINTER(ctypes.c_wchar_p)]
            if shell32.SHGetKnownFolderPath(ctypes.byref(guid), 0, None, ctypes.byref(out)) == 0 and out.value:
                path = Path(out.value)
                ctypes.windll.ole32.CoTaskMemFree(out)
                return path
        except (OSError, AttributeError, ValueError):
            pass
    return Path.home() / "Documents"


def dis_projects_dir() -> Path:
    """The folder DiscImageStudio keeps its projects in; File > Open starts here."""
    return documents_dir() / "DiscImageStudio Projects"
