"""Installs and removes what Active Matrix needs: packages, xwinwrap, launcher."""
import io
import json
import os
import shutil
import subprocess
import urllib.request
import zipfile

from . import APP_NAME, SLUG, engine, paths, rain

XWINWRAP_REPO = "https://github.com/mmhobi7/xwinwrap.git"
MATRIX_FONT_URL = "https://dl.dafont.com/dl/?f=matrix_code_nfi"

# command -> package, per package manager
RUNTIME = {
    "apt-get": {"cmatrix": "cmatrix", "xterm": "xterm", "xrandr": "x11-xserver-utils"},
    "dnf": {"cmatrix": "cmatrix", "xterm": "xterm", "xrandr": "xrandr"},
    "pacman": {"cmatrix": "cmatrix", "xterm": "xterm", "xrandr": "xorg-xrandr"},
}
# only needed to build xwinwrap when it is not already on the system
BUILD = {
    "apt-get": ["git", "gcc", "make", "libx11-dev", "libxext-dev", "libxrender-dev"],
    "dnf": ["git", "gcc", "make", "libX11-devel", "libXext-devel", "libXrender-devel"],
    "pacman": ["git", "gcc", "make", "libx11", "libxext", "libxrender"],
}
INSTALL_CMD = {
    "apt-get": "apt-get update && apt-get install -y",
    "dnf": "dnf install -y",
    "pacman": "pacman -Sy --noconfirm --needed",
}
REMOVE_CMD = {"apt-get": "apt-get remove -y", "dnf": "dnf remove -y",
              "pacman": "pacman -R --noconfirm"}
QUERY_CMD = {"apt-get": ["dpkg", "-s"], "dnf": ["rpm", "-q"], "pacman": ["pacman", "-Qi"]}


class InstallError(Exception):
    pass


def _manager():
    return next((m for m in RUNTIME if shutil.which(m)), None)


def _run(cmd, **kwargs):
    return subprocess.run(cmd, capture_output=True, text=True, **kwargs)


def _package_installed(manager, package):
    return _run(QUERY_CMD[manager] + [package]).returncode == 0


def _launcher_ok():
    try:
        return f"Exec={paths.LAUNCHER_SCRIPT}" in paths.DESKTOP_FILE.read_text()
    except OSError:
        return False


def status():
    """Ordered {component: installed?} shown in the UI."""
    return {
        "cmatrix": bool(shutil.which("cmatrix")),
        "xterm": bool(shutil.which("xterm")),
        "xrandr": bool(shutil.which("xrandr")),
        "xwinwrap": bool(engine.xwinwrap_path()),
        "App launcher": _launcher_ok(),
    }


def optional_status():
    """Components that only some settings need; they do not count towards is_installed()."""
    return {"Matrix font (optional)": rain.font_available("matrix")}


def is_installed():
    return all(status().values())


def read_record():
    try:
        return json.loads(paths.INSTALL_RECORD.read_text())
    except (OSError, ValueError):
        return {}


def _write_record(record):
    paths.DATA_DIR.mkdir(parents=True, exist_ok=True)
    paths.INSTALL_RECORD.write_text(json.dumps(record, indent=2) + "\n")


def _privileged(shell_command):
    if not shutil.which("pkexec"):
        raise InstallError(f"pkexec is not available. Run as root:\n{shell_command}")
    result = _run(["pkexec", "sh", "-c", shell_command])
    if result.returncode in (126, 127):
        raise InstallError("Authorisation was cancelled.")
    if result.returncode != 0:
        raise InstallError((result.stderr or result.stdout).strip()[-800:])


# ---------------------------------------------------------------- install steps

def _update_repo(progress):
    """Fast-forward this checkout when it is a git clone that tracks a remote."""
    if not (paths.REPO_DIR / ".git").exists() or not shutil.which("git"):
        return
    git = ["git", "-C", str(paths.REPO_DIR)]
    if _run(git + ["rev-parse", "--abbrev-ref", "@{upstream}"]).returncode != 0:
        return
    progress("Updating Active Matrix…")
    _run(git + ["pull", "--ff-only"], timeout=120)  # offline or diverged: keep going


def _install_packages(progress, record):
    need_xwinwrap = not engine.xwinwrap_path()
    missing_cmds = [c for c in ("cmatrix", "xterm", "xrandr") if not shutil.which(c)]
    manager = _manager()
    if manager is None:
        if missing_cmds or need_xwinwrap:
            raise InstallError("No supported package manager (apt, dnf, pacman). "
                               "Install these yourself: "
                               + ", ".join(missing_cmds + ["xwinwrap"] * need_xwinwrap))
        return
    wanted = [RUNTIME[manager][c] for c in missing_cmds]
    if need_xwinwrap:
        wanted += BUILD[manager]
    packages = [p for p in wanted if not _package_installed(manager, p)]
    if not packages:
        return
    progress("Installing " + ", ".join(packages) + "…")
    _privileged(f"{INSTALL_CMD[manager]} {' '.join(packages)}")
    record["manager"] = manager
    record["packages"] = sorted(set(record.get("packages", [])) | set(packages))
    _write_record(record)


def _build_xwinwrap(progress, record):
    if engine.xwinwrap_path():
        return
    src = paths.XWINWRAP_SRC
    if (src / ".git").exists():
        progress("Updating the xwinwrap source…")
        result = _run(["git", "-C", str(src), "pull", "--ff-only"], timeout=300)
    else:
        progress("Downloading the xwinwrap source…")
        src.parent.mkdir(parents=True, exist_ok=True)
        result = _run(["git", "clone", "--depth", "1", XWINWRAP_REPO, str(src)], timeout=300)
    if result.returncode != 0:
        raise InstallError("Could not fetch xwinwrap:\n" + result.stderr.strip()[-800:])
    progress("Building xwinwrap…")
    result = _run(["make", "-C", str(src)], timeout=300)
    if result.returncode != 0:
        raise InstallError("Could not build xwinwrap:\n" + result.stderr.strip()[-800:])
    paths.XWINWRAP_LOCAL.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src / "xwinwrap", paths.XWINWRAP_LOCAL)
    record["built_xwinwrap"] = True
    _write_record(record)


def _desktop_entry(exec_line, comment):
    return ("[Desktop Entry]\n"
            "Type=Application\n"
            f"Name={APP_NAME}\n"
            f"Comment={comment}\n"
            f"Exec={exec_line}\n"
            f"Icon={SLUG}\n"
            "Terminal=false\n"
            "Categories=Utility;\n"
            f"StartupWMClass={SLUG}\n")


def _install_launcher(progress, record):
    progress("Adding the app launcher…")
    paths.ICON_FILE.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(paths.ICON_SOURCE, paths.ICON_FILE)
    paths.DESKTOP_FILE.parent.mkdir(parents=True, exist_ok=True)
    paths.DESKTOP_FILE.write_text(
        _desktop_entry(paths.LAUNCHER_SCRIPT, "Matrix rain as a live desktop background"))
    # Leave alone anything else that already owns the name in ~/.local/bin.
    link = paths.BIN_LINK
    if not os.path.lexists(link):
        link.parent.mkdir(parents=True, exist_ok=True)
        link.symlink_to(paths.LAUNCHER_SCRIPT)
        record["bin_link"] = True
    _write_record(record)
    if shutil.which("update-desktop-database"):
        _run(["update-desktop-database", str(paths.DESKTOP_FILE.parent)])


def install_matrix_font(progress=lambda message: None):
    """Download the film-style font into the user's font folder.

    Its licence allows using it but not passing it on, so it is fetched from
    its distributor here instead of shipping with this app.
    """
    if rain.font_available("matrix"):
        return
    progress("Downloading the Matrix font…")
    try:
        request = urllib.request.Request(MATRIX_FONT_URL, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(request, timeout=60) as response:
            archive = zipfile.ZipFile(io.BytesIO(response.read(5_000_000)))
        members = {os.path.splitext(name)[1].lower(): name for name in archive.namelist()}
        font, licence = archive.read(members[".ttf"]), archive.read(members[".txt"])
    except (OSError, zipfile.BadZipFile, KeyError) as err:
        raise InstallError(f"Could not download the Matrix font: {err}") from err
    paths.MATRIX_FONT_DIR.mkdir(parents=True, exist_ok=True)
    (paths.MATRIX_FONT_DIR / "matrix-code-nfi.ttf").write_bytes(font)
    (paths.MATRIX_FONT_DIR / "LICENSE.txt").write_bytes(licence)
    _run(["fc-cache", "-f", str(paths.MATRIX_FONT_DIR)])
    if not rain.font_available("matrix"):
        raise InstallError(f"The download did not contain the {rain.MATRIX_FONT} font.")


def install(progress=lambda message: None):
    record = read_record()
    _update_repo(progress)
    _install_packages(progress, record)
    _build_xwinwrap(progress, record)
    _install_launcher(progress, record)
    try:
        install_matrix_font(progress)
    except InstallError:
        pass   # optional, e.g. offline: the Characters setting offers it again
    if not is_installed():
        missing = [name for name, ok in status().items() if not ok]
        raise InstallError("Still missing after install: " + ", ".join(missing))


# ---------------------------------------------------------------- uninstall

def uninstall(remove_packages=False, progress=lambda message: None):
    """Remove what install() added. Settings are kept."""
    record = read_record()
    progress("Stopping the rain…")
    engine.stop()
    if remove_packages and record.get("packages") and record.get("manager") in REMOVE_CMD:
        progress("Removing " + ", ".join(record["packages"]) + "…")
        _privileged(f"{REMOVE_CMD[record['manager']]} {' '.join(record['packages'])}")
    progress("Removing the app launcher…")
    set_autostart(False)
    for path in (paths.DESKTOP_FILE, paths.ICON_FILE):
        path.unlink(missing_ok=True)
    link = paths.BIN_LINK
    if link.is_symlink() and os.path.realpath(link) == str(paths.LAUNCHER_SCRIPT):
        link.unlink()
    shutil.rmtree(paths.DATA_DIR, ignore_errors=True)  # built xwinwrap, source, record
    if paths.MATRIX_FONT_DIR.exists():
        shutil.rmtree(paths.MATRIX_FONT_DIR, ignore_errors=True)
        _run(["fc-cache", "-f", str(paths.MATRIX_FONT_DIR.parent)])
    if shutil.which("update-desktop-database"):
        _run(["update-desktop-database", str(paths.DESKTOP_FILE.parent)])


# ---------------------------------------------------------------- start at login

def set_autostart(enabled):
    if not enabled:
        paths.AUTOSTART_FILE.unlink(missing_ok=True)
        return
    paths.AUTOSTART_FILE.parent.mkdir(parents=True, exist_ok=True)
    paths.AUTOSTART_FILE.write_text(
        _desktop_entry(f"{paths.LAUNCHER_SCRIPT} start", "Start the Matrix rain at login")
        + "X-GNOME-Autostart-enabled=true\nX-GNOME-Autostart-Delay=3\nNoDisplay=true\n")
