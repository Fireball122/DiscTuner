"""DiscImageStudio: getting it, starting it, and making a project the first thing it shows."""

from __future__ import annotations

import datetime
import hashlib
import json
import platform
import re
import subprocess
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path

from . import __version__
from .paths import dis_data_dir, find_dis_exe, studio_install_dir, write_json
from .procs import Cancelled, CancelToken, run

RELEASES = "https://github.com/JiaFeiMiao-K-Cat/DiscImageStudio/releases/"
RECENT_LIMIT = 12  # DiscImageStudio's own


class StudioError(RuntimeError):
    """The message is meant for the person at the screen."""


def is_running() -> bool:
    result = run(["tasklist", "/FO", "CSV", "/NH"], timeout=20)
    return any(line.lower().startswith('"discimagestudio') for line in result.lines)


def put_first_in_recent(project: Path, name: str, family: str) -> None:
    """Put the project at the top of the list on DiscImageStudio's home page.

    It has no command-line argument for opening a project. The list is read when it starts.
    """
    path = dis_data_dir() / "recent-projects.json"
    try:
        entries = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        entries = []  # DiscImageStudio treats an unreadable list as empty too
    entries = [e for e in entries if isinstance(e, dict)] if isinstance(entries, list) else []
    same = str(project).lower()
    previous = next((e for e in entries if str(e.get("projectPath", "")).lower() == same), {})
    entry = {
        "name": name, "discFamily": family, "projectPath": str(project),
        "thumbnailPngBase64": previous.get("thumbnailPngBase64"),
        "lastOpenedUtc": datetime.datetime.now(datetime.UTC).isoformat(),
    }
    others = [e for e in entries if str(e.get("projectPath", "")).lower() != same]
    try:
        write_json(path, [entry, *others][:RECENT_LIMIT])
    except OSError as exc:
        raise StudioError(f"DiscImageStudio's Recent list could not be updated: {exc}") from exc


def launch() -> None:
    exe = find_dis_exe()
    if exe is None:
        raise StudioError("DiscImageStudio is not on this PC yet.")
    try:
        subprocess.Popen([str(exe)], cwd=exe.parent, close_fds=True)
    except OSError as exc:
        raise StudioError(f"DiscImageStudio would not start: {exc}") from exc


def _open(url: str):
    request = urllib.request.Request(url, headers={"User-Agent": f"DiscTuner/{__version__}"})
    return urllib.request.urlopen(request, timeout=30)


def download(token: CancelToken, on_progress: Callable[[float], None]) -> Path:
    """Fetch the latest official build and check it against the hash its author published."""
    try:
        with _open(RELEASES + "latest/download/latest.json") as response:
            latest = json.load(response)
        asset = latest["assets"]["win-arm64" if platform.machine().upper() == "ARM64" else "win-x64"]
        url, digest, size = str(asset["url"]), str(asset["sha256"]).lower(), int(asset["size"])
        name = url.rsplit("/", 1)[-1]
        if not url.startswith(RELEASES + "download/") or not re.fullmatch(r"DiscImageStudio[\w.-]*\.exe", name):
            raise StudioError("DiscImageStudio's release has an unexpected download address. Get it from its web page.")
        target = studio_install_dir() / name
        partial = target.with_name(name + ".part")
        target.parent.mkdir(parents=True, exist_ok=True)
        seen, done = hashlib.sha256(), 0
        try:
            with _open(url) as response, open(partial, "wb") as out:
                while chunk := response.read(1 << 18):
                    token.raise_if_cancelled()
                    out.write(chunk)
                    seen.update(chunk)
                    done += len(chunk)
                    on_progress(min(done / size, 1.0))
            if seen.hexdigest() != digest:
                raise StudioError("The download did not match the published checksum, so it was deleted. Try again.")
            partial.replace(target)
        finally:
            partial.unlink(missing_ok=True)
        return target
    except (StudioError, Cancelled):
        raise
    except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
        reason = getattr(exc, "reason", exc)
        raise StudioError(f"The download did not work ({reason}). Check your connection and try again.") from exc
    except (OSError, KeyError, TypeError, ValueError) as exc:
        raise StudioError(f"DiscImageStudio could not be downloaded: {exc}") from exc
