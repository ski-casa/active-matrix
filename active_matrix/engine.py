"""Starts and stops the rain: xwinwrap pins an xterm running cmatrix to the desktop."""
import fcntl
import math
import os
import re
import select
import shutil
import signal
import struct
import subprocess
import sys
import termios
import time
import tty
from typing import NamedTuple

from . import paths
from .monitors import bounding_box
from .rain import MATRIX_FONT, font_available


class EngineError(Exception):
    pass


def xwinwrap_path():
    found = shutil.which("xwinwrap")
    if found:
        return found
    if os.access(paths.XWINWRAP_LOCAL, os.X_OK):
        return str(paths.XWINWRAP_LOCAL)
    return None


# ---------------------------------------------------------------- planning

class Rain(NamedTuple):
    """One terminal window to start."""
    geometry: str
    width: int
    height: int
    font_size: int
    # Set when the window is one part of a rain that spans several monitors:
    # how much of that rain falls above and below it, in window heights.
    linked: bool = False
    above: float = 0.0
    below: float = 0.0


def _linked(chosen, size):
    """A spanning rain as one window per monitor, each with its own font size.

    A single terminal has a single font size, which looks smaller on denser
    monitors. Instead every window draws its part of one tall rain: heights are
    counted in character rows (pixels / font size), so a drop takes as long to
    cross a monitor as it would at that monitor's own character size.
    """
    def rows(m):
        return m.height / size(m)

    def stacked(m, others):
        return [o for o in others if o.x < m.x + m.width and m.x < o.x + o.width]

    def above(m):
        return max((above(o) + rows(o) for o in stacked(m, chosen) if o.y + o.height <= m.y),
                   default=0.0)

    def below(m):
        return max((below(o) + rows(o) for o in stacked(m, chosen) if o.y >= m.y + m.height),
                   default=0.0)

    return [Rain(m.geometry, m.width, m.height, size(m), True,
                 above(m) / rows(m), below(m) / rows(m)) for m in chosen]


def plan(settings, monitors):
    """The windows to start: one Rain per window."""
    chosen = settings.selected(monitors)
    if not chosen:
        return []

    def size(m):
        return (m.scaled_font_size(settings.font_size) if settings.scale_font_per_monitor
                else settings.font_size)

    if settings.layout != "span":
        return [Rain(m.geometry, m.width, m.height, size(m)) for m in chosen]
    if len({size(m) for m in chosen}) > 1:
        return _linked(chosen, size)
    w, h, x, y = bounding_box(chosen)
    return [Rain(f"{w}x{h}+{x}+{y}", w, h, size(chosen[0]))]


def cmatrix_args(settings):
    args = ["cmatrix", "-u", str(10 - settings.speed), "-C", settings.color]
    if settings.bold == "on":
        args.append("-b")
    elif settings.bold == "all":
        args.append("-B")
    if settings.async_scroll:
        args.append("-a")
    if settings.rainbow:
        args.append("-r")
    if settings.classic_scroll:
        args.append("-o")
    return args


def rain_args(settings, rain):
    """The program that draws the rain inside the terminal."""
    if settings.characters == "latin" and not rain.linked:
        return cmatrix_args(settings)
    # cmatrix cannot draw wide characters or one part of a larger rain, so
    # these use the built-in rain.
    args = [str(paths.LAUNCHER_SCRIPT), "_draw", "--chars", settings.characters,
            "--speed", str(settings.speed), "--color", settings.color, "--bold", settings.bold]
    if settings.async_scroll:
        args.append("--async")
    if settings.rainbow:
        args.append("--rainbow")
    if rain.linked:
        args += ["--above", f"{rain.above:.3f}", "--below", f"{rain.below:.3f}"]
    return args


def font_pattern(settings, font_size):
    """The font xterm is asked for."""
    if settings.characters != "matrix":
        return settings.font
    # The film font is proportional and its glyphs touch the edges of their own
    # width, so give every glyph one fixed cell a little wider than the widest
    # (0.58 of the pixel size) to keep the columns apart. The pixel size is
    # pinned so the cell and the glyphs agree whatever the display's DPI.
    pixel_size = round(font_size * 96 / 72)
    return (f"{MATRIX_FONT}:pixelsize={pixel_size}"
            f":charwidth={max(3, round(pixel_size * 0.72))}")


def command(settings, rain):
    geometry, width, height, font_size = rain[:4]
    # xterm takes its size in character cells and does not follow the window it
    # is embedded in, so start it larger than the monitor (a cell is never
    # smaller than this) and let the _rain helper trim the terminal to fit.
    pixel_size = font_size * 96 / 72
    cols = math.ceil(width / max(2, math.floor(pixel_size * 0.45)))
    rows = math.ceil(height / max(3, math.floor(pixel_size * 0.9)))
    return [
        xwinwrap_path() or "xwinwrap", "-g", geometry, "-fdt", "-ni", "-b", "-nf", "-un", "--",
        "xterm", "-into", "WID", "-fa", font_pattern(settings, font_size), "-fs", str(font_size),
        "-geometry", f"{cols}x{rows}", "-bg", "black", "-fg", settings.color,
        "-b", "0", "+sb", "-xrm", "XTerm*allowWindowOps: true",
        "-e", str(paths.LAUNCHER_SCRIPT), "_rain", str(width), str(height), "--",
        *rain_args(settings, rain),
    ]


# ---------------------------------------------------------------- processes

def _cmdline(pid):
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as fh:
            return [a.decode(errors="replace") for a in fh.read().split(b"\0") if a]
    except OSError:
        return []


def running_pids():
    """PIDs of this user's xwinwrap processes that host a rain.

    Matching on the command line rather than a pid file also finds rain started
    by an earlier launcher, so the toggle always reflects what is on screen.
    """
    uid = os.getuid()
    pids = []
    for entry in os.listdir("/proc"):
        if not entry.isdigit():
            continue
        try:
            if os.stat(f"/proc/{entry}").st_uid != uid:
                continue
        except OSError:
            continue
        argv = _cmdline(entry)
        if (argv and os.path.basename(argv[0]) == "xwinwrap"
                and ("cmatrix" in argv or "_rain" in argv)):
            pids.append(int(entry))
    return pids


def is_running():
    return bool(running_pids())


def _signal(pid, sig):
    try:
        if os.getpgid(pid) == pid:
            os.killpg(pid, sig)   # takes the xterm and cmatrix with it
        else:
            os.kill(pid, sig)
    except ProcessLookupError:
        pass


def stop(timeout=3.0):
    pids = running_pids()
    for pid in pids:
        _signal(pid, signal.SIGTERM)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline and running_pids():
        time.sleep(0.05)
    for pid in running_pids():
        _signal(pid, signal.SIGKILL)
    return bool(pids)


def start(settings, monitors):
    """(Re)start the rain with the given settings. Returns the number of rains."""
    if os.environ.get("XDG_SESSION_TYPE") == "wayland":
        raise EngineError("Active Matrix needs an X11 session; this is a Wayland session.")
    missing = [tool for tool in ("xterm", "cmatrix") if not shutil.which(tool)]
    if not xwinwrap_path():
        missing.append("xwinwrap")
    if missing:
        raise EngineError("Missing: " + ", ".join(missing) + ". Install Active Matrix first.")
    if settings.characters == "matrix" and not font_available("matrix"):
        raise EngineError(f"The Matrix official characters need the {MATRIX_FONT} font. "
                          "Download it from the Characters setting.")
    instances = plan(settings, monitors)
    if not instances:
        raise EngineError("No monitors detected.")

    stop()
    paths.STATE_DIR.mkdir(parents=True, exist_ok=True)
    procs = []
    with open(paths.LOG_FILE, "w") as log:
        for instance in instances:
            procs.append(subprocess.Popen(
                command(settings, instance), stdin=subprocess.DEVNULL,
                stdout=log, stderr=subprocess.STDOUT, start_new_session=True))
    time.sleep(0.6)
    alive = [p for p in procs if p.poll() is None]
    if not alive:
        raise EngineError(f"The rain exited straight away. See {paths.LOG_FILE}")
    return len(alive)


# ---------------------------------------------------------------- inside xterm

def _query(fd, request, pattern, timeout=1.0):
    os.write(fd, request)
    buf = b""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if select.select([fd], [], [], 0.05)[0]:
            buf += os.read(fd, 64)
            m = re.search(pattern, buf)
            if m:
                return int(m[1]), int(m[2])
    return None


def fit_terminal(width, height):
    """Shrink the terminal size cmatrix sees to the visible width x height pixels."""
    fd = sys.stdin.fileno()
    saved = termios.tcgetattr(fd)
    try:
        tty.setcbreak(fd)
        pixels = _query(fd, b"\x1b[14t", rb"\x1b\[4;(\d+);(\d+)t")   # height, width
        chars = _query(fd, b"\x1b[18t", rb"\x1b\[8;(\d+);(\d+)t")    # rows, cols
    finally:
        termios.tcsetattr(fd, termios.TCSANOW, saved)
    if not pixels or not chars or not all(pixels) or not all(chars):
        return
    cell_h, cell_w = pixels[0] / chars[0], pixels[1] / chars[1]
    rows = min(chars[0], math.ceil(height / cell_h))
    cols = min(chars[1], math.ceil(width / cell_w))
    fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))


def rain(width, height, argv):
    """Entry point of the hidden `_rain` command that xterm runs."""
    try:
        fit_terminal(width, height)
    except (OSError, termios.error, ValueError):
        pass  # an oversized terminal still rains, it just draws off-screen too
    os.execvp(argv[0], argv)
