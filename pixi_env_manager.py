"""Entry point for the Pixi environment manager."""

from __future__ import annotations

import os
import sys
import traceback
from datetime import datetime
from pathlib import Path


def _crash_log_path() -> Path:
    appdata = os.environ.get("APPDATA")
    base = Path(appdata) / "PixiEnvManager" if appdata else Path.home() / ".pixi-env-manager"
    return base / "crash.log"


def _parse_option(argv: list[str], name: str, default: str) -> str:
    if name not in argv:
        return default
    index = argv.index(name)
    if index + 1 >= len(argv):
        return default
    return argv[index + 1]


def _usage() -> None:
    print("Pixi Environment Manager")
    print("")
    print("  start.bat                         Start desktop UI (ImGui by default, Tk fallback)")
    print("  start.bat --imgui                 Force the ImGui desktop UI")
    print("  start.bat --tk                    Force the Tkinter desktop UI")
    print("  start.bat --web                   Start the Web UI on 127.0.0.1:8010")
    print("  start.bat --web --host 0.0.0.0 --port 8010")
    print("  start.bat --web --set-password    Set the Web UI password")
    print("  start.bat --web --open            Open the browser after starting")
    print("")


def _extract_initial_path(argv: list[str]) -> Path | None:
    skip_next = False
    for item in argv:
        if skip_next:
            skip_next = False
            continue
        if item in ("--host", "--port"):
            skip_next = True
            continue
        if item.startswith("-"):
            continue
        return Path(item)
    return None


def _run_tk(initial_path: Path | None) -> None:
    from app.ui.main_window import main as run_tk_gui

    if initial_path is not None:
        sys.argv = [sys.argv[0], str(initial_path)]
    else:
        sys.argv = [sys.argv[0]]
    run_tk_gui()


def _run_desktop(argv: list[str]) -> None:
    force_tk = "--tk" in argv
    force_imgui = "--imgui" in argv
    initial_path = _extract_initial_path(argv)

    if force_tk:
        _run_tk(initial_path)
        return

    try:
        import imgui_bundle  # noqa: F401
        from app.imgui_ui.main_window import main as run_imgui_gui
    except ImportError:
        if force_imgui:
            raise
        _run_tk(initial_path)
        return

    run_imgui_gui(initial_path=initial_path)


def _run_web(argv: list[str]) -> int:
    port_text = _parse_option(argv, "--port", "8010")
    try:
        port = int(port_text)
    except ValueError:
        print("Invalid port: {}".format(port_text), file=sys.stderr)
        return 2
    if not 1 <= port <= 65535:
        print("Port must be between 1 and 65535.", file=sys.stderr)
        return 2
    host = _parse_option(argv, "--host", "127.0.0.1").strip() or "127.0.0.1"
    from app.web.server import run_server

    return run_server(
        host=host,
        port=port,
        open_browser="--open" in argv,
    )


def main() -> None:
    argv = sys.argv[1:]
    if "--help" in argv or "-h" in argv:
        _usage()
        return
    if "--set-password" in argv:
        from app.web.auth import set_password_interactive

        raise SystemExit(set_password_interactive())
    if "--web" in argv:
        raise SystemExit(_run_web(argv))

    _run_desktop(argv)


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception:
        details = traceback.format_exc()
        try:
            path = _crash_log_path()
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as handle:
                handle.write("\n===== {} =====\n".format(datetime.now().isoformat()))
                handle.write(details)
                handle.write("\n")
        except OSError:
            path = None
        try:
            import tkinter.messagebox

            message = "The program failed to start."
            if path:
                message += "\n\nError log:\n{}".format(path)
            message += "\n\n" + details[-1500:]
            tkinter.messagebox.showerror("Pixi Environment Manager", message)
        except Exception:
            pass
        raise
