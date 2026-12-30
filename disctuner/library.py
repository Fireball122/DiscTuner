"""Calibrations: kept, shared as one file, and put into DiscImageStudio.

A calibration is a DiscImageStudio preset plus where it came from. DiscTuner keeps its own copy of
each, so one can be put back after DiscImageStudio's preset file is edited or replaced.
"""

from __future__ import annotations

import datetime
import json
import math
import re
import shutil
from pathlib import Path

from .paths import data_dir, dis_presets_file, write_json
from .project import BD_SECTORS_PER_LAYER, PROJECT_FAMILIES, ProjectError, write_project

FILE_FORMAT = "disctuner-calibration"
FILE_SUFFIX = ".disctuner"
MAX_FILE_BYTES = 256 * 1024
MAX_RADIUS_MM = 60.0
MAX_SECTORS = {"cd": 460_000, "dvd": 2_400_000, "bd": BD_SECTORS_PER_LAYER}

# What a preset may hold besides id and displayName. DiscImageStudio refuses its whole preset file
# over one unknown or invalid field, so nothing else is ever written to it.
_NUMBERS = {
    "cd": ("innerRadiusMm", "outerRadiusMm", "linearVelocityMmPerSecond", "pitchLinear", "pitchQuadratic", "pitchCubic"),
    "dvd": ("innerRadiusMm", "outerRadiusMm", "channelBitLengthNm", "pitchLinear", "pitchQuadratic", "pitchCubic"),
    "bd": ("innerRadiusMm", "outerRadiusMm", "pitchLinear", "pitchQuadratic", "pitchCubic"),
}
_POSITIVE = ("linearVelocityMmPerSecond", "channelBitLengthNm")
_META_TEXT = ("media", "mid", "drive", "created")
_META_NUMBERS = ("pitch_um", "angle_sigma_deg", "points")


class LibraryError(RuntimeError):
    """The message is meant for the person at the screen."""


# -- DiscImageStudio's preset file ------------------------------------------------------------


def _read_presets() -> dict:
    path = dis_presets_file()
    try:
        text = path.read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        return {"schemaVersion": 4, "cdPresets": [], "dvdPresets": [], "bluRayPresets": []}
    except OSError as exc:
        raise LibraryError(f"DiscImageStudio's preset file could not be read: {exc}") from exc
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise LibraryError(f"DiscImageStudio's preset file is not valid JSON, so DiscTuner left it alone: {path}") from exc
    if not isinstance(data, dict):
        raise LibraryError(f"DiscImageStudio's preset file has an unexpected shape, so DiscTuner left it alone: {path}")
    return data


def _write_presets(data: dict) -> None:
    path = dis_presets_file()
    if path.exists():
        shutil.copy2(path, path.with_name(path.name + ".disctuner.bak"))
    # DiscImageStudio only knows Blu-ray presets from schema 4 on, and reads 2 and 3 as older forms of it.
    version = data.get("schemaVersion")
    data["schemaVersion"] = max(version, 4) if isinstance(version, int) else 4
    for spec in PROJECT_FAMILIES.values():
        data.setdefault(spec["presets"], [])
    try:
        write_json(path, data)
    except OSError as exc:
        raise LibraryError(f"DiscImageStudio's preset file could not be written: {exc}") from exc


def _preset_list(data: dict, family: str) -> list:
    return data.get(PROJECT_FAMILIES[family]["presets"]) or []


def installed_preset(family: str, preset_id: str) -> dict | None:
    return next((p for p in _preset_list(_read_presets(), family) if p.get("id") == preset_id), None)


def install_preset(family: str, preset: dict) -> None:
    data = _read_presets()
    presets = [p for p in _preset_list(data, family) if p.get("id") != preset["id"]]
    data[PROJECT_FAMILIES[family]["presets"]] = [*presets, preset]
    _write_presets(data)


def _uninstall_preset(family: str, preset_id: str) -> None:
    data = _read_presets()
    presets = _preset_list(data, family)
    kept = [p for p in presets if p.get("id") != preset_id]
    if len(kept) != len(presets):
        data[PROJECT_FAMILIES[family]["presets"]] = kept
        _write_presets(data)


# -- checking a calibration that came from somewhere else --------------------------------------


def _text(value, limit: int) -> str:
    return re.sub(r"[\x00-\x1f\x7f]+", " ", value).strip()[:limit] if isinstance(value, str) else ""


def _number(value) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    return value


def clean_preset(family: str, raw: dict) -> dict:
    """The preset with known fields only, or LibraryError if DiscImageStudio would refuse it."""
    if family not in PROJECT_FAMILIES or not isinstance(raw, dict):
        raise LibraryError("This file does not hold a CD, DVD or Blu-ray calibration.")
    spec = PROJECT_FAMILIES[family]
    preset = {
        "id": _text(raw.get("id"), 80),
        "displayName": _text(raw.get("displayName"), 120),
        "description": _text(raw.get("description"), 500) or "Calibrated with DiscTuner",
    }
    sectors = raw.get(spec["sectors"])
    if not preset["id"] or not preset["displayName"] or not isinstance(sectors, int) or isinstance(sectors, bool):
        raise LibraryError("This calibration is incomplete.")
    if not 0 < sectors <= MAX_SECTORS[family] or (family == "bd" and sectors % 32):
        raise LibraryError(f"This calibration has an impossible disc size ({sectors:,} sectors).")
    preset[spec["sectors"]] = sectors
    for key in _NUMBERS[family]:
        if key not in raw:
            continue
        value = _number(raw[key])
        if value is None or (key in _POSITIVE and value <= 0) or (key.startswith("pitch") and abs(value) > 1):
            raise LibraryError(f"This calibration has an invalid value for {key}.")
        preset[key] = value
    inner, outer = preset.get("innerRadiusMm", 0), preset.get("outerRadiusMm", 0)
    if not 0 < inner < outer <= MAX_RADIUS_MM:
        raise LibraryError(f"This calibration has impossible radii ({inner} to {outer} mm).")
    usable = raw.get("usableSectors")
    if isinstance(usable, int) and not isinstance(usable, bool) and 0 < usable <= sectors and usable % spec["unit"] == 0:
        preset["usableSectors"] = usable
    if family == "bd":
        preset["invertMapping"] = raw.get("invertMapping") is True
    return preset


def _clean_meta(raw) -> dict:
    raw = raw if isinstance(raw, dict) else {}
    meta: dict = {key: _text(raw.get(key), 80) for key in _META_TEXT}
    meta.update({key: _number(raw.get(key)) for key in _META_NUMBERS})
    meta["radii_only"] = raw.get("radii_only") is True
    return meta


# -- the library ------------------------------------------------------------------------------


def _records_dir() -> Path:
    return data_dir() / "calibrations"


def _record_file(preset_id: str) -> Path:
    if not re.fullmatch(r"[a-z0-9-]{1,80}", preset_id):
        raise LibraryError(f"Not a calibration: {preset_id!r}")
    return _records_dir() / f"{preset_id}.json"


def _save(family: str, preset: dict, meta: dict) -> dict:
    record = {"format": FILE_FORMAT, "version": 1, "family": family, "preset": preset, "meta": meta}
    write_json(_record_file(preset["id"]), record)
    return record


def remember(family: str, preset_id: str, meta: dict) -> dict:
    """Keep a copy of the preset that was just installed."""
    preset = installed_preset(family, preset_id)
    if preset is None:
        raise LibraryError(f"The preset {preset_id} is not in DiscImageStudio's preset file.")
    return _save(family, preset, _clean_meta({"created": _now(), **meta}))


def _now() -> str:
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def _load(path: Path) -> dict | None:
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
        family = record["family"]
        return {**record, "preset": clean_preset(family, record["preset"]), "meta": _clean_meta(record.get("meta"))}
    except (OSError, ValueError, KeyError, TypeError, LibraryError):
        return None


def records() -> list[dict]:
    """Every calibration, newest first, including presets earlier DiscTuner versions installed."""
    found = {r["preset"]["id"]: r for p in _records_dir().glob("*.json") if (r := _load(p))}
    try:
        data = _read_presets()
    except LibraryError:
        data = {}
    for family in PROJECT_FAMILIES:
        for preset in _preset_list(data, family):
            preset_id = str(preset.get("id", ""))
            if not re.fullmatch(r"[a-z0-9-]+-calibrated", preset_id) or preset_id in found:
                continue
            try:
                found[preset_id] = {"family": family, "preset": clean_preset(family, preset), "meta": _clean_meta({})}
            except LibraryError:
                continue
    return sorted(found.values(), key=lambda r: r["meta"]["created"], reverse=True)


def get(preset_id: str) -> dict:
    record = next((r for r in records() if r["preset"]["id"] == preset_id), None)
    if record is None:
        raise LibraryError("That calibration is no longer there.")
    return record


def prepare(preset_id: str) -> tuple[dict, Path]:
    """Make sure DiscImageStudio has this calibration's preset and an openable project for it."""
    record = get(preset_id)
    family, preset = record["family"], record["preset"]
    if installed_preset(family, preset_id) is None:
        install_preset(family, preset)
    try:
        return record, write_project(family, preset_id, preset["displayName"], replace=False)
    except ProjectError as exc:
        raise LibraryError(f"The project file could not be made: {exc}") from exc


def remove(preset_id: str) -> None:
    """Forget a calibration and take its preset out of DiscImageStudio. Project files stay."""
    record = get(preset_id)
    _uninstall_preset(record["family"], preset_id)
    _record_file(preset_id).unlink(missing_ok=True)


def file_name(record: dict) -> str:
    return re.sub(r"[^A-Za-z0-9 ._(),-]+", "_", record["preset"]["displayName"]) + FILE_SUFFIX


def export_to(preset_id: str, path: Path) -> None:
    record = get(preset_id)
    try:
        write_json(path, {"format": FILE_FORMAT, "version": 1, "family": record["family"],
                          "preset": record["preset"], "meta": record["meta"]})
    except OSError as exc:
        raise LibraryError(f"The file could not be saved: {exc}") from exc


def import_from(path: Path) -> dict:
    """Add a calibration someone shared. It never replaces one that is already here."""
    try:
        if path.stat().st_size > MAX_FILE_BYTES:
            raise LibraryError("This is not a DiscTuner calibration: the file is too large.")
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
    except OSError as exc:
        raise LibraryError(f"The file could not be read: {exc}") from exc
    except ValueError as exc:
        raise LibraryError("This is not a DiscTuner calibration file.") from exc
    if not isinstance(raw, dict) or raw.get("format") != FILE_FORMAT:
        raise LibraryError("This is not a DiscTuner calibration file.")
    if raw.get("version") != 1:
        raise LibraryError("This calibration was saved by a newer DiscTuner. Update DiscTuner, then import it.")
    family = raw.get("family")
    preset = clean_preset(family if isinstance(family, str) else "", raw.get("preset"))

    data = _read_presets()
    known = {r["preset"]["id"]: r["preset"] for r in records()}
    taken = set(known) | {p.get("id") for f in PROJECT_FAMILIES for p in _preset_list(data, f)}
    # A fresh id of our own shape: the file's id could name one of DiscImageStudio's built-in presets.
    stem = re.sub(r"[^a-z0-9]+", "-", preset["id"].lower()).strip("-").removesuffix("-calibrated")[:50] or "shared"
    name, number = preset["displayName"], 1
    while True:
        suffix = "" if number == 1 else f"-{number}"
        candidate = {**preset, "id": f"{stem}{suffix}-calibrated", "displayName": name if number == 1 else f"{name} ({number})"}
        if known.get(candidate["id"]) == candidate:
            return get(candidate["id"])  # imported before
        if candidate["id"] not in taken:
            break
        number += 1
    install_preset(family, candidate)
    return _save(family, candidate, _clean_meta(raw.get("meta")))
