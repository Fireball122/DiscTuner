"""The window: a WebView2 page over a Session."""

from __future__ import annotations

import ctypes
import os
import subprocess
import urllib.parse
import webbrowser
from pathlib import Path

import webview

from . import library, studio
from .paths import APP_NAME, data_dir
from .session import Session

WEB = Path(__file__).parent / "web"
REPO = "https://github.com/Fireball122/DiscTuner"
LINKS = {
    "home": REPO,
    "guide": REPO + "#if-something-goes-wrong",
    "releases": REPO + "/releases",
    "studio": "https://github.com/JiaFeiMiao-K-Cat/DiscImageStudio",
    "discprobe": "https://github.com/Ashley-QwQ/disc-probe",
}
CALIBRATION_FILES = (f"DiscTuner calibration (*{library.FILE_SUFFIX})",)


class Api:
    """What the page may call. Every method returns {"ok": ...}, with "error" when it did not work."""

    def __init__(self, session: Session) -> None:
        self._session = session
        self._window: webview.Window | None = None

    # -- state

    def wait(self, rev: int) -> dict:
        return self._session.wait(int(rev))

    def log(self) -> str:
        return self._session.log_text()

    # -- drive and run

    def rescan(self) -> None:
        self._session.rescan()

    def select_drive(self, letter: str) -> None:
        self._session.select_drive(str(letter))

    def tray(self, out: bool) -> None:
        self._session.move_tray(bool(out))

    def start(self, erase_ok: bool) -> None:
        self._session.start(bool(erase_ok))

    def measure_again(self) -> None:
        self._session.measure_again()

    def practice(self) -> None:
        self._session.practice()

    def cancel(self) -> None:
        self._session.cancel()

    def home(self) -> None:
        self._session.home()

    # -- calibrations

    def open_in_studio(self, preset_id: str) -> dict:
        return self._try(lambda: self._session.open_in_studio(str(preset_id)))

    def save_calibration(self, preset_id: str) -> dict:
        def work() -> str | None:
            name = library.file_name(library.get(str(preset_id)))
            chosen = self._window.create_file_dialog(webview.FileDialog.SAVE, save_filename=name, file_types=CALIBRATION_FILES)
            if not chosen:
                return None
            path = Path(chosen if isinstance(chosen, str) else chosen[0])
            library.export_to(str(preset_id), path)
            return path.name

        return self._try(work)

    def import_calibration(self) -> dict:
        def work() -> str | None:
            chosen = self._window.create_file_dialog(webview.FileDialog.OPEN, file_types=CALIBRATION_FILES)
            if not chosen:
                return None
            record = library.import_from(Path(chosen[0]))
            self._session.refresh_library()
            return record["preset"]["displayName"]

        return self._try(work)

    def remove_calibration(self, preset_id: str) -> dict:
        def work() -> None:
            library.remove(str(preset_id))
            self._session.refresh_library()

        return self._try(work)

    def show_project(self, preset_id: str) -> dict:
        def work() -> None:
            _, project = library.prepare(str(preset_id))
            subprocess.Popen(f'explorer /select,"{project}"')

        return self._try(work)

    # -- DiscImageStudio

    def get_studio(self) -> None:
        self._session.get_studio()

    def cancel_download(self) -> None:
        self._session.cancel_download()

    def locate_studio(self) -> None:
        chosen = self._window.create_file_dialog(webview.FileDialog.OPEN, file_types=("DiscImageStudio (*.exe)",))
        if chosen:
            self._session.set_studio(chosen[0])

    # -- the rest

    def storage(self) -> int:
        return self._session.pattern_bytes()

    def clear_patterns(self) -> dict:
        return self._try(self._session.clear_patterns)

    def link(self, key: str) -> None:
        if key in LINKS:
            webbrowser.open(LINKS[key])

    def report(self) -> None:
        """Open a new issue with the end of the log filled in, for the person to read before posting."""
        state = self._session.snapshot()
        error = (state["error"] or {}).get("message", "")
        drive = (state["disc"] or {}).get("drive_name", "")
        tail = self._session.log_text()[-3000:]
        body = f"**What happened**\n{error}\n\n**Drive**\n{drive}\n\n**Version**\n{state['version']}\n\n**Log**\n```\n{tail}\n```\n"
        query = urllib.parse.urlencode({"title": error[:120], "body": body, "labels": "bug"})
        webbrowser.open(f"{REPO}/issues/new?{query}")

    @staticmethod
    def _try(work) -> dict:
        try:
            return {"ok": True, "value": work()}
        except (library.LibraryError, studio.StudioError, OSError) as exc:
            return {"ok": False, "error": str(exc)}


def _already_open() -> bool:
    """Two copies would fight over the drive, so bring the first one forward instead."""
    error_already_exists = 183
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW(None, False, "DiscTuner.SingleInstance")  # held until the process ends
    if ctypes.get_last_error() != error_already_exists:
        return False
    user32 = ctypes.windll.user32
    window = user32.FindWindowW(None, APP_NAME)
    if window:
        sw_restore = 9
        user32.ShowWindow(window, sw_restore)
        user32.SetForegroundWindow(window)
    return True


def main() -> None:
    if _already_open():
        return
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Fireball122.DiscTuner")
    session = Session()
    api = Api(session)
    debug_port = os.environ.get("DISCTUNER_DEBUG_PORT")  # lets the UI tests drive the real window
    if debug_port:
        webview.settings["REMOTE_DEBUGGING_PORT"] = int(debug_port)
    window = webview.create_window(
        APP_NAME, (WEB / "index.html").as_uri(), js_api=api, width=1160, height=760, min_size=(420, 560),
        background_color="#2C3639", text_select=True,
        # A hidden window draws no frames, so tests get one that is off the screen instead.
        **({"x": -20000, "y": 0, "focus": False} if debug_port else {}),
    )
    api._window = window

    def on_closing() -> bool:
        if session.busy and not window.create_confirmation_dialog(
            "Stop the calibration?", "A calibration is running. If a disc is being burned, closing now ruins it."
        ):
            return False
        session.close()
        return True

    window.events.closing += on_closing
    webview.start(session.open, gui="edgechromium", icon=str(WEB / "disctuner.ico"),
                  private_mode=False, storage_path=str(data_dir() / "webview"))
