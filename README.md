# Active Matrix

Matrix rain as a live desktop background on X11, with a settings window.
It pins an `xterm` running `cmatrix` behind your desktop with `xwinwrap`.

## Run

```sh
git clone https://github.com/ski-casa/active-matrix
cd active-matrix
./active-matrix            # open the window
```

The window installs what is missing (cmatrix, xterm, xrandr, xwinwrap, an
app-menu launcher, and the optional Matrix font), turns the rain on and off,
and edits the settings. Once installed, the button becomes
**Uninstall Active Matrix**.

Command line, for shortcuts and scripts:

```sh
active-matrix start | stop | toggle | status | install | uninstall
```

## Settings

The window saves every change as you make it and, if the rain is on, restarts
it with the new settings. Saved to `~/.config/active-matrix/settings.ini`:

- `[General]`: `use_default_settings`, `start_at_login`
- `[Default]`: the defaults for the detected monitors, rewritten on every save
- `[Custom]`: your values, used when `use_default_settings = false`

`characters` can be `latin` (drawn by cmatrix), `matrix` (the film's glyphs),
`japanese` (kana), `korean` (hangul) or `mixed` (each character from a random
one of Latin, Japanese and Korean). All but `latin` use a built-in renderer,
because cmatrix cannot draw wide characters. Japanese and Korean need a CJK
font such as Noto Sans CJK (`fonts-noto-cjk`).

### Matrix official

The film's code was hand-drawn (mirrored katakana, digits, a few letters and
symbols) and was never released as a font. `matrix` uses *Matrix Code NFI*, a
fan-made recreation by Norfok Incredible Font Design, and ignores the `font`
setting. The font is free for personal use, but its licence does not allow
passing it on, so it is not in this repository: install, or the
**Download font** button beside the Characters setting, fetches it from
dafont.com into `~/.local/share/fonts/active-matrix/` with its licence.

The default characters are Matrix official (Latin if the Matrix font is not
installed), and the font is scaled to each monitor's pixel density so
characters look the same size on every screen.

`layout = span` is one rain across all the monitors: it starts at the top and
falls from the upper monitors into the lower ones. When the monitors need
different font sizes it is drawn as one window per monitor, each showing its
part of the same tall rain, because a single terminal has a single font size.
Turn `scale_font_per_monitor` off for one literal window with one font size.
In the per-monitor form Latin is drawn by the built-in renderer instead of
cmatrix, so `classic_scroll` does not apply.

## What install touches

- System packages through `pkexec` (apt, dnf or pacman), only the missing ones.
- xwinwrap: used from `PATH` if present, otherwise built from
  <https://github.com/mmhobi7/xwinwrap> into `~/.local/share/active-matrix/`.
- `~/.local/share/applications/active-matrix.desktop`, an icon, and a
  `~/.local/bin/active-matrix` link.
- `~/.local/share/fonts/active-matrix/`: the Matrix font, if the download works.
- If this folder is a git clone that tracks a remote, it is fast-forwarded first.

Uninstall removes those again (packages only if you tick the box) and keeps your settings.

## Requirements

Python 3 with GTK 4 and libadwaita (`python3-gi`, `gir1.2-adw-1`), an X11 session.

## License

MIT, see [LICENSE](LICENSE). The Matrix Code NFI font is not part of this
repository and has its own licence.
