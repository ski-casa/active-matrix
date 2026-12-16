"""Command line: no command opens the UI; the rest drive the engine directly."""
import argparse
import sys

from . import APP_NAME, config, engine, installer, monitors


def _start():
    mons = monitors.detect()
    cfg = config.load(mons)
    count = engine.start(config.active_settings(cfg, mons), mons)
    print(f"{APP_NAME} is on ({count} rain{'s' if count != 1 else ''}).")


def _stop():
    engine.stop()
    print(f"{APP_NAME} is off.")


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["_rain"]:  # internal: runs inside the xterm
        engine.rain(int(argv[1]), int(argv[2]), argv[4:])
    if argv[:1] == ["_draw"]:  # internal: the built-in rain for non-Latin characters
        from .rain import main as draw
        return draw(argv[1:])

    parser = argparse.ArgumentParser(
        prog="active-matrix", description=f"{APP_NAME}: Matrix rain as a live desktop background.")
    parser.add_argument("command", nargs="?", default="ui",
                        choices=["ui", "start", "stop", "toggle", "status", "install", "uninstall"],
                        help="default: ui")
    args = parser.parse_args(argv)

    if args.command == "ui":
        from .ui import run
        return run()
    try:
        if args.command == "start":
            _start()
        elif args.command == "stop":
            _stop()
        elif args.command == "toggle":
            _stop() if engine.is_running() else _start()
        elif args.command == "status":
            for name, ok in installer.status().items():
                print(f"{'ok     ' if ok else 'MISSING'}  {name}")
            for name, ok in installer.optional_status().items():
                print(f"{'ok     ' if ok else 'absent '}  {name}")
            print("running" if engine.is_running() else "stopped")
        elif args.command == "install":
            installer.install(print)
            print("Installed.")
        elif args.command == "uninstall":
            installer.uninstall(progress=print)
            print("Uninstalled. Settings were kept.")
    except (engine.EngineError, installer.InstallError) as err:
        print(f"active-matrix: {err}", file=sys.stderr)
        return 1
    return 0
