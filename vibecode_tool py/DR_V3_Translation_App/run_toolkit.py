from pathlib import Path
import os
import sys
import traceback

ROOT = Path(__file__).resolve().parent
SRC = ROOT / "src"
if SRC.exists():
    sys.path.insert(0, str(SRC))


def _show_startup_error(message: str) -> None:
    log_path = ROOT / "toolkit_launch_error.log"
    try:
        log_path.write_text(message, encoding="utf-8")
    except Exception:
        pass

    if os.name == "nt":
        try:
            import ctypes
            ctypes.windll.user32.MessageBoxW(
                None,
                f"DR JSON Toolkit cannot start.\n\n{message[:1800]}\n\nLog:\n{log_path}",
                "DR JSON Toolkit startup error",
                0x10,
            )
            return
        except Exception:
            pass

    print(message, file=sys.stderr)


try:
    from dr_v3_toolkit.gui import main
except Exception as exc:
    details = traceback.format_exc()
    if isinstance(exc, ModuleNotFoundError) and exc.name == "PyQt6":
        details = (
            "PyQt6 is not installed for this Python interpreter.\n\n"
            "From the toolkit folder, run:\n"
            "  py -m pip install -r requirements.txt\n\n"
            + details
        )
    _show_startup_error(details)
    raise


if __name__ == "__main__":
    try:
        main()
    except Exception:
        _show_startup_error(traceback.format_exc())
        raise
