"""Starts DiscTuner with the Python in runtime/, which does not look in this folder by itself."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from disctuner.__main__ import run  # noqa: E402

run()
