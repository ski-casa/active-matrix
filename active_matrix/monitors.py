"""Monitor detection through xrandr."""
import re
import subprocess
from dataclasses import dataclass

# e.g. " 0: +*DP-4 2560/344x1440/193+0+1440  DP-4"
_LINE = re.compile(
    r"^\s*\d+:\s+\+?(?P<primary>\*?)(?P<name>\S+)\s+"
    r"(?P<w>\d+)/(?P<wmm>\d+)x(?P<h>\d+)/(?P<hmm>\d+)\+(?P<x>-?\d+)\+(?P<y>-?\d+)"
)

# Pixel density the base font size is tuned for (a 27" 2560x1440 panel).
REFERENCE_DPI = 109.0


@dataclass(frozen=True)
class Monitor:
    name: str
    width: int
    height: int
    x: int
    y: int
    width_mm: int
    primary: bool

    @property
    def dpi(self):
        if self.width_mm <= 0:
            return REFERENCE_DPI
        return self.width / (self.width_mm / 25.4)

    @property
    def geometry(self):
        return f"{self.width}x{self.height}+{self.x}+{self.y}"

    def scaled_font_size(self, base_size):
        """Font size that makes glyphs the same physical size as on a reference panel."""
        return max(3, round(base_size * self.dpi / REFERENCE_DPI))


def parse_listmonitors(text):
    monitors = []
    for line in text.splitlines():
        m = _LINE.match(line)
        if m:
            monitors.append(Monitor(
                name=m["name"], width=int(m["w"]), height=int(m["h"]),
                x=int(m["x"]), y=int(m["y"]), width_mm=int(m["wmm"]),
                primary=bool(m["primary"]),
            ))
    return monitors


def detect():
    """Return the active monitors, or [] when xrandr is missing or has no display."""
    try:
        out = subprocess.run(["xrandr", "--listmonitors"], capture_output=True,
                             text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return []
    return parse_listmonitors(out.stdout) if out.returncode == 0 else []


def bounding_box(monitors):
    """(width, height, x, y) of the rectangle enclosing the given monitors."""
    x0 = min(m.x for m in monitors)
    y0 = min(m.y for m in monitors)
    x1 = max(m.x + m.width for m in monitors)
    y1 = max(m.y + m.height for m in monitors)
    return x1 - x0, y1 - y0, x0, y0
