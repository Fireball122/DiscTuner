"""Entry point: `python -m disctuner`."""

import ctypes
import traceback

from . import paths


def _tell(message: str) -> None:
    mb_iconerror = 0x10
    ctypes.windll.user32.MessageBoxW(None, message, "DiscTuner", mb_iconerror)


def _has_webview2() -> bool:
    """Windows 11 has WebView2; some Windows 10 PCs do not, and the window library then fails without a word."""
    import winreg

    client = r"Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
    for root, prefix in (
        (winreg.HKEY_LOCAL_MACHINE, "SOFTWARE\\WOW6432Node\\"), (winreg.HKEY_LOCAL_MACHINE, "SOFTWARE\\"),
        (winreg.HKEY_CURRENT_USER, "Software\\"),
    ):
        try:
            with winreg.OpenKey(root, prefix + client) as key:
                if winreg.QueryValueEx(key, "pv")[0] not in ("", "0.0.0.0"):
                    return True
        except OSError:
            continue
    return False


def run() -> None:
    if not _has_webview2():
        _tell("DiscTuner needs Microsoft's WebView2 Runtime, which this PC does not have.\n\n"
              "Get the free Evergreen installer from\nhttps://developer.microsoft.com/microsoft-edge/webview2\n"
              "and start DiscTuner again.")
        return
    try:
        from .window import main

        main()
    except Exception:
        # There is no console, so a crash would otherwise vanish.
        log = paths.data_dir() / "crash.log"
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text(traceback.format_exc(), encoding="utf-8")
        _tell(f"DiscTuner stopped unexpectedly.\nDetails: {log}")
        raise


if __name__ == "__main__":
    run()
