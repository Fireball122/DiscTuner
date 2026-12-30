"""The calibration pipeline: (erase), burn a test pattern, read it back, install the preset.

Everything heavy is delegated to disc-probe (pattern, geometry fit, preset export) and to
its IMAPI2 burn script. This module sequences those steps, turns their output into
progress events, and stops cleanly when cancelled.
"""

from __future__ import annotations

import enum
import json
import math
import os
import re
import shutil
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path

from .disc import DiscInfo, DiscState, ProbeError, read_disc_info
from .media import SECTOR_BYTES, Family
from .paths import data_dir, dis_presets_file
from .procs import CancelToken, discprobe_command, powershell, stream, tool_env
from .project import ProjectError, write_project

SETTLE_SECONDS = 25  # the drive needs to spin the reloaded disc up before timing is steady
RELOAD_TIMEOUT_SECONDS = 180
ERASE_READY_TIMEOUT_SECONDS = 90
SPARE_DISK_BYTES = 300_000_000  # room to leave beyond the test pattern
ERASE_SCRIPT = Path(__file__).parent / "scripts" / "erase_disc.ps1"

DATA_INNER_MM, DATA_OUTER_MM = 24.0, 58.0


class Stage(enum.Enum):
    ERASE = "erase"
    PATTERN = "pattern"
    BURN = "burn"
    RELOAD = "reload"
    MEASURE = "measure"
    INSTALL = "install"


def stages_for(disc: DiscInfo, *, burned: bool = False) -> list[Stage]:
    """The steps of a run; `burned` means the disc already holds the test pattern."""
    if burned:
        return [Stage.RELOAD, Stage.MEASURE, Stage.INSTALL]
    return [s for s in Stage if s is not Stage.ERASE or disc.needs_erase]


@dataclass(frozen=True)
class Progress:
    """A stage is running. `fraction` is None when its length is unknown."""

    stage: Stage
    fraction: float | None
    detail: str = ""


@dataclass(frozen=True)
class StageDone:
    stage: Stage
    detail: str = ""


@dataclass(frozen=True)
class Point:
    """One place on the disc was measured. The error is None when only the rotation time was read there."""

    radius_mm: float
    error_deg: float | None


@dataclass(frozen=True)
class NewPass:
    """The disc is being measured again from the start, at another read speed."""


@dataclass(frozen=True)
class LogLine:
    text: str


Event = Progress | StageDone | Point | NewPass | LogLine


@dataclass(frozen=True)
class Fit:
    pitch_um: float
    residual_deg: float | None
    angle_sigma_deg: float | None  # expected angle error over the picture area
    radii_only: bool  # timed at constant linear speed: gives the radii, cannot place a picture


@dataclass(frozen=True)
class CalibrationResult:
    fit: Fit
    points: int
    preset_name: str
    preset_id: str
    notes: tuple[str, ...] = ()
    project: Path | None = None


class CalibrationError(RuntimeError):
    """A step failed; the message is meant for the person at the screen."""


_RUNG = re.compile(r"\b(?:rung|zone)\s+(\d+)/(\d+)", re.IGNORECASE)
_PERCENT = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*%")
_ESTIMATE = re.compile(r"about\s+(\d+)\s*min", re.IGNORECASE)
_FREE_SECTORS = re.compile(r"free sectors:\s*(\d+)")
_STOPPED = re.compile(r"^stopped:\s*(.+)$", re.IGNORECASE)
_REFUSED = re.compile(r"Not installing this geo result:\s*(.+)$")


def parse_percent(line: str) -> float | None:
    match = _PERCENT.match(line)
    return float(match.group(1)) / 100 if match else None


def radius_at(fraction: float) -> float:
    """Radius a given share of the track reaches; the area recorded grows with r squared."""
    fraction = min(max(fraction, 0.0), 1.0)
    return math.sqrt(DATA_INNER_MM**2 + fraction * (DATA_OUTER_MM**2 - DATA_INNER_MM**2))


def read_fit(summary: dict) -> Fit:
    """The headline numbers of a geo run. Angle fits and constant-linear-speed fits differ."""
    fit = summary["fit"]
    if "pitch_um_at_bit" in fit:
        sigma = fit.get("angle_sigma_deg")
        return Fit(float(fit["pitch_um_at_bit"]), float(fit["residual_rms_deg"]),
                   float(sigma) if sigma is not None else None, radii_only=False)
    if fit.get("model") == "clv":
        return Fit(float(fit["pitch_um"]), None, None, radii_only=True)
    raise KeyError("fit")


def preset_identity(disc: DiscInfo) -> tuple[str, str]:
    """Name and id DiscImageStudio will show and key the preset by."""
    name = f"{disc.media} ({disc.mid}, Calibrated)" if disc.mid else f"{disc.media} (Calibrated)"
    preset_id = re.sub(r"[^a-z0-9]+", "-", (disc.mid or disc.media).lower()).strip("-") + "-calibrated"
    return name, preset_id


def format_clock(seconds: float) -> str:
    minutes, secs = divmod(int(seconds), 60)
    return f"{minutes}:{secs:02d}"


def patterns_dir() -> Path:
    return data_dir() / "patterns"


@dataclass(frozen=True)
class _Measurement:
    summary: Path
    fit: Fit
    points: int


class Calibrator:
    def __init__(self, discprobe_dir: Path, emit: Callable[[Event], None]) -> None:
        self._dir = discprobe_dir
        self._emit = emit
        self._env = tool_env(discprobe_dir)

    # -- public ---------------------------------------------------------------------------

    def run(self, disc: DiscInfo, token: CancelToken) -> CalibrationResult:
        family = disc.kind
        if family is None or not disc.can_calibrate:
            raise CalibrationError("Calibration needs a blank, or erasable, CD, DVD or Blu-ray recordable disc.")
        self._check_disk_space(family)

        if disc.needs_erase:
            disc = self._erase(disc, token)
        disc = self._with_capacity(disc, token)
        iso = self._prepare_pattern(family, family.pattern_length(disc.sectors), token)
        self._burn(disc, family, iso, token)
        if not family.keep_pattern:
            iso.unlink(missing_ok=True)
        return self.measure_burned(disc, token)

    def measure_burned(self, disc: DiscInfo, token: CancelToken) -> CalibrationResult:
        """Everything after the burn. `disc` is what the drive said while it was still blank:
        a written disc no longer reports the capacity and maker code a preset needs."""
        family = disc.kind
        assert family is not None
        self._reload(disc, token)
        return self._measure_and_install(disc, family, token)

    # -- steps ----------------------------------------------------------------------------

    def _check_disk_space(self, family: Family) -> None:
        """Before anything touches the disc: the test pattern is as large as the disc itself."""
        size = family.pattern_sectors * SECTOR_BYTES
        try:
            if (patterns_dir() / family.pattern_file).stat().st_size == size:
                return
        except OSError:
            pass
        patterns_dir().mkdir(parents=True, exist_ok=True)
        free = shutil.disk_usage(patterns_dir()).free
        if free < size + SPARE_DISK_BYTES:
            raise CalibrationError(
                f"Calibrating a {family.name} needs {(size + SPARE_DISK_BYTES) / 1e9:.1f} GB free on "
                f"{patterns_dir().drive or 'the system drive'}, and only {free / 1e9:.1f} GB is. "
                "Free some space and start again. The disc was not touched.")

    def _erase(self, disc: DiscInfo, token: CancelToken) -> DiscInfo:
        self._progress(Stage.ERASE, None, "Erasing")
        result = stream(
            powershell(["-File", str(ERASE_SCRIPT), "-Drive", disc.drive]),
            token, on_line=lambda line: self._emit(LogLine(line)),
        )
        if not result.ok:
            raise CalibrationError(f"The disc could not be erased.\n{result.tail()}")
        fresh = self._await_disc(
            Stage.ERASE, disc.drive, lambda d: d.can_calibrate, ERASE_READY_TIMEOUT_SECONDS, token,
            "The disc did not come back after erasing. Close the tray and try again.",
        )
        self._done(Stage.ERASE)
        return replace(disc, state=DiscState.BLANK, sectors=fresh.sectors or disc.sectors)

    def _with_capacity(self, disc: DiscInfo, token: CancelToken) -> DiscInfo:
        """A blank Blu-ray reports no capacity to `info`, but IMAPI knows how much room is free."""
        if disc.sectors:
            return disc
        self._progress(Stage.PATTERN, None, "Reading capacity")
        found: list[int] = []

        def on_line(line: str) -> None:
            self._emit(LogLine(line))
            if (match := _FREE_SECTORS.search(line)):
                found.append(int(match.group(1)))

        script = self._dir / "tools" / "burn_imapi.ps1"
        stream(powershell(["-File", str(script), "-Drive", disc.drive]), token, cwd=self._dir, on_line=on_line)
        return replace(disc, sectors=found[0]) if found else disc

    def _prepare_pattern(self, family: Family, sectors: int, token: CancelToken) -> Path:
        """The random-data pattern is deterministic, so one copy is reused for every disc."""
        iso = patterns_dir() / family.pattern_file
        if self._has_length(iso, sectors):
            self._done(Stage.PATTERN, "Already on this PC")
            return iso

        iso.parent.mkdir(parents=True, exist_ok=True)
        partial = iso.with_name(iso.stem + ".part.iso")
        self._progress(Stage.PATTERN, None, "Starting")

        def on_line(line: str) -> None:
            self._emit(LogLine(line))
            fraction = parse_percent(line)
            if fraction is not None:
                self._progress(Stage.PATTERN, fraction, f"{fraction:.0%}")

        try:
            result = stream(
                discprobe_command("random", "--media", family.key, "--sectors", str(sectors), "--output", str(partial)),
                token, cwd=self._dir, env=self._env, on_line=on_line,
            )
            if not result.ok:
                raise CalibrationError(f"The test pattern could not be created.\n{result.tail()}")
            os.replace(partial, iso)
        finally:
            for leftover in iso.parent.glob(partial.stem + "*"):  # the pattern and disc-probe's notes beside it
                leftover.unlink(missing_ok=True)
        self._done(Stage.PATTERN)
        return iso

    @staticmethod
    def _has_length(iso: Path, sectors: int) -> bool:
        try:
            return iso.stat().st_size == sectors * SECTOR_BYTES
        except OSError:
            return False

    def _burn(self, disc: DiscInfo, family: Family, iso: Path, token: CancelToken) -> None:
        script = self._dir / "tools" / "burn_imapi.ps1"
        cmd = powershell([
            "-File", str(script), "-Drive", disc.drive, "-Iso", str(iso),
            "-Speed", str(family.write_speed), "-Burn", "-Reload",
        ])
        state = {"started": None, "estimate": None}
        self._progress(Stage.BURN, None, "Starting")

        def on_line(line: str) -> None:
            self._emit(LogLine(line))
            if line.startswith("Writing ..."):
                state["started"] = time.monotonic()
            estimate = _ESTIMATE.search(line)
            if estimate:
                state["estimate"] = int(estimate.group(1)) * 60

        def on_tick() -> None:
            # IMAPI2 reports no progress during Write(), so this is elapsed time against the
            # script's own estimate from the write speed.
            if state["started"] is None:
                return
            elapsed = time.monotonic() - state["started"]
            if not state["estimate"]:
                self._progress(Stage.BURN, None, f"{format_clock(elapsed)} so far")
                return
            left = state["estimate"] - elapsed
            detail = f"About {format_clock(left)} left" if left > 0 else "Closing the disc, this can take a few minutes"
            self._progress(Stage.BURN, min(elapsed / state["estimate"], 0.99), detail)

        result = stream(cmd, token, cwd=self._dir, on_line=on_line, on_tick=on_tick)
        if not result.ok:
            raise CalibrationError(f"The burn failed.\n{result.tail()}")
        self._done(Stage.BURN)

    def _reload(self, disc: DiscInfo, token: CancelToken) -> None:
        """Wait for the burned disc to come back, then let the drive settle."""
        def burned(now: DiscInfo) -> bool:
            if now.state is DiscState.BLANK:
                raise CalibrationError("The disc in the drive is blank, so there is no test pattern to measure.")
            # A burned RW disc still reads as erasable, and a closed CD-R reports itself as CD-ROM
            # (unsupported for a new run, but readable, which is all the measurement needs).
            return now.state in (DiscState.WRITTEN, DiscState.ERASABLE, DiscState.UNSUPPORTED)

        self._await_disc(
            Stage.RELOAD, disc.drive, burned, RELOAD_TIMEOUT_SECONDS, token,
            "The burned disc did not come back. Push the tray in, then measure it again.",
        )
        for remaining in range(SETTLE_SECONDS, 0, -1):
            self._progress(Stage.RELOAD, 1 - remaining / SETTLE_SECONDS, "Letting the drive settle")
            token.sleep(1)
        self._done(Stage.RELOAD)

    def _await_disc(
        self, stage: Stage, drive: str, accept: Callable[[DiscInfo], bool], timeout_s: float,
        token: CancelToken, timeout_message: str,
    ) -> DiscInfo:
        waiting = {
            DiscState.TRAY_OPEN: "Close the tray",
            DiscState.NO_DISC: "Waiting for the disc",
            DiscState.LOADING: "The drive is reading the disc",
        }
        deadline = time.monotonic() + timeout_s
        while True:
            token.raise_if_cancelled()
            now: DiscInfo | None
            try:
                now = read_disc_info(self._dir, drive)
            except ProbeError as exc:
                now = None
                self._emit(LogLine(str(exc)))
            if now is not None and accept(now):
                return now
            if time.monotonic() > deadline:
                raise CalibrationError(timeout_message)
            self._progress(stage, None, waiting.get(now.state, "Waiting") if now else "Waiting for the drive")
            token.sleep(3)

    def _measure_and_install(self, disc: DiscInfo, family: Family, token: CancelToken) -> CalibrationResult:
        """Measure at one read speed after another until disc-probe accepts the result.

        A drive may refuse to hold a constant rotation speed at one setting, or read too unevenly
        for the precision a picture needs. Reading again is free; burning again costs a disc.
        """
        reasons: list[str] = []
        radii_only: _Measurement | None = None
        for index, speed in enumerate(family.speeds):
            if index:
                self._emit(NewPass())
            measured = self._measure(disc, family, speed, token)
            if isinstance(measured, str):
                reasons.append(measured)
            elif measured.fit.radii_only:
                radii_only = measured
            else:
                refused = self._export(disc, family, measured, token)
                if refused is None:
                    return self._finish(disc, family, measured)
                reasons.append(refused)
            self._emit(LogLine(f"Read speed {speed or 'default'} gave no usable result; trying the next"))
        if radii_only is not None:
            refused = self._export(disc, family, radii_only, token)
            if refused is None:
                return self._finish(disc, family, radii_only)
            reasons.append(refused)
        raise CalibrationError(
            "This drive could not measure the disc precisely enough at any speed. "
            f"The disc is fine and can be measured again.\n{reasons[-1]}")

    def _measure(self, disc: DiscInfo, family: Family, speed: str, token: CancelToken) -> _Measurement | str:
        """One pass over the disc. A string says why this read speed cannot work."""
        count = points = 0
        result_dir: Path | None = None
        stopped: str | None = None
        started = time.monotonic()
        self._progress(Stage.MEASURE, 0.0, "Finding a steady speed")

        def on_line(line: str) -> None:
            nonlocal count, points, result_dir, stopped
            try:
                event = json.loads(line)
            except ValueError:
                event = {"type": "log", "text": line}
            kind = event.get("type")
            if kind == "log":
                text = str(event.get("text", ""))
                self._emit(LogLine(text))
                if (halt := _STOPPED.match(text.strip())):
                    stopped = halt.group(1)
            elif kind == "geo_point":
                points += 1
                self._emit(Point(float(event["radius_mm"]), float(event["residual_deg"])))
            elif kind == "progress" and (step := _RUNG.search(event.get("stage") or "")):
                count, total = int(step.group(1)), int(step.group(2))
                if step.group(0).lower().startswith("zone") and event.get("lba") and disc.sectors:
                    self._emit(Point(radius_at(event["lba"] / disc.sectors), None))
                    points += 1
                self._progress(Stage.MEASURE, min(count / total, 1.0), f"Point {count} of {total}")
            elif kind == "result" and event.get("path"):
                result_dir = Path(event["path"])

        def on_tick() -> None:
            if count == 0:  # before the first point, show that something is happening
                self._progress(Stage.MEASURE, 0.0, f"Finding a steady speed, {format_clock(time.monotonic() - started)}")

        command = ["geo", "--media", family.key, *self._geo_source(disc), "--json", "--out", str(data_dir() / "results")]
        command += ["--speed", speed] if speed else []
        result = stream(
            discprobe_command(*command, *family.geo_args), token, cwd=self._dir, env=self._env,
            on_line=on_line, on_tick=on_tick, split_stderr=True,
        )
        summary = result_dir / "summary.json" if result_dir else None
        if not result.ok:
            reason = stopped or result.tail(3)
            if stopped and "constant speed" in stopped:
                return reason
            raise CalibrationError(f"The measurement stopped. The disc can be measured again.\n{reason}")
        if summary is None or not summary.is_file():
            raise CalibrationError("The measurement finished without a result. The disc can be measured again.")
        try:
            fit = read_fit(json.loads(summary.read_text(encoding="utf-8")))
        except (OSError, KeyError, TypeError, ValueError) as exc:
            raise CalibrationError(f"The measurement gave no usable numbers ({summary}: {exc!r}).") from exc
        self._done(Stage.MEASURE, f"{points} points")
        return _Measurement(summary, fit, points)

    def _geo_source(self, disc: DiscInfo) -> list[str]:
        return ["--drive", disc.drive]

    def _export(self, disc: DiscInfo, family: Family, measured: _Measurement, token: CancelToken) -> str | None:
        """Install the preset. A string is disc-probe's reason for refusing the measurement."""
        self._progress(Stage.INSTALL, None, "Adding the preset")
        name, preset_id = preset_identity(disc)
        sectors = disc.sectors or family.pattern_length(0)
        refused: list[str] = []

        def on_line(line: str) -> None:
            self._emit(LogLine(line))
            if (match := _REFUSED.search(line)):
                refused.append(match.group(1))

        result = stream(
            discprobe_command(
                "disexport", "--media", family.key, "--geo", str(measured.summary), "--sectors", str(sectors),
                "--name", name, "--id", preset_id, "--install", "--replace", "--dis-presets", str(dis_presets_file()),
            ),
            token, cwd=self._dir, env=self._env, on_line=on_line,
        )
        if result.ok:
            return None
        if refused:
            return refused[0]
        raise CalibrationError(f"DiscImageStudio's preset could not be written.\n{result.tail()}")

    def _finish(self, disc: DiscInfo, family: Family, measured: _Measurement) -> CalibrationResult:
        name, preset_id = preset_identity(disc)
        try:
            project = write_project(family.key, preset_id, name)
        except ProjectError as exc:
            raise CalibrationError(f"The preset was added, but the project file was not. {exc}") from exc
        self._done(Stage.INSTALL)
        return self._result(disc, family, measured, project)

    def _result(self, disc: DiscInfo, family: Family, measured: _Measurement, project: Path | None) -> CalibrationResult:
        name, preset_id = preset_identity(disc)
        notes = [family.note] if family.note else []
        if measured.fit.radii_only:
            notes.insert(0, "This drive only gave the radii, which is not enough to place a picture. "
                            "Finish with Coarse, Boundary and Fine calibration in DiscImageStudio.")
        return CalibrationResult(measured.fit, measured.points, name, preset_id, tuple(notes), project)

    # -- helpers --------------------------------------------------------------------------

    def _progress(self, stage: Stage, fraction: float | None, detail: str = "") -> None:
        self._emit(Progress(stage, fraction, detail))

    def _done(self, stage: Stage, detail: str = "") -> None:
        self._emit(StageDone(stage, detail))


class PracticeCalibrator(Calibrator):
    """The same run without a drive: disc-probe's simulated disc is measured, nothing is burned or installed."""

    STEP_SECONDS = 5

    def _check_disk_space(self, family: Family) -> None:
        pass

    def _prepare_pattern(self, family: Family, sectors: int, token: CancelToken) -> Path:
        self._play(Stage.PATTERN, 1, "", token)
        return Path()

    def _burn(self, disc: DiscInfo, family: Family, iso: Path, token: CancelToken) -> None:
        self._play(Stage.BURN, self.STEP_SECONDS, "Pretending to burn", token)

    def _reload(self, disc: DiscInfo, token: CancelToken) -> None:
        self._play(Stage.RELOAD, 1, "", token)

    def _geo_source(self, disc: DiscInfo) -> list[str]:
        return ["--sim", "cav"]

    def _measure_and_install(self, disc: DiscInfo, family: Family, token: CancelToken) -> CalibrationResult:
        measured = self._measure(disc, family, family.speeds[0], token)
        if isinstance(measured, str):
            raise CalibrationError(measured)
        self._done(Stage.INSTALL, "Skipped in practice")
        return self._result(disc, family, measured, None)

    def _play(self, stage: Stage, seconds: float, detail: str, token: CancelToken) -> None:
        steps = max(int(seconds * 10), 1)
        for step in range(steps):
            self._progress(stage, step / steps, detail)
            token.sleep(0.1)
        self._done(stage)
