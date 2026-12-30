"""Build what people download: the installer, the portable zip and their checksums.

    python packaging/build.py runtime   fetch disc-probe's Windows package into runtime/ (enough to run from source)
    python packaging/build.py           build everything into dist/
    python packaging/build.py notes     print this version's part of the changelog

Needs only the Python standard library, Inno Setup 6 and the C# compiler that comes with Windows.
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PACKAGING = ROOT / "packaging"
CACHE = ROOT / "build"
DIST = ROOT / "dist"
RUNTIME = ROOT / "runtime"

# disc-probe's own Windows package, shipped unchanged: its code and the Python that runs it and DiscTuner.
DISCPROBE_VERSION = "1.0.2"
DISCPROBE_SHA256 = "8ee546d443b1eba9633f05441f4206baa287647ffa84326a606e8d7a1922ae4a"
DISCPROBE_NAME = f"disc-probe-{DISCPROBE_VERSION}-win64"
DISCPROBE_URL = f"https://github.com/Ashley-QwQ/disc-probe/releases/download/v{DISCPROBE_VERSION}/{DISCPROBE_NAME}.zip"

APP_FILES = ("disctuner.pyw", "LICENSE", "README.md", "CHANGELOG.md")


def version() -> str:
    text = (ROOT / "disctuner" / "__init__.py").read_text(encoding="utf-8")
    return re.search(r'__version__ = "([^"]+)"', text).group(1)


def sha256(path: Path) -> str:
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def fetch_runtime() -> None:
    marker = RUNTIME / "release-build.json"
    stamp = RUNTIME / ".disc-probe"
    if marker.is_file() and stamp.is_file() and stamp.read_text() == DISCPROBE_SHA256:
        print(f"runtime/ already holds disc-probe {DISCPROBE_VERSION}")
        return
    CACHE.mkdir(exist_ok=True)
    archive = CACHE / f"{DISCPROBE_NAME}.zip"
    if not archive.is_file() or sha256(archive) != DISCPROBE_SHA256:
        print(f"Downloading {DISCPROBE_URL}")
        urllib.request.urlretrieve(DISCPROBE_URL, archive)
    if sha256(archive) != DISCPROBE_SHA256:
        raise SystemExit(f"{archive} does not match the expected checksum")
    shutil.rmtree(RUNTIME, ignore_errors=True)
    unpacked = CACHE / DISCPROBE_NAME
    shutil.rmtree(unpacked, ignore_errors=True)
    with zipfile.ZipFile(archive) as z:
        z.extractall(CACHE)
    unpacked.rename(RUNTIME)
    stamp.write_text(DISCPROBE_SHA256)
    print(f"runtime/ holds disc-probe {DISCPROBE_VERSION}")


def build_launcher(target: Path) -> None:
    csc = Path(os.environ["SYSTEMROOT"]) / "Microsoft.NET" / "Framework64" / "v4.0.30319" / "csc.exe"
    info = CACHE / "AssemblyInfo.cs"
    info.write_text(
        "using System.Reflection;\n"
        '[assembly: AssemblyTitle("DiscTuner")]\n[assembly: AssemblyProduct("DiscTuner")]\n'
        f'[assembly: AssemblyVersion("{version()}.0")]\n[assembly: AssemblyFileVersion("{version()}.0")]\n',
        encoding="utf-8")
    subprocess.run(
        [str(csc), "/nologo", "/target:winexe", "/optimize", f"/win32icon:{ROOT / 'disctuner' / 'web' / 'disctuner.ico'}",
         "/reference:System.Windows.Forms.dll", f"/out:{target}", str(PACKAGING / "Launcher.cs"), str(info)], check=True)


def find_iscc() -> Path:
    candidates = [Path(os.environ[name]) / sub / "Inno Setup 6" / "ISCC.exe" for name, sub in
                  (("ProgramFiles(x86)", ""), ("ProgramFiles", ""), ("LOCALAPPDATA", "Programs")) if name in os.environ]
    found = next((c for c in candidates if c.is_file()), None)
    if found is None:
        raise SystemExit("Inno Setup 6 is not installed: https://jrsoftware.org/isdl.php")
    return found


def build() -> None:
    fetch_runtime()
    shutil.rmtree(DIST, ignore_errors=True)
    app = DIST / "DiscTuner"
    skip = shutil.ignore_patterns("__pycache__", ".disc-probe")
    shutil.copytree(ROOT / "disctuner", app / "disctuner", ignore=skip)
    shutil.copytree(RUNTIME, app / "runtime", ignore=skip)
    for name in APP_FILES:
        shutil.copy2(ROOT / name, app / name)
    build_launcher(app / "DiscTuner.exe")

    portable = DIST / f"DiscTuner-{version()}-portable.zip"
    print(f"Packing {portable.name}")
    with zipfile.ZipFile(portable, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for path in sorted(app.rglob("*")):
            if path.is_file():
                z.write(path, path.relative_to(DIST))

    subprocess.run([str(find_iscc()), "/Q", f"/DAppVersion={version()}", f"/DSource={app}", f"/O{DIST}",
                    str(PACKAGING / "disctuner.iss")], check=True)
    made = [DIST / f"DiscTuner-{version()}-setup.exe", portable]
    sums = "".join(f"{sha256(path)}  {path.name}\n" for path in made)
    (DIST / "SHA256SUMS.txt").write_text(sums, encoding="utf-8", newline="\n")
    print(sums, end="")


def notes() -> str:
    text = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    return re.search(rf"^## {re.escape(version())}\n(.*?)(?=^## |\Z)", text, re.MULTILINE | re.DOTALL).group(1).strip()


if __name__ == "__main__":
    if sys.argv[1:] == ["runtime"]:
        fetch_runtime()
    elif sys.argv[1:] == ["notes"]:
        print(notes())
    elif not sys.argv[1:]:
        build()
    else:
        raise SystemExit(__doc__)
