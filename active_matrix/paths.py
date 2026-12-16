"""Every file the app reads or writes outside its own checkout."""
import os
from pathlib import Path

from . import SLUG

HOME = Path.home()
REPO_DIR = Path(__file__).resolve().parent.parent
LAUNCHER_SCRIPT = REPO_DIR / SLUG
ICON_SOURCE = REPO_DIR / "data" / f"{SLUG}.svg"


def _xdg(var, default):
    return Path(os.environ.get(var) or HOME / default)


CONFIG_DIR = _xdg("XDG_CONFIG_HOME", ".config") / SLUG
SETTINGS_FILE = CONFIG_DIR / "settings.ini"

DATA_DIR = _xdg("XDG_DATA_HOME", ".local/share") / SLUG
INSTALL_RECORD = DATA_DIR / "installed.json"
XWINWRAP_SRC = DATA_DIR / "xwinwrap-src"
XWINWRAP_LOCAL = DATA_DIR / "bin" / "xwinwrap"
MATRIX_FONT_DIR = _xdg("XDG_DATA_HOME", ".local/share") / "fonts" / SLUG

STATE_DIR = _xdg("XDG_STATE_HOME", ".local/state") / SLUG
LOG_FILE = STATE_DIR / "active-matrix.log"

BIN_LINK = HOME / ".local" / "bin" / SLUG
DESKTOP_FILE = _xdg("XDG_DATA_HOME", ".local/share") / "applications" / f"{SLUG}.desktop"
ICON_FILE = (_xdg("XDG_DATA_HOME", ".local/share") / "icons" / "hicolor" / "scalable"
             / "apps" / f"{SLUG}.svg")
AUTOSTART_FILE = _xdg("XDG_CONFIG_HOME", ".config") / "autostart" / f"{SLUG}.desktop"
