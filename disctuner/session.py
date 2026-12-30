"""What the app is doing, as one plain dictionary the window draws from.

Work runs on background threads; every change bumps a revision that the window waits on. Nothing here
knows about the window, so all of it runs in tests.
"""

from __future__ import annotations

import copy
import json
import threading
import time
from collections.abc import Callable
from dataclasses import asdict, replace
from pathlib import Path

from . import __version__, library, studio
from .calibration import (
    CalibrationError,
    CalibrationResult,
    Calibrator,
    LogLine,
    NewPass,
    Point,
    PracticeCalibrator,
    Stage,
    StageDone,
    patterns_dir,
    stages_for,
)
from .disc import DiscInfo, DiscState, ProbeError, read_disc_info
from .drives import DriveError, close_tray, disc_token, eject, list_drives, optical_letters
from .media import FAMILIES
from .paths import ToolNotFound, data_dir, find_dis_exe, find_discprobe, save_setting, write_json
from .procs import Cancelled, CancelToken, keep_awake

WATCH_SECONDS = 3
LOG_LIMIT = 5000
PRACTICE_DISC = DiscInfo("", DiscState.BLANK, "Simulated drive", "CD-R", "cd", "", 359_847)
_WAITING = (DiscState.TRAY_OPEN, DiscState.NO_DISC, DiscState.LOADING)


def _last_burn_file() -> Path:
    return data_dir() / "last-burn.json"


def save_last_burn(disc: DiscInfo) -> None:
    write_json(_last_burn_file(), {**asdict(disc), "state": disc.state.name})


def load_last_burn() -> DiscInfo | None:
    """The disc whose test pattern was burned but never measured, as it read while still blank."""
    try:
        raw = json.loads(_last_burn_file().read_text(encoding="utf-8"))
        disc = DiscInfo(**{**raw, "state": DiscState[raw["state"]]})
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return disc if disc.kind else None


class Session:
    def __init__(self) -> None:
        self._changed = threading.Condition()
        self._token: CancelToken | None = None
        self._download: CancelToken | None = None
        self._disc: DiscInfo | None = None
        self._probe_lock = threading.Lock()  # one question to the drive at a time
        self._closing = threading.Event()
        self._log: list[str] = []
        self._state: dict = {
            "rev": 0,
            "version": __version__,
            "view": "idle",  # idle, running, done, error
            "drives": [],
            "drive": None,
            "scanning": True,
            "disc": None,
            "probe_error": None,
            "resume": None,
            "notice": None,
            "run": None,
            "result": None,
            "error": None,
            "studio": {"path": None, "download": None, "error": None},
            "library": [],
        }

    # -- state ----------------------------------------------------------------------------

    def snapshot(self) -> dict:
        with self._changed:
            return copy.deepcopy(self._state)

    def wait(self, rev: int, timeout: float = 20) -> dict:
        """The state as soon as it is newer than `rev`, or as it is after `timeout`."""
        with self._changed:
            self._changed.wait_for(lambda: self._state["rev"] != rev, timeout)
            return copy.deepcopy(self._state)

    def _update(self, change: Callable[[dict], None] | None = None, **fields) -> None:
        with self._changed:
            self._state.update(fields)
            if change:
                change(self._state)
            self._state["rev"] += 1
            self._changed.notify_all()

    @property
    def busy(self) -> bool:
        with self._changed:
            return self._state["view"] == "running"

    def log_text(self) -> str:
        return "\n".join(self._log)

    def _add_log(self, text: str) -> None:
        self._log.append(text)
        del self._log[:-LOG_LIMIT]

    def _background(self, work: Callable[[], None]) -> None:
        threading.Thread(target=work, daemon=True).start()

    # -- drive and disc -------------------------------------------------------------------

    def open(self) -> None:
        self.refresh_studio()
        self.refresh_library()
        self._background(self._watch)

    def close(self) -> None:
        self._closing.set()
        for token in (self._token, self._download):
            if token:
                token.cancel()

    def _watch(self) -> None:
        """Notice a drive being plugged in, and a disc being put in, without a refresh button."""
        letters: list[str] | None = None
        token = None
        while not self._closing.is_set():
            if not self.busy:
                now = optical_letters()
                drive = self.snapshot()["drive"]
                before, token = token, (drive, disc_token(drive)) if drive in now else None
                if now != letters:
                    letters = now
                    self._find_drives()
                    self._scan()
                elif drive and (token != before or self._disc is None or self._disc.state in _WAITING):
                    self._scan(quiet=True)
            self._closing.wait(WATCH_SECONDS)

    def _find_drives(self) -> None:
        try:
            drives = [{"letter": d.letter, "name": d.name} for d in list_drives()]
        except DriveError as exc:
            self._add_log(str(exc))
            self._update(probe_error=str(exc))
            return
        letters = [d["letter"] for d in drives]
        current = self.snapshot()["drive"]
        self._disc = None
        self._update(drives=drives, drive=current if current in letters else next(iter(letters), None), disc=None)

    def _scan(self, quiet: bool = False) -> DiscInfo | None:
        """Read what is in the drive. `quiet` keeps the current screen while checking again."""
        drive = self.snapshot()["drive"]
        if not drive:
            self._update(scanning=False, disc=None, resume=None)
            return None
        if not quiet:
            self._update(scanning=True, probe_error=None)
        disc, error = None, None
        with self._probe_lock:
            try:
                disc = read_disc_info(find_discprobe(), drive)
            except (ProbeError, ToolNotFound, OSError) as exc:
                error = str(exc)
        if self.busy or self.snapshot()["drive"] != drive:
            return disc
        self._show_disc(disc, error)
        return disc

    def _show_disc(self, disc: DiscInfo | None, error: str | None = None) -> None:
        self._disc = disc
        burned = load_last_burn()
        shown = {"scanning": False, "probe_error": error, "disc": self._describe(disc), "resume": None}
        if (burned and disc and disc.drive == burned.drive and (not disc.mid or disc.mid == burned.mid)
                and disc.state in (DiscState.WRITTEN, DiscState.ERASABLE, DiscState.UNSUPPORTED)):
            shown["resume"] = {"media": burned.media, "mid": burned.mid}
        before = self.snapshot()
        if any(before[key] != value for key, value in shown.items()):
            self._update(**shown)

    @staticmethod
    def _describe(disc: DiscInfo | None) -> dict | None:
        if disc is None:
            return None
        family = disc.kind
        return {
            "state": disc.state.name, "media": disc.media, "family": disc.family, "mid": disc.mid,
            "sectors": disc.sectors, "reason": disc.reason, "drive_name": disc.drive_name,
            "burn_minutes": family.burn_minutes if family else 0,
            "experimental": disc.family == "bd",
        }

    def rescan(self) -> None:
        def work() -> None:
            self._find_drives()
            self._scan()

        if not self.busy:
            self._update(notice=None)
            self._background(work)

    def select_drive(self, letter: str) -> None:
        if self.busy or letter not in [d["letter"] for d in self.snapshot()["drives"]]:
            return
        self._disc = None
        self._update(drive=letter, disc=None, notice=None)
        self._background(self._scan)

    def move_tray(self, out: bool) -> None:
        drive = self.snapshot()["drive"]
        if self.busy or not drive:
            return
        self._update(scanning=True, notice=None)

        def work() -> None:
            try:
                (eject if out else close_tray)(drive)
            except DriveError as exc:
                self._update(notice=str(exc))
            self._scan()

        self._background(work)

    # -- a run ----------------------------------------------------------------------------

    def start(self, erase_ok: bool = False) -> None:
        disc = self._disc
        if self.busy or disc is None or not disc.can_calibrate or (disc.needs_erase and not erase_ok):
            return
        self._begin(disc, stages_for(disc), lambda calibrator, token: calibrator.run(self._recheck(disc), token))

    def _recheck(self, expected: DiscInfo) -> DiscInfo:
        """Someone may have swapped the disc since it was shown; never burn or erase one they didn't agree to."""
        with self._probe_lock:
            now = read_disc_info(find_discprobe(), expected.drive)
        if (now.state, now.media, now.mid) != (expected.state, expected.media, expected.mid):
            raise CalibrationError("The disc in the drive changed. Check it and start again. Nothing was burned.")
        return now

    def measure_again(self) -> None:
        burned = load_last_burn()
        if self.busy or burned is None:
            return
        self._begin(burned, stages_for(burned, burned=True), lambda calibrator, token: calibrator.measure_burned(burned, token))

    def practice(self) -> None:
        if not self.busy:
            self._begin(PRACTICE_DISC, stages_for(PRACTICE_DISC),
                        lambda calibrator, token: calibrator.run(PRACTICE_DISC, token), practice=True)

    def _begin(self, disc: DiscInfo, stages: list[Stage], work: Callable[[Calibrator, CancelToken], CalibrationResult],
               practice: bool = False) -> None:
        token = CancelToken()
        run = {
            "practice": practice, "family": disc.family, "media": disc.media, "mid": disc.mid, "pass": 1,
            "stages": [{"key": s.value, "status": "pending", "fraction": None, "detail": ""} for s in stages],
            "stage": stages[0].value, "points": [], "burned": Stage.BURN not in stages,
        }
        self._log.clear()
        self._token = token
        self._update(view="running", run=run, result=None, error=None, notice=None)

        def on_event(event) -> None:
            self._on_event(event)
            if isinstance(event, StageDone) and event.stage is Stage.BURN and not practice:
                save_last_burn(replace(disc, state=DiscState.BLANK))

        def body() -> None:
            try:
                with keep_awake():
                    calibrator = (PracticeCalibrator if practice else Calibrator)(find_discprobe(), on_event)
                    result = work(calibrator, token)
                self._finished(disc, result, practice)
            except Cancelled:
                self._add_log("Cancelled")
                self._update(view="idle", notice="Stopped.")
                self._scan()
            except (CalibrationError, ProbeError, ToolNotFound, library.LibraryError) as exc:
                self._failed(str(exc), practice)
            except Exception as exc:  # a bug must end on the error screen, not leave a frozen progress bar
                self._failed(f"Something unexpected went wrong.\n{exc!r}", practice)
            finally:
                self._token = None

        self._background(body)

    def _on_event(self, event) -> None:
        if isinstance(event, LogLine):
            self._add_log(event.text)
            return

        def change(state: dict) -> None:
            run = state["run"]
            if isinstance(event, Point):
                run["points"].append({"r": round(event.radius_mm, 3), "err": event.error_deg})
            elif isinstance(event, NewPass):
                run["points"] = []
                run["pass"] += 1
            else:
                keys = [s["key"] for s in run["stages"]]
                index = keys.index(event.stage.value)
                stage = run["stages"][index]
                if isinstance(event, StageDone):
                    stage.update(status="done", fraction=1.0, detail=event.detail)
                    if event.stage is Stage.BURN:
                        run["burned"] = True
                else:
                    stage.update(status="active", fraction=event.fraction, detail=event.detail)
                    run["stage"] = event.stage.value
                    for later in run["stages"][index + 1:]:
                        later.update(status="pending", fraction=None, detail="")

        self._update(change)

    def _finished(self, disc: DiscInfo, result: CalibrationResult, practice: bool) -> None:
        shown = {
            "id": result.preset_id, "name": result.preset_name, "media": disc.media, "mid": disc.mid,
            "family": disc.family, "pitch_um": result.fit.pitch_um, "angle_sigma_deg": result.fit.angle_sigma_deg,
            "points": result.points, "radii_only": result.fit.radii_only, "notes": list(result.notes),
            "practice": practice,
        }
        if not practice:
            _last_burn_file().unlink(missing_ok=True)
            library.remember(disc.family, result.preset_id, {
                "media": disc.media, "mid": disc.mid, "drive": disc.drive_name, "pitch_um": result.fit.pitch_um,
                "angle_sigma_deg": result.fit.angle_sigma_deg, "points": result.points, "radii_only": result.fit.radii_only,
            })
            self.refresh_library()
        self.refresh_studio()
        self._update(view="done", result=shown)

    def _failed(self, message: str, practice: bool) -> None:
        self._add_log(message)
        summary, _, detail = message.partition("\n")
        burned = self.snapshot()["run"]["burned"]
        self._update(view="error", error={
            "message": summary, "detail": detail, "practice": practice,
            "can_measure": burned and not practice and load_last_burn() is not None,
        })

    def cancel(self) -> None:
        if self._token:
            self._token.cancel()

    def home(self) -> None:
        """Leave the result or error screen."""
        if not self.busy:
            self._update(view="idle", result=None, error=None, run=None, notice=None)
            self._background(self._scan)

    # -- calibrations and DiscImageStudio ---------------------------------------------------

    def refresh_library(self) -> None:
        rows = [
            {"id": r["preset"]["id"], "name": r["preset"]["displayName"], "family": r["family"], **r["meta"]}
            for r in library.records()
        ]
        self._update(library=rows)

    def refresh_studio(self) -> None:
        exe = find_dis_exe()
        self._update(lambda s: s["studio"].update(path=str(exe) if exe else None))

    def set_studio(self, path: str) -> None:
        save_setting("dis_exe", path)
        self.refresh_studio()

    def open_in_studio(self, preset_id: str) -> str:
        """Start DiscImageStudio with this calibration first in its Recent list. Returns "opened", "missing" or "running"."""
        if find_dis_exe() is None:
            self.refresh_studio()
            return "missing"
        if studio.is_running():  # it reads its presets and Recent list only when it starts
            return "running"
        record, project = library.prepare(preset_id)
        studio.put_first_in_recent(project, project.stem, record["family"])
        studio.launch()
        return "opened"

    def get_studio(self) -> None:
        if self._download:
            return
        token = self._download = CancelToken()
        shown = [0.0]

        def progress(fraction: float) -> None:
            if fraction - shown[0] >= 0.01 or fraction >= 1:
                shown[0] = fraction
                self._update(lambda s: s["studio"].update(download=fraction))

        def work() -> None:
            error = None
            try:
                studio.download(token, progress)
            except studio.StudioError as exc:
                error = str(exc)
            except Cancelled:
                pass
            finally:
                self._download = None
            self._update(lambda s: s["studio"].update(download=None, error=error))
            self.refresh_studio()

        self._update(lambda s: s["studio"].update(download=0.0, error=None))
        self._background(work)

    def cancel_download(self) -> None:
        if self._download:
            self._download.cancel()

    # -- disk space -----------------------------------------------------------------------

    @staticmethod
    def pattern_bytes() -> int:
        return sum(p.stat().st_size for p in patterns_dir().glob("*.iso")) if patterns_dir().is_dir() else 0

    def clear_patterns(self) -> None:
        if self.busy:
            return
        for family in FAMILIES.values():
            (patterns_dir() / family.pattern_file).unlink(missing_ok=True)

    # -- tests and screenshots ------------------------------------------------------------

    def settle(self, timeout: float = 120) -> dict:
        """Block until no run is in progress."""
        deadline = time.monotonic() + timeout
        while self.busy and time.monotonic() < deadline:
            time.sleep(0.05)
        return self.snapshot()
