"""Settings stored as an .ini file with [General], [Default] and [Custom] sections.

[Default] is regenerated from the detected monitors and is never read back;
[Custom] holds the user's own values and is used when use_default_settings is false.
"""
import configparser
from dataclasses import dataclass, field, fields, replace

from . import paths
from .rain import font_available

COLORS = ["green", "red", "blue", "white", "yellow", "cyan", "magenta"]
BOLD_MODES = ["off", "on", "all"]
LAYOUTS = ["per-monitor", "span"]
CHARACTER_SETS = ["latin", "matrix", "japanese", "korean", "mixed"]   # latin is drawn by cmatrix

FONT_SIZE_RANGE = (3, 48)
SPEED_RANGE = (1, 10)


@dataclass(frozen=True)
class Settings:
    monitors: str = "all"            # "all" or comma-separated xrandr names
    layout: str = "span"      # one rain per monitor, or one spanning them
    characters: str = "matrix"
    font: str = "Monospace"
    font_size: int = 6
    scale_font_per_monitor: bool = True
    color: str = "green"
    bold: str = "on"
    speed: int = 4                   # 1 slow .. 10 fast
    async_scroll: bool = False
    rainbow: bool = False
    classic_scroll: bool = False

    def monitor_names(self):
        if self.monitors.strip().lower() == "all":
            return None
        return [n.strip() for n in self.monitors.split(",") if n.strip()]

    def selected(self, monitors):
        """The detected monitors this configuration applies to."""
        names = self.monitor_names()
        if names is None:
            return list(monitors)
        chosen = [m for m in monitors if m.name in names]
        # A saved monitor that is unplugged must not leave the desktop empty.
        return chosen or list(monitors)


@dataclass
class Config:
    use_default_settings: bool = True
    start_at_login: bool = False
    custom: Settings = field(default_factory=Settings)


def default_settings(monitors):
    """Defaults for the detected monitors.

    One rain per monitor, with the font scaled to each monitor's pixel density,
    fits any arrangement (mixed densities, layouts that are not a rectangle),
    so the monitors change the resulting geometry and sizes, not these values.
    The characters are the film's glyphs, or cmatrix's Latin on a machine
    where their font is not installed.
    """
    return Settings() if font_available("matrix") else replace(Settings(), characters="latin")


def _clamp(value, low, high):
    return max(low, min(high, value))


def _read_settings(section, base):
    values = {}
    for f in fields(Settings):
        if f.name not in section:
            continue
        try:
            if isinstance(f.default, bool):
                values[f.name] = section.getboolean(f.name)
            elif isinstance(f.default, int):
                values[f.name] = section.getint(f.name)
            else:
                values[f.name] = section.get(f.name).strip()
        except ValueError:
            continue  # keep the base value for anything unparsable
    s = replace(base, **values)
    return replace(
        s,
        layout=s.layout if s.layout in LAYOUTS else base.layout,
        characters=s.characters if s.characters in CHARACTER_SETS else base.characters,
        color=s.color if s.color in COLORS else base.color,
        bold=s.bold if s.bold in BOLD_MODES else base.bold,
        font=s.font or base.font,
        monitors=s.monitors or "all",
        font_size=_clamp(s.font_size, *FONT_SIZE_RANGE),
        speed=_clamp(s.speed, *SPEED_RANGE),
    )


def _write_settings(section, settings):
    for f in fields(Settings):
        value = getattr(settings, f.name)
        section[f.name] = str(value).lower() if isinstance(value, bool) else str(value)


def load(monitors=()):
    defaults = default_settings(monitors)
    parser = configparser.ConfigParser()
    try:
        parser.read(paths.SETTINGS_FILE)
    except configparser.Error:
        parser = configparser.ConfigParser()
    cfg = Config(custom=defaults)
    if parser.has_section("General"):
        general = parser["General"]
        for key in ("use_default_settings", "start_at_login"):
            try:
                setattr(cfg, key, general.getboolean(key, fallback=getattr(cfg, key)))
            except ValueError:
                pass
    if parser.has_section("Custom"):
        cfg.custom = _read_settings(parser["Custom"], defaults)
    return cfg


def save(cfg, monitors=()):
    parser = configparser.ConfigParser()
    parser["General"] = {
        "use_default_settings": str(cfg.use_default_settings).lower(),
        "start_at_login": str(cfg.start_at_login).lower(),
    }
    parser["Default"] = {}
    _write_settings(parser["Default"], default_settings(monitors))
    if monitors:
        parser["Default"]["detected_monitors"] = ", ".join(
            f"{m.name} {m.geometry} {round(m.dpi)}dpi" for m in monitors)
    parser["Custom"] = {}
    _write_settings(parser["Custom"], cfg.custom)

    paths.CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    tmp = paths.SETTINGS_FILE.with_suffix(".ini.tmp")
    with open(tmp, "w") as fh:
        fh.write("# Active Matrix settings. [Default] is regenerated from the detected\n"
                 "# monitors on every save; edit [Custom] and set\n"
                 "# use_default_settings = false to use your own values.\n\n")
        parser.write(fh)
    tmp.replace(paths.SETTINGS_FILE)


def active_settings(cfg, monitors):
    return default_settings(monitors) if cfg.use_default_settings else cfg.custom
