"""The Active Matrix window (GTK 4 + libadwaita)."""
import os
import sys
import threading
from dataclasses import replace

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, GLib, Gtk, Pango  # noqa: E402

from . import APP_ID, APP_NAME, SLUG, config, engine, installer, monitors, rain  # noqa: E402

LAYOUT_LABELS = ["One rain per monitor", "One rain spanning the monitors"]
BOLD_LABELS = ["Off", "Bold", "All bold"]
CHARACTER_LABELS = ["Latin", "Matrix official", "Japanese (kana)", "Korean (hangul)",
                    "Mixed (Latin, Japanese, Korean)"]


def _in_thread(work, done):
    """Run work() off the UI thread, then done(result, error) back on it."""
    def runner():
        try:
            result, error = work(), None
        except Exception as err:  # reported to the user by done()
            result, error = None, err
        GLib.idle_add(lambda: done(result, error) and False)
    # Not a daemon: closing the window must not cut a rain restart or an install short.
    threading.Thread(target=runner).start()


class Window(Adw.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title=APP_NAME, default_width=560, default_height=780)
        self.set_icon_name(SLUG)
        self.monitors = monitors.detect()
        self.cfg = config.load(self.monitors)
        self._syncing = False   # True while code, not the user, changes widgets
        self._busy = False
        self._save_timer = 0        # pending save of the form, see _on_form_changed
        self._applying = False      # a rain restart is under way
        self._apply_again = False   # ... and the settings changed again meanwhile
        self.connect("close-request", self._flush)

        self.toasts = Adw.ToastOverlay()
        page = Adw.PreferencesPage()
        self.toasts.set_child(page)
        view = Adw.ToolbarView()
        view.add_top_bar(Adw.HeaderBar())
        if os.environ.get("XDG_SESSION_TYPE") == "wayland":
            view.add_top_bar(Adw.Banner(
                title="This is a Wayland session. Active Matrix needs X11 (Xorg).", revealed=True))
        view.set_content(self.toasts)
        self.set_content(view)

        # Before installation only the last group is visible, so it leads the window.
        page.add(self._build_power_group())
        page.add(self._build_settings_group())
        page.add(self._build_monitor_group())
        page.add(self._build_install_group())

        self._load_form()
        self._refresh_installed()
        self._refresh_running()
        GLib.timeout_add_seconds(2, self._poll)

    # ------------------------------------------------------------ building

    def _build_power_group(self):
        self.power_group = Adw.PreferencesGroup()
        self.power_row = Adw.SwitchRow(title="Matrix desktop")
        self.power_row.connect("notify::active", self._on_power)
        self.power_group.add(self.power_row)
        self.login_row = Adw.SwitchRow(title="Start at login", active=self.cfg.start_at_login)
        self.login_row.connect("notify::active", self._on_login)
        self.power_group.add(self.login_row)
        return self.power_group

    def _build_install_group(self):
        group = Adw.PreferencesGroup(title="Installation")
        self.components_row = Adw.ExpanderRow(title="Components")
        group.add(self.components_row)
        self.component_icons = {}
        for name in [*installer.status(), *installer.optional_status()]:
            row = Adw.ActionRow(title=name)
            icon = Gtk.Image()
            row.add_suffix(icon)
            self.component_icons[name] = icon
            self.components_row.add_row(row)

        self.install_button = Gtk.Button(halign=Gtk.Align.CENTER)
        self.install_button.add_css_class("pill")
        self.install_button.connect("clicked", self._on_install_clicked)
        self.install_spinner = Gtk.Spinner()
        self.install_label = Gtk.Label(wrap=True, justify=Gtk.Justification.CENTER)
        self.install_label.add_css_class("dim-label")
        progress = Gtk.Box(spacing=8, halign=Gtk.Align.CENTER)
        progress.append(self.install_spinner)
        progress.append(self.install_label)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10, margin_top=14)
        box.append(self.install_button)
        box.append(progress)
        group.add(box)
        return group

    def _build_monitor_group(self):
        self.monitor_group = Adw.PreferencesGroup(title="Monitors")
        refresh = Gtk.Button(icon_name="view-refresh-symbolic", valign=Gtk.Align.CENTER,
                             tooltip_text="Detect monitors again")
        refresh.add_css_class("flat")
        refresh.connect("clicked", self._on_redetect)
        self.monitor_group.set_header_suffix(refresh)
        self.monitor_rows = []
        return self.monitor_group

    def _build_settings_group(self):
        self.settings_group = Adw.PreferencesGroup(
            title="Settings", description="Changes are saved and applied as you make them")
        g = self.settings_group

        self.default_row = Adw.SwitchRow(
            title="Use default settings",
            subtitle="Chosen automatically for the detected monitors")
        self.default_row.connect("notify::active", self._on_form_changed)
        g.add(self.default_row)

        self.custom_rows = []

        def add(row, signal="notify::active"):
            row.connect(signal, self._on_form_changed)
            self.custom_rows.append(row)
            g.add(row)
            return row

        self.monitors_row = Adw.ExpanderRow(title="Show on")
        self.custom_rows.append(self.monitors_row)
        g.add(self.monitors_row)
        self.monitor_switches = {}

        self.layout_row = add(Adw.ComboRow(
            title="Layout", model=Gtk.StringList.new(LAYOUT_LABELS)), "notify::selected")

        self.chars_row = add(Adw.ComboRow(
            title="Characters", model=Gtk.StringList.new(CHARACTER_LABELS)), "notify::selected")
        self._fonts_ok = {}   # character set -> an installed font can draw it
        self.font_download = Gtk.Button(label="Download font", valign=Gtk.Align.CENTER)
        self.font_download.connect("clicked", self._on_download_font)
        self.chars_row.add_suffix(self.font_download)

        self.font_button = Gtk.FontDialogButton(
            dialog=Gtk.FontDialog(title="Rain font", filter=Gtk.CustomFilter.new(
                lambda item, *_: isinstance(item, Pango.FontFamily) and item.is_monospace()
                or isinstance(item, Pango.FontFace) and item.get_family().is_monospace())),
            level=Gtk.FontLevel.FAMILY, valign=Gtk.Align.CENTER)
        self.font_button.connect("notify::font-desc", self._on_form_changed)
        self.font_row = Adw.ActionRow(title="Font", activatable_widget=self.font_button)
        self.font_row.add_suffix(self.font_button)
        self.custom_rows.append(self.font_row)
        g.add(self.font_row)

        self.size_row = add(Adw.SpinRow.new_with_range(*config.FONT_SIZE_RANGE, 1), "notify::value")
        self.size_row.set_title("Font size")
        self.scale_row = add(Adw.SwitchRow(
            title="Scale font to each monitor",
            subtitle="Keeps the characters the same physical size on high-density screens"))
        self.color_row = add(Adw.ComboRow(
            title="Color", model=Gtk.StringList.new([c.capitalize() for c in config.COLORS])),
            "notify::selected")
        self.bold_row = add(Adw.ComboRow(
            title="Bold", model=Gtk.StringList.new(BOLD_LABELS)), "notify::selected")
        self.speed_row = add(Adw.SpinRow.new_with_range(*config.SPEED_RANGE, 1), "notify::value")
        self.speed_row.set_title("Speed")
        self.speed_row.set_subtitle("1 is slowest, 10 is fastest")
        self.async_row = add(Adw.SwitchRow(
            title="Asynchronous scroll", subtitle="Columns fall at different speeds"))
        self.rainbow_row = add(Adw.SwitchRow(
            title="Rainbow", subtitle="Every color at once; overrides Color"))
        self.classic_row = add(Adw.SwitchRow(title="Classic scrolling"))

        return g

    # ------------------------------------------------------------ state -> widgets

    def _rebuild_monitor_widgets(self, settings):
        for row in self.monitor_rows:
            self.monitor_group.remove(row)
        self.monitor_rows = []
        for switch in self.monitor_switches.values():
            self.monitors_row.remove(switch)
        self.monitor_switches = {}

        if not self.monitors:
            row = Adw.ActionRow(title="No monitors detected",
                                subtitle="xrandr is missing or there is no X display")
            self.monitor_group.add(row)
            self.monitor_rows.append(row)
        chosen = {m.name for m in settings.selected(self.monitors)}
        for m in self.monitors:
            row = Adw.ActionRow(title=m.name + (" (primary)" if m.primary else ""))
            self.monitor_group.add(row)
            self.monitor_rows.append(row)
            switch = Adw.SwitchRow(title=m.name, active=m.name in chosen)
            switch.connect("notify::active", self._on_form_changed)
            self.monitors_row.add_row(switch)
            self.monitor_switches[m.name] = switch

    def _load_form(self):
        """Fill every settings widget from self.cfg."""
        s = self.cfg.custom
        self._syncing = True
        self._rebuild_monitor_widgets(s)
        self.default_row.set_active(self.cfg.use_default_settings)
        self.layout_row.set_selected(config.LAYOUTS.index(s.layout))
        self.chars_row.set_selected(config.CHARACTER_SETS.index(s.characters))
        self.font_button.set_font_desc(Pango.FontDescription.from_string(s.font))
        self.size_row.set_value(s.font_size)
        self.scale_row.set_active(s.scale_font_per_monitor)
        self.color_row.set_selected(config.COLORS.index(s.color))
        self.bold_row.set_selected(config.BOLD_MODES.index(s.bold))
        self.speed_row.set_value(s.speed)
        self.async_row.set_active(s.async_scroll)
        self.rainbow_row.set_active(s.rainbow)
        self.classic_row.set_active(s.classic_scroll)
        self._syncing = False
        self._refresh_form()

    def _form_config(self):
        """The configuration as currently shown in the window."""
        on = [name for name, sw in self.monitor_switches.items() if sw.get_active()]
        all_on = len(on) == len(self.monitor_switches)
        desc = self.font_button.get_font_desc()
        custom = config.Settings(
            # No switch on means nothing to show, so it falls back to every monitor.
            monitors="all" if all_on or not on else ",".join(on),
            layout=config.LAYOUTS[self.layout_row.get_selected()],
            characters=config.CHARACTER_SETS[self.chars_row.get_selected()],
            font=(desc.get_family() if desc else None) or self.cfg.custom.font,
            font_size=int(self.size_row.get_value()),
            scale_font_per_monitor=self.scale_row.get_active(),
            color=config.COLORS[self.color_row.get_selected()],
            bold=config.BOLD_MODES[self.bold_row.get_selected()],
            speed=int(self.speed_row.get_value()),
            async_scroll=self.async_row.get_active(),
            rainbow=self.rainbow_row.get_active(),
            classic_scroll=self.classic_row.get_active(),
        )
        return replace(self.cfg, use_default_settings=self.default_row.get_active(),
                       custom=custom)

    def _on_form_changed(self, *_):
        """The user changed a setting: save it and update the rain."""
        if self._syncing:
            return
        self._refresh_form()
        # Spin rows change in bursts, and every save restarts the rain, so wait
        # for a short pause instead of restarting on each step.
        if self._save_timer:
            GLib.source_remove(self._save_timer)
        self._save_timer = GLib.timeout_add(400, self._autosave)

    def _autosave(self):
        self._save_timer = 0
        shown = self._form_config()
        if shown == self.cfg:
            return False
        self.cfg = shown
        chars = config.active_settings(shown, self.monitors).characters
        # Without its font the Matrix set cannot start; the Characters row already says so.
        drawable = chars != "matrix" or self._fonts_ok.get("matrix", True)
        if self._persist() and drawable and engine.is_running():
            self._apply()
        return False

    def _flush(self, *_):
        """Save a change that is still waiting for its pause."""
        if self._save_timer:
            GLib.source_remove(self._save_timer)
            self._autosave()
        return False

    def _refresh_form(self):
        """Show, hide and annotate the settings widgets to match what they hold."""
        shown = self._form_config()
        use_default = shown.use_default_settings
        for row in self.custom_rows:
            row.set_visible(not use_default)
        self.color_row.set_sensitive(not shown.custom.rainbow)
        chars = shown.custom.characters
        # Classic scrolling is a cmatrix option; cmatrix draws Latin unless the
        # rain is split into linked windows.
        linked = any(r.linked for r in engine.plan(shown.custom, self.monitors))
        self.classic_row.set_sensitive(chars == "latin" and not linked)
        if chars != "latin" and chars not in self._fonts_ok:
            self._fonts_ok[chars] = rain.font_available(chars)
        font_ok = self._fonts_ok.get(chars, True)
        self.chars_row.set_subtitle(
            "" if font_ok
            else f"Needs the {rain.MATRIX_FONT} font, a recreation of the film's glyphs."
            if chars == "matrix"
            else "No installed font has these characters. Install a CJK font such as Noto Sans CJK.")
        self.font_download.set_visible(chars == "matrix" and not font_ok)
        self.font_row.set_sensitive(chars != "matrix")   # that set is its own font
        self.font_row.set_subtitle(f"Always {rain.MATRIX_FONT}" if chars == "matrix" else "")
        self.monitors_row.set_subtitle(
            "All monitors" if shown.custom.monitor_names() is None else shown.custom.monitors)

        # Monitor list: what the shown settings would do on each monitor.
        active = config.active_settings(shown, self.monitors)
        sizes = {r.geometry: r.font_size for r in engine.plan(active, self.monitors)}
        spanning = next(iter(sizes.values()), active.font_size)   # one window for them all
        chosen = {m.name for m in active.selected(self.monitors)}
        for row, m in zip(self.monitor_rows, self.monitors):
            detail = f"{m.width}×{m.height} at {m.x},{m.y} · {round(m.dpi)} dpi"
            if m.name not in chosen:
                detail += " · no rain"
            else:
                detail += f" · font size {sizes.get(m.geometry, spanning)}"
            row.set_subtitle(detail)

    def _refresh_installed(self):
        state = installer.status()
        installed = all(state.values())
        optional = installer.optional_status()
        for name, ok in {**state, **optional}.items():
            icon = self.component_icons[name]
            required = name in state
            icon.set_from_icon_name("emblem-ok-symbolic" if ok else "dialog-warning-symbolic"
                                    if required else "list-remove-symbolic")
            icon.set_tooltip_text("Installed" if ok else "Missing" if required else "Not installed")
            (icon.add_css_class if ok else icon.remove_css_class)("success")
            (icon.add_css_class if required and not ok else icon.remove_css_class)("warning")
        self.install_button.set_label(f"{'Uninstall' if installed else 'Install'} {APP_NAME}")
        self.install_button.remove_css_class("suggested-action")
        self.install_button.remove_css_class("destructive-action")
        self.install_button.add_css_class(
            "destructive-action" if installed else "suggested-action")
        missing = [name for name, ok in state.items() if not ok]
        self.components_row.set_subtitle(
            "Missing: " + ", ".join(missing) if missing else "Everything is installed")
        self.components_row.set_expanded(bool(missing))
        self.installed = installed
        for group in (self.power_group, self.monitor_group, self.settings_group):
            group.set_visible(installed)

    def _refresh_running(self):
        running = engine.is_running()
        self._syncing = True
        self.power_row.set_active(running)
        self._syncing = False
        self.power_row.set_subtitle("On" if running else "Off")
        return running

    def _poll(self):
        if not self._busy:
            self._refresh_running()   # follows changes made from the command line
        return True

    def _set_busy(self, busy, message=""):
        self._busy = busy
        self.install_button.set_sensitive(not busy)
        self.power_row.set_sensitive(not busy)
        self.install_label.set_text(message)
        self.install_spinner.set_spinning(busy and bool(message))

    def _toast(self, text):
        self.toasts.add_toast(Adw.Toast(title=text, timeout=3))

    def _error(self, heading, err):
        dialog = Adw.AlertDialog(heading=heading, body=str(err))
        dialog.add_response("close", "Close")
        dialog.present(self)

    # ------------------------------------------------------------ actions

    def _apply(self):
        """(Re)start the rain with the saved configuration."""
        if self._applying:
            self._apply_again = True   # picked up when the restart under way finishes
            return
        if self._busy:
            return                     # an install or uninstall is running
        mons, cfg = self.monitors, self.cfg
        self._applying = True
        self._set_busy(True)

        def done(_count, error):
            self._applying = False
            self._set_busy(False)
            self._refresh_running()
            again, self._apply_again = self._apply_again, False
            if again:
                self._apply()
            elif error:
                self._error("Could not start the rain", error)
        _in_thread(lambda: engine.start(config.active_settings(cfg, mons), mons), done)

    def _on_power(self, *_):
        if self._syncing:
            return
        if self.power_row.get_active():
            self._flush()
            self._apply()
        else:
            self._set_busy(True)
            _in_thread(engine.stop, lambda *_: (self._set_busy(False), self._refresh_running()))

    def _on_login(self, *_):
        self.cfg = replace(self.cfg, start_at_login=self.login_row.get_active())
        self._persist(lambda: installer.set_autostart(self.cfg.start_at_login))

    def _persist(self, extra=None):
        try:
            config.save(self.cfg, self.monitors)
            if extra:
                extra()
        except OSError as err:
            self._error("Could not save", err)
            return False
        return True

    def _on_download_font(self, *_):
        self.font_download.set_sensitive(False)
        self.font_download.set_label("Downloading…")

        def done(_result, error):
            self.font_download.set_sensitive(True)
            self.font_download.set_label("Download font")
            self._fonts_ok.clear()
            self._refresh_installed()
            self._refresh_form()
            if error:
                self._error("Could not download the font", error)
                return
            self._toast("Matrix font installed")
            if engine.is_running():
                self._apply()          # the saved settings may have been waiting for it
        _in_thread(installer.install_matrix_font, done)

    def _on_redetect(self, *_):
        shown = self._form_config()
        self.monitors = monitors.detect()
        saved, self.cfg = self.cfg, shown
        self._load_form()          # rebuilds the monitor rows, keeps unsaved edits
        self.cfg = saved
        self._on_form_changed()
        count = len(self.monitors)
        self._toast(f"{count} monitor{'s' if count != 1 else ''} detected")

    def _on_install_clicked(self, *_):
        if not self.installed:
            self._run_installer("Installing…", lambda progress: installer.install(progress),
                                "Could not install", f"{APP_NAME} is installed")
            return
        packages = installer.read_record().get("packages", [])
        dialog = Adw.AlertDialog(
            heading=f"Uninstall {APP_NAME}?",
            body="This turns the rain off and removes the app launcher, the start-at-login "
                 "entry and anything Active Matrix built for itself. Your settings are kept.")
        check = None
        if packages:
            check = Gtk.CheckButton(
                label="Also remove the packages it installed: " + ", ".join(packages))
            dialog.set_extra_child(check)
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("uninstall", "Uninstall")
        dialog.set_response_appearance("uninstall", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_default_response("cancel")
        dialog.set_close_response("cancel")

        def on_response(_dialog, response):
            if response != "uninstall":
                return
            remove = bool(check and check.get_active())
            self._run_installer(
                "Uninstalling…",
                lambda progress: installer.uninstall(remove_packages=remove, progress=progress),
                "Could not uninstall", f"{APP_NAME} is uninstalled")
        dialog.connect("response", on_response)
        dialog.present(self)

    def _run_installer(self, first_message, work, error_heading, success):
        self._set_busy(True, first_message)

        def progress(message):
            GLib.idle_add(lambda: self.install_label.set_text(message) and False)

        def done(_result, error):
            self._set_busy(False)
            self._fonts_ok.clear()     # install adds the Matrix font, uninstall removes it
            self._refresh_installed()
            self._refresh_running()
            self._refresh_form()
            if not self.installed and self.login_row.get_active():
                self.login_row.set_active(False)   # its autostart entry is gone
            if error:
                self._error(error_heading, error)
            else:
                self._toast(success)
        _in_thread(lambda: work(progress), done)


def run():
    GLib.set_prgname(SLUG)   # matches StartupWMClass so the dock shows our icon
    app = Adw.Application(application_id=APP_ID, flags=Gio.ApplicationFlags.DEFAULT_FLAGS)
    app.connect("activate", lambda a: (a.props.active_window or Window(a)).present())
    return app.run(sys.argv[:1])
