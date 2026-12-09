# SPDX-License-Identifier: GPL-3.0-or-later
#
# Screen Hub window (tkinter + Sun Valley theme) and tray icon (pystray).
# The tray icon runs in its own thread: its actions are sent to the window through a queue.

import calendar
import os
import platform
import queue
import re
import subprocess
import threading
import tkinter as tk
import webbrowser
from datetime import datetime
from tkinter import colorchooser, filedialog, ttk

from PIL import Image, ImageTk
from serial.tools.list_ports import comports

from hub import __version__, config as hub_config, hotkeys, idle, notify, plugins, prefs, remote
from hub.config import MAIN_DIRECTORY
from hub.engine import Engine, REVISIONS
from hub.update import PROJECT_URL, UpdateChecker
from library.log import logger

try:
    import sv_ttk
    import darkdetect
except ImportError:
    sv_ttk = darkdetect = None

try:
    import pystray
except Exception:
    pystray = None

ICON_PATH = MAIN_DIRECTORY / "res/icons/app/64.png"
PREVIEW_MAX = (300, 225)
NAV_WIDTH = 140  # navigation list (px)
NAV_ROWS = 19  # entries visible without scrolling
PAGE_HEIGHT = 340  # page area (px): a taller page scrolls, so the window does not grow with the settings
PAGE_TEXT = 400  # width at which the texts of a page wrap (px)
ORIENTATIONS = {"landscape": "Landscape", "landscape_flipped": "Landscape, turned 180°",
                "portrait": "Portrait", "portrait_flipped": "Portrait, turned 180°"}
HALF_HOURS = [f"{h:02d}:{m:02d}" for h in range(24) for m in (0, 30)]


CUSTOM_CHOICE = "Custom (type it)"
OWN_COLORS = "The colors of each screen"
MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
          "November", "December")


def accent_label(value) -> str:
    """Text of the accent color selector for a stored color."""
    color = prefs.parse_color(value)
    if not color:
        return OWN_COLORS
    value = "#%02x%02x%02x" % color
    return next((name for name, preset in prefs.ACCENTS if preset == value), value)


def accent_value(text) -> str:
    return next((preset for name, preset in prefs.ACCENTS if name == text), text if prefs.parse_color(text) else "")


def choice_label(field, value) -> str:
    """Text shown in the selector for a stored value."""
    return next((label for v, label in field.choices if v == value), str(value))


def choice_value(field, text: str):
    """Stored value for the text of a selector: a listed label, or what the user typed (custom)."""
    text = text.strip()
    for value, label in field.choices:
        if text == label:
            return value
    if not field.custom or text == CUSTOM_CHOICE:
        return field.default
    typed = re.search(r"\(([^()]+)\)\s*$", text)  # "Some name (VALUE)" typed by hand
    return (typed.group(1) if typed else text).strip()


def spin(parent, column, low, high, var, width=3, fmt="%02.0f", pad=0):
    """Number selector with arrows; typing is still possible, and wrong text falls back when read."""
    box = ttk.Spinbox(parent, from_=low, to=high, textvariable=var, width=width, wrap=True, format=fmt)
    box.grid(row=0, column=column, padx=(pad, 0))
    return box


def read_int(var, low, high, fallback):
    try:
        return max(low, min(high, int(float(var.get()))))
    except (tk.TclError, ValueError):
        return fallback


class ScrollFrame(ttk.Frame):
    """Area of a fixed size whose content (`body`) scrolls vertically when it is taller."""

    def __init__(self, parent):
        super().__init__(parent)
        background = ttk.Style().lookup("TFrame", "background") or self.winfo_toplevel().cget("background")
        self.canvas = tk.Canvas(self, highlightthickness=0, borderwidth=0, background=background, width=10, height=10)
        self.bar = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=self.bar.set)
        self.sized = False
        # The canvas keeps the size it is given: if it stretched with the bar, showing and hiding the bar
        # would resize it and never settle
        self.canvas.grid(row=0, column=0, sticky="nw")
        self.bar.grid(row=0, column=1, sticky="ns", padx=(4, 0))
        self.columnconfigure(1, minsize=self.bar.winfo_reqwidth() + 4)  # same width with or without the bar
        self.body = ttk.Frame(self.canvas)
        self.canvas.create_window(0, 0, window=self.body, anchor="nw")
        self.body.bind("<Configure>", lambda e: self._update())
        self.canvas.bind("<Configure>", lambda e: self._update())

    def set_size(self, width, height):
        self.height = height
        self.sized = True
        self.canvas.configure(width=width, height=height)
        self._update()

    def scrollable(self):
        return self.sized and self.body.winfo_reqheight() > self.height

    def _update(self):
        if not self.sized:
            return
        self.canvas.configure(scrollregion=(0, 0, self.body.winfo_reqwidth(), self.body.winfo_reqheight()))
        if self.scrollable():
            self.bar.grid()
        else:
            self.bar.grid_remove()
            self.canvas.yview_moveto(0)

    def scroll(self, steps):
        if self.scrollable():
            self.canvas.yview_scroll(steps, "units")


class DateTimeVar:
    """Day / month / year / hour / minute selectors, read and written as 'YYYY-MM-DD HH:MM'."""

    def __init__(self, parent):
        self.day, self.year, self.hour, self.minute = (tk.StringVar() for _ in range(4))
        self.month = tk.StringVar()
        date = ttk.Frame(parent)  # two lines, so the page stays narrow
        date.grid(row=0, column=0, sticky="w")
        spin(date, 0, 1, 31, self.day, fmt="%.0f")
        ttk.Combobox(date, textvariable=self.month, values=MONTHS, width=10, state="readonly").grid(
            row=0, column=1, padx=(4, 0))
        spin(date, 2, 1900, 2999, self.year, width=5, fmt="%.0f", pad=4)
        clock = ttk.Frame(parent)
        clock.grid(row=1, column=0, sticky="w", pady=(6, 0))
        spin(clock, 0, 0, 23, self.hour)
        ttk.Label(clock, text="h").grid(row=0, column=1, padx=(4, 10))
        spin(clock, 2, 0, 59, self.minute)
        ttk.Label(clock, text="min").grid(row=0, column=3, padx=(4, 0))

    def set(self, value):
        when = None
        for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d", "%d/%m/%Y %H:%M", "%d/%m/%Y"):
            try:
                when = datetime.strptime(" ".join(str(value).split()), fmt)
                break
            except ValueError:
                pass
        if when is None:  # nothing saved yet: suggest the next New Year
            when = datetime(datetime.now().year + 1, 1, 1)
        self.day.set(str(when.day))
        self.month.set(MONTHS[when.month - 1])
        self.year.set(str(when.year))
        self.hour.set(f"{when.hour:02d}")
        self.minute.set(f"{when.minute:02d}")

    def get(self):
        now = datetime.now()
        year = read_int(self.year, 1900, 2999, now.year)
        month = MONTHS.index(self.month.get()) + 1 if self.month.get() in MONTHS else now.month
        day = min(read_int(self.day, 1, 31, 1), calendar.monthrange(year, month)[1])  # e.g. 31 February -> 28/29
        return (f"{year:04d}-{month:02d}-{day:02d} "
                f"{read_int(self.hour, 0, 23, 0):02d}:{read_int(self.minute, 0, 59, 0):02d}")


class DurationVar:
    """Hours / minutes / seconds selectors, read and written as a number of seconds."""

    def __init__(self, parent):
        self.hours, self.minutes, self.seconds = (tk.StringVar() for _ in range(3))
        for i, (var, high, unit) in enumerate(((self.hours, 99, "h"), (self.minutes, 59, "min"),
                                               (self.seconds, 59, "s"))):
            spin(parent, 2 * i, 0, high, var, pad=10 if i else 0)
            ttk.Label(parent, text=unit).grid(row=0, column=2 * i + 1, padx=(4, 0))

    def set(self, value):
        try:
            total = max(0, int(value))
        except (TypeError, ValueError):
            total = 0
        self.hours.set(f"{total // 3600:02d}")
        self.minutes.set(f"{total % 3600 // 60:02d}")
        self.seconds.set(f"{total % 60:02d}")

    def get(self):
        return (read_int(self.hours, 0, 99, 0) * 3600 + read_int(self.minutes, 0, 59, 0) * 60
                + read_int(self.seconds, 0, 59, 0))


class HubWindow:
    def __init__(self, engine: Engine, start_hidden: bool = False, updates: UpdateChecker = None):
        self.engine = engine
        self.updates = updates or UpdateChecker(enabled=False)  # not started: no check, nothing shown
        self.update_shown = None  # version currently announced in the window / tray
        self.screens = engine.screens
        self.actions = queue.Queue()  # actions coming from the tray icon thread
        self.preview_src = None
        self.preview_photo = None
        self.field_vars = {}  # {screen id: {field key: (Field, tk variable)}}
        self.screen_status = {}  # {screen id: StringVar} status line in each screen page

        self.root = tk.Tk()
        self.root.title("Screen Hub")
        self.root.resizable(False, False)
        try:
            self.root.iconphoto(True, tk.PhotoImage(file=str(ICON_PATH)))
        except tk.TclError:
            pass
        if sv_ttk:
            dark = bool(darkdetect.isDark())
            sv_ttk.use_dark_theme() if dark else sv_ttk.use_light_theme()
            self._titlebar(dark)

        self.hotkeys = hotkeys.Hotkeys(lambda action: self.actions.put(lambda: self._hotkey(action)))
        self.remote = remote.Remote(self._remote_request)
        self._build()
        self._load_vars(engine.get_config())
        self.hotkeys.set_enabled(bool(engine.get_config().get("hotkeys")))
        self._configure_remote(engine.get_config())

        self.tray = self._create_tray()
        self.root.protocol("WM_DELETE_WINDOW", self.hide if self.tray else self.quit)
        if start_hidden and self.tray:
            self.root.withdraw()
        self.root.after(200, self._tick)

    # ------------------------------------------------------------ layout
    def _build(self):
        main = ttk.Frame(self.root, padding=12)
        main.grid(sticky="nsew")

        # Left: live preview + status
        left = ttk.Frame(main)
        left.grid(row=0, column=0, sticky="n", padx=(0, 16))
        ttk.Label(left, text="Screen preview", font=("Segoe UI", 11, "bold")).grid(sticky="w", pady=(0, 6))
        self.preview_label = ttk.Label(left)
        self.preview_label.grid(sticky="w")
        self.status_var = tk.StringVar()
        ttk.Label(left, textvariable=self.status_var, wraplength=PREVIEW_MAX[0]).grid(sticky="w", pady=(8, 0))
        buttons = ttk.Frame(left)
        buttons.grid(sticky="w", pady=(8, 0))
        ttk.Button(buttons, text="Next screen ▶", command=self.engine.next_screen).grid(row=0, column=0)
        ttk.Button(buttons, text="Reconnect display", command=self.engine.reconnect).grid(row=0, column=1, padx=(6, 0))
        # New version notice (hidden until the update checker finds one)
        self.update_bar = ttk.Frame(left)
        self.update_bar.grid(sticky="w", pady=(12, 0))
        self.update_var = tk.StringVar()
        ttk.Label(self.update_bar, textvariable=self.update_var, foreground="#e0a030").grid(row=0, column=0)
        ttk.Button(self.update_bar, text="Download", command=self.open_download).grid(row=0, column=1, padx=8)
        self.update_bar.grid_remove()

        # Middle: navigation list (a vertical list keeps the window width fixed as screens are added)
        nav_box = ttk.Frame(main)
        nav_box.grid(row=0, column=1, sticky="ns", padx=(0, 4))
        nav_box.rowconfigure(0, weight=1)
        # Flat list: drop the expand arrow the theme draws in front of every row
        ttk.Style().layout("Nav.Treeview.Item", [("Treeitem.padding", {"sticky": "nswe", "children": [
            ("Treeitem.text", {"side": "left", "sticky": ""})]})])
        self.nav = ttk.Treeview(nav_box, show="tree", selectmode="browse", height=NAV_ROWS, style="Nav.Treeview")
        self.nav.column("#0", width=NAV_WIDTH, stretch=False)
        self.nav.tag_configure("group", foreground="#8a94a6", font=("Segoe UI", 8, "bold"))
        self.nav.grid(row=0, column=0, sticky="ns")
        self.nav.bind("<<TreeviewSelect>>", self._on_nav)

        # Right: the selected page
        right = ttk.Frame(main)
        right.grid(row=0, column=2, sticky="n")
        self.pages = ttk.Frame(right)
        self.pages.grid(sticky="nsew")
        self.page_frames = {}  # {page id: frame}
        self.page_scrolls = {}  # {page id: ScrollFrame with the page content}
        self.current_page = "show"

        self._add_group("GENERAL")
        self._build_show_tab()
        self._build_display_tab()
        self._build_prefs_tab()
        self._build_about_tab()
        self._add_group("SCREENS")
        for sid, screen in self.screens.items():
            self._build_screen_tab(sid, screen)
        if len(self.nav.get_children()) > NAV_ROWS:  # more entries than fit: let the list scroll
            scroll = ttk.Scrollbar(nav_box, orient="vertical", command=self.nav.yview)
            scroll.grid(row=0, column=1, sticky="ns")
            self.nav.configure(yscrollcommand=scroll.set)
        # Every page gets the same area: as wide as the widest one, and no taller than PAGE_HEIGHT
        self.root.update_idletasks()
        width = max(s.body.winfo_reqwidth() for s in self.page_scrolls.values())
        height = min(PAGE_HEIGHT, max(s.body.winfo_reqheight() for s in self.page_scrolls.values()))
        for scroll in self.page_scrolls.values():
            scroll.set_size(width, height)
        # The wheel scrolls the page; over a selector it would otherwise change its value by accident
        for cls in ("TCombobox", "TSpinbox"):
            for event in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
                self.root.unbind_class(cls, event)
        self.root.bind_all("<MouseWheel>", lambda e: self._on_wheel(e, -1 if e.delta > 0 else 1))
        self.root.bind_all("<Button-4>", lambda e: self._on_wheel(e, -1))
        self.root.bind_all("<Button-5>", lambda e: self._on_wheel(e, 1))
        self.select_page(self.current_page)

        buttons = ttk.Frame(right)
        buttons.grid(sticky="e", pady=(12, 0))
        self.saved_var = tk.StringVar()
        ttk.Label(buttons, textvariable=self.saved_var).grid(row=0, column=0, padx=8)
        ttk.Button(buttons, text="Apply", style="Accent.TButton", command=self.apply).grid(row=0, column=1)

    # ------------------------------------------------------------ navigation
    def _add_group(self, title):
        self.nav.insert("", "end", iid=f"group:{title}", text=title, tags=("group",))

    def _add_page(self, page_id, title) -> ttk.Frame:
        """New entry in the navigation list; returns the frame to fill with the page content."""
        self.nav.insert("", "end", iid=page_id, text=f"  {title}")
        page = ttk.Frame(self.pages, padding=(12, 0, 0, 4))
        page.grid(row=0, column=0, sticky="nsew")  # all pages share one cell: the selected one is raised
        ttk.Label(page, text=title, font=("Segoe UI", 13, "bold")).grid(sticky="w", pady=(0, 8))
        scroll = ScrollFrame(page)
        scroll.grid(sticky="nsew")
        self.page_frames[page_id] = page
        self.page_scrolls[page_id] = scroll
        return scroll.body

    def _on_wheel(self, event, steps):
        """Mouse wheel anywhere over the page area scrolls the current page (the navigation list scrolls itself)."""
        widget = self.root.winfo_containing(event.x_root, event.y_root)
        while widget is not None and widget is not self.pages:
            widget = getattr(widget, "master", None)
        if widget is self.pages:
            self.page_scrolls[self.current_page].scroll(steps)

    def select_page(self, page_id):
        self.current_page = page_id
        self.page_frames[page_id].tkraise()
        if self.nav.selection() != (page_id,):
            self.nav.selection_set(page_id)
        self.nav.see(page_id)

    def _on_nav(self, event=None):
        selected = self.nav.selection()
        if selected and selected[0] in self.page_frames:
            if selected[0] != self.current_page:
                self.select_page(selected[0])
        else:  # group titles cannot be selected
            self.nav.selection_set(self.current_page)

    # ------------------------------------------------------------ pages
    def _build_show_tab(self):
        tab = self._add_page("show", "Screens")

        mode_box = ttk.LabelFrame(tab, text="What to show", padding=10)
        mode_box.grid(sticky="ew")
        self.mode_var = tk.StringVar()
        self.fixed_var = tk.StringVar()
        # Changes in this page are applied immediately (no need to click "Apply")
        ttk.Radiobutton(mode_box, text="One fixed screen:", variable=self.mode_var, value="fixed",
                        command=self.apply).grid(row=0, column=0, sticky="w")
        fixed = ttk.Combobox(mode_box, textvariable=self.fixed_var, state="readonly", width=18,
                             values=[s.name for s in self.screens.values()])
        fixed.grid(row=0, column=1, sticky="w", padx=6)
        fixed.bind("<<ComboboxSelected>>", lambda e: (self.mode_var.set("fixed"), self.apply()))
        ttk.Radiobutton(mode_box, text="Rotate between the screens checked below", variable=self.mode_var,
                        value="rotate", command=self.apply).grid(row=1, column=0, columnspan=2, sticky="w", pady=(4, 0))

        self.skip_empty_var = tk.BooleanVar()
        ttk.Checkbutton(mode_box, text="Skip screens with nothing to show", variable=self.skip_empty_var,
                        command=self.apply).grid(row=2, column=0, columnspan=2, sticky="w", pady=(4, 0), padx=(24, 0))

        self.rot_box = ttk.LabelFrame(tab, text="Rotation", padding=10)
        self.rot_box.grid(sticky="ew", pady=(10, 0))
        self.rot_rows = []  # [(screen_id, BooleanVar, IntVar)]

    def _build_display_tab(self):
        disp = self._add_page("display", "Display")
        self.rev_var, self.port_var = tk.StringVar(), tk.StringVar()
        self.orient_var, self.bright_var = tk.StringVar(), tk.IntVar()
        self.width_var, self.height_var = tk.IntVar(), tk.IntVar()
        self.partial_var = tk.BooleanVar()
        ttk.Label(disp, text="Revision").grid(row=0, column=0, sticky="w")
        ttk.Combobox(disp, textvariable=self.rev_var, values=REVISIONS, state="readonly", width=10).grid(
            row=0, column=1, sticky="w", padx=6, pady=4)
        ttk.Label(disp, text="Port").grid(row=1, column=0, sticky="w")
        self.port_combo = ttk.Combobox(disp, textvariable=self.port_var, width=10, postcommand=self._refresh_ports)
        self.port_combo.grid(row=1, column=1, sticky="w", padx=6, pady=4)
        ttk.Label(disp, text="Orientation").grid(row=2, column=0, sticky="w")
        ttk.Combobox(disp, textvariable=self.orient_var, values=list(ORIENTATIONS.values()), state="readonly",
                     width=20).grid(row=2, column=1, sticky="w", padx=6, pady=4)
        ttk.Label(disp, text="Size (portrait)").grid(row=3, column=0, sticky="w")
        size = ttk.Frame(disp)
        size.grid(row=3, column=1, sticky="w", padx=6, pady=4)
        ttk.Spinbox(size, from_=80, to=2000, textvariable=self.width_var, width=5).grid(row=0, column=0)
        ttk.Label(size, text="×").grid(row=0, column=1, padx=4)
        ttk.Spinbox(size, from_=80, to=2000, textvariable=self.height_var, width=5).grid(row=0, column=2)
        ttk.Label(disp, text="Brightness").grid(row=4, column=0, sticky="w")
        bright = ttk.Frame(disp)
        bright.grid(row=4, column=1, sticky="w", padx=6, pady=4)
        ttk.Scale(bright, from_=0, to=100, variable=self.bright_var, length=200,
                  command=lambda v: self.bright_var.set(int(float(v)))).grid(row=0, column=0)
        ttk.Label(bright, textvariable=self.bright_var, width=4).grid(row=0, column=1, padx=6)
        self.bright_warn = ttk.Label(disp, text="", foreground="#e0a030")
        self.bright_warn.grid(row=5, column=0, columnspan=2, sticky="w")
        ttk.Checkbutton(disp, text="Send only the parts of the image that changed (faster)",
                        variable=self.partial_var).grid(row=6, column=0, columnspan=2, sticky="w", pady=(8, 0))
        # Night period and idle PC
        self.night_var, self.night_bright_var = tk.BooleanVar(), tk.IntVar()
        self.night_start_var, self.night_end_var = tk.StringVar(), tk.StringVar()
        self.idle_var = tk.IntVar()
        night = ttk.Frame(disp)
        night.grid(row=7, column=0, columnspan=2, sticky="w", pady=(8, 0))
        ttk.Checkbutton(night, text="Dim from", variable=self.night_var).grid(row=0, column=0)
        ttk.Combobox(night, textvariable=self.night_start_var, values=HALF_HOURS, state="readonly", width=5).grid(
            row=0, column=1, padx=(4, 0))
        ttk.Label(night, text="to").grid(row=0, column=2, padx=6)
        ttk.Combobox(night, textvariable=self.night_end_var, values=HALF_HOURS, state="readonly", width=5).grid(
            row=0, column=3)
        ttk.Label(disp, text="Dimmed brightness").grid(row=8, column=0, sticky="w")
        dimmed = ttk.Frame(disp)
        dimmed.grid(row=8, column=1, sticky="w", padx=6, pady=4)
        ttk.Scale(dimmed, from_=0, to=100, variable=self.night_bright_var, length=200,
                  command=lambda v: self.night_bright_var.set(int(float(v)))).grid(row=0, column=0)
        ttk.Label(dimmed, textvariable=self.night_bright_var, width=4).grid(row=0, column=1, padx=6)
        if idle.supported():
            off = ttk.Frame(disp)
            off.grid(row=9, column=0, columnspan=2, sticky="w", pady=(4, 0))
            ttk.Label(off, text="Backlight off after").grid(row=0, column=0)
            ttk.Spinbox(off, from_=0, to=600, textvariable=self.idle_var, width=4).grid(row=0, column=1, padx=6)
            ttk.Label(off, text="idle minutes (0 = never)").grid(row=0, column=2)
        self.bright_var.trace_add("write", lambda *a: self._update_warning())
        self.rev_var.trace_add("write", lambda *a: self._update_warning())

    def _build_screen_tab(self, sid, screen):
        tab = self._add_page(f"screen:{sid}", screen.name)
        row = 0
        if not screen.fields and not screen.actions:
            ttk.Label(tab, text="This screen has no settings.", foreground="#8a94a6").grid(row=row, column=0,
                                                                                           sticky="w")
            row += 1
        self.field_vars[sid] = {}
        conditional = []  # (field that decides, values that show the row, widgets of the row)
        for field in screen.fields:
            if field.kind == "bool":
                var = tk.BooleanVar()
                widgets = [ttk.Checkbutton(tab, text=field.label, variable=var)]
                widgets[0].grid(row=row, column=0, columnspan=2, sticky="w", pady=4)
            else:
                label = ttk.Label(tab, text=field.label)
                label.grid(row=row, column=0, sticky="w", pady=4)
                if field.kind == "choice":
                    var = tk.StringVar()
                    labels = [label for _, label in field.choices] + ([CUSTOM_CHOICE] if field.custom else [])
                    box = ttk.Combobox(tab, textvariable=var, values=labels, width=30,
                                       state="normal" if field.custom else "readonly")
                    box.bind("<<ComboboxSelected>>", lambda e, c=box, v=var: self._choice_selected(c, v))
                elif field.kind == "int":
                    var = tk.IntVar()
                    box = ttk.Spinbox(tab, from_=1, to=99999, textvariable=var, width=6)
                elif field.kind == "folder":
                    var = tk.StringVar()
                    box = ttk.Frame(tab)
                    ttk.Entry(box, textvariable=var, width=20).grid(row=0, column=0)
                    ttk.Button(box, text="Browse...", command=lambda v=var: self._browse_folder(v)).grid(
                        row=0, column=1, padx=(6, 0))
                elif field.kind == "datetime":
                    box = ttk.Frame(tab)
                    var = DateTimeVar(box)
                    label.grid_configure(sticky="nw", pady=(10, 4))  # two lines of selectors: label on the first
                elif field.kind == "duration":
                    box = ttk.Frame(tab)
                    var = DurationVar(box)
                else:
                    var = tk.StringVar()
                    box = ttk.Entry(tab, textvariable=var, width=30, show="•" if field.kind == "secret" else "")
                box.grid(row=row, column=1, sticky="w", padx=6)
                widgets = [label, box]
            self.field_vars[sid][field.key] = (field, var)
            if field.when:
                conditional.append((field.when[0], field.when[1], widgets))
            row += 1

        def show_rows(*_):  # rows that only make sense for some value of another field (e.g. the mode)
            for key, values, widgets in conditional:
                other, other_var = self.field_vars[sid][key]
                value = other_var.get()
                shown = (choice_value(other, value) if other.kind == "choice" else value) in values
                for widget in widgets:
                    widget.grid() if shown else widget.grid_remove()

        for key in {key for key, _, _ in conditional}:
            self.field_vars[sid][key][1].trace_add("write", show_rows)
        if conditional:  # keep the label column as wide as with every row shown, or the fields would jump
            tab.update_idletasks()
            tab.columnconfigure(0, minsize=max(tab.grid_bbox(0, r)[2] for r in range(row)))
            tab.columnconfigure(1, weight=1)  # space left by the texts below goes to the fields, not the labels
        show_rows()

        if screen.actions:
            bar = ttk.Frame(tab)
            bar.grid(row=row, column=0, columnspan=2, sticky="w", pady=(10, 0))
            for i, (aid, label) in enumerate(screen.actions):
                ttk.Button(bar, text=label, command=lambda a=aid: self._run_action(sid, a)).grid(
                    row=0, column=i, padx=(0, 6))
            row += 1

        status = tk.StringVar()
        self.screen_status[sid] = status
        ttk.Label(tab, textvariable=status, foreground="#5fb3ff", wraplength=PAGE_TEXT).grid(
            row=row, column=0, columnspan=2, sticky="w", pady=(10, 0))
        row += 1
        if screen.help_text:
            ttk.Label(tab, text=screen.help_text, wraplength=PAGE_TEXT, justify="left").grid(
                row=row, column=0, columnspan=2, sticky="w", pady=(10, 0))

    def _browse_folder(self, var):
        folder = filedialog.askdirectory(parent=self.root, initialdir=var.get() or None, mustexist=True)
        if folder:
            var.set(folder)

    @staticmethod
    def _choice_selected(combo, var):
        if var.get() == CUSTOM_CHOICE:  # empty the box and let the user type
            var.set("")
            combo.focus_set()
        combo.selection_clear()

    def _build_prefs_tab(self):
        tab = self._add_page("prefs", "Preferences")
        self.fahrenheit_var, self.clock_12h_var, self.hotkeys_var = tk.BooleanVar(), tk.BooleanVar(), tk.BooleanVar()
        # Applied immediately, like the Screens page
        ttk.Checkbutton(tab, text="Temperatures in Fahrenheit", variable=self.fahrenheit_var,
                        command=self.apply).grid(sticky="w", pady=2)
        ttk.Checkbutton(tab, text="12-hour clock (AM / PM)", variable=self.clock_12h_var,
                        command=self.apply).grid(sticky="w", pady=2)
        self.accent_var = tk.StringVar()
        accent = ttk.Frame(tab)
        accent.grid(sticky="w", pady=(6, 2))
        ttk.Label(accent, text="Accent color").grid(row=0, column=0)
        combo = ttk.Combobox(accent, textvariable=self.accent_var, state="readonly", width=18,
                             values=[OWN_COLORS] + [name for name, _ in prefs.ACCENTS])
        combo.grid(row=0, column=1, padx=8)
        combo.bind("<<ComboboxSelected>>", lambda e: self.apply())
        ttk.Button(accent, text="Other...", command=self._pick_accent).grid(row=0, column=2)
        if hotkeys.supported():
            ttk.Checkbutton(tab, text="Keyboard shortcuts that work in any program", variable=self.hotkeys_var,
                            command=self.apply).grid(sticky="w", pady=(12, 2))
            keys = "\n".join(label for label, _ in hotkeys.SHORTCUTS.values())
            ttk.Label(tab, text=keys, foreground="#8a94a6", justify="left").grid(sticky="w", padx=(28, 0))
            self.hotkeys_status = tk.StringVar()
            ttk.Label(tab, textvariable=self.hotkeys_status, foreground="#e0a030", wraplength=PAGE_TEXT,
                      justify="left").grid(sticky="w", padx=(28, 0))

        self.remote_var, self.remote_port_var, self.remote_status = tk.BooleanVar(), tk.IntVar(), tk.StringVar()
        ttk.Checkbutton(tab, text="Control from other programs of this computer (HTTP)", variable=self.remote_var,
                        command=self.apply).grid(sticky="w", pady=(12, 2))
        port = ttk.Frame(tab)
        port.grid(sticky="w", padx=(28, 0))
        ttk.Label(port, text="Port").grid(row=0, column=0)
        ttk.Spinbox(port, from_=1024, to=65535, textvariable=self.remote_port_var, width=6).grid(row=0, column=1, padx=6)
        ttk.Label(port, textvariable=self.remote_status, foreground="#e0a030").grid(row=0, column=2, padx=6)
        commands = "\n".join(f"/{path}: {what}" for path, what in remote.COMMANDS)
        ttk.Label(tab, text="Open one of these addresses from a script, a shortcut or a Stream Deck:\n" + commands,
                  foreground="#8a94a6", wraplength=PAGE_TEXT, justify="left").grid(sticky="w", padx=(28, 0), pady=(2, 0))

        ttk.Label(tab, text="Your own screens", font=("Segoe UI", 10, "bold")).grid(sticky="w", pady=(14, 2))
        loaded = [s.name for s in self.screens.values() if type(s).__module__.startswith("screen_hub_plugin_")]
        text = ("Python files in the plugin folder are loaded as extra screens when Screen Hub starts. They run with "
                "the same rights as the app: only use files you trust.")
        text += f"\nLoaded: {', '.join(loaded)}." if loaded else "\nNo plugin screen loaded."
        ttk.Label(tab, text=text, wraplength=PAGE_TEXT, justify="left").grid(sticky="w")
        for name, why in plugins.errors.items():
            ttk.Label(tab, text=f"{name} was not loaded: {why}", foreground="#e0a030", wraplength=PAGE_TEXT,
                      justify="left").grid(sticky="w")
        ttk.Button(tab, text="Open the plugin folder", command=self.open_plugin_folder).grid(sticky="w", pady=(8, 0))

    @staticmethod
    def open_plugin_folder():
        folder = plugins.PLUGIN_DIRECTORY
        try:
            folder.mkdir(parents=True, exist_ok=True)
            if platform.system() == "Windows":
                os.startfile(folder)
            else:
                subprocess.Popen(["open" if platform.system() == "Darwin" else "xdg-open", str(folder)])
        except OSError as e:
            logger.error(f"Cannot open {folder}: {e}")

    def _hotkey(self, action):
        if action == "next":
            self.engine.next_screen()
        elif action in self.screens:
            self.engine.run_action(action, "toggle")

    def _pick_accent(self):
        current = accent_value(self.accent_var.get()) or prefs.ACCENTS[0][1]
        color = colorchooser.askcolor(color=current, parent=self.root, title="Accent color")[1]
        if color:
            self.accent_var.set(accent_label(color))
            self.apply()

    # ------------------------------------------------------------ local control (hub/remote.py)
    def _configure_remote(self, cfg):
        settings = cfg.get("remote") or hub_config.DEFAULT_REMOTE
        self.remote.configure(bool(settings["enabled"]), int(settings["port"]))

    def _set_mode(self, mode, screen=None):
        cfg = self.engine.get_config()
        cfg["mode"] = mode
        if screen:
            cfg["fixed_screen"] = screen
        self._set_config(cfg)
        self._load_vars(cfg)

    def _remote_request(self, parts):
        """Called from a server thread: the command runs in the Tk thread, like the tray actions."""
        done, answer = threading.Event(), []

        def run():
            try:
                answer.append(self._remote_command(parts))
            except Exception as e:
                logger.warning(f"Local control failed: {type(e).__name__}")
            done.set()
        self.actions.put(run)
        done.wait(timeout=5)
        return answer[0] if answer else (503, {"ok": False, "error": "Screen Hub is busy"})

    def _remote_status(self):
        cfg = self.engine.get_config()
        return {"ok": True, "app": "Screen Hub", "version": __version__, "mode": cfg["mode"],
                "fixed_screen": cfg["fixed_screen"], "showing": self.engine.current,
                "display": self.engine.status_text(),
                "screens": [{"id": sid, "name": screen.name, "actions": [aid for aid, _ in screen.actions],
                             "status": screen.status_line()} for sid, screen in self.screens.items()]}

    def _remote_command(self, parts):
        command, args = (parts[0].lower() if parts else "status"), parts[1:]
        if command == "status" and not args:
            return 200, self._remote_status()
        if command == "next" and not args:
            self.engine.next_screen()
        elif command == "rotate" and not args:
            self._set_mode("rotate")
        elif command == "reconnect" and not args:
            self.engine.reconnect()
        elif command == "screen" and len(args) == 1:
            if args[0] not in self.screens:
                return 404, {"ok": False, "error": f"Unknown screen: {args[0]}", "screens": list(self.screens)}
            self._set_mode("fixed", args[0])
        elif command == "action" and len(args) == 2:
            screen = self.screens.get(args[0])
            if screen is None:
                return 404, {"ok": False, "error": f"Unknown screen: {args[0]}", "screens": list(self.screens)}
            actions = [aid for aid, _ in screen.actions]
            if args[1] not in actions:
                return 404, {"ok": False, "error": f"Unknown action: {args[1]}", "actions": actions}
            self.engine.run_action(args[0], args[1])
        else:
            return 404, {"ok": False, "error": "Unknown command", "commands": [path for path, _ in remote.COMMANDS]}
        return 200, {"ok": True}

    def _build_about_tab(self):
        tab = self._add_page("about", "About")
        ttk.Label(tab, text=f"Screen Hub {__version__}", font=("Segoe UI", 11, "bold")).grid(sticky="w")
        link = ttk.Label(tab, text=PROJECT_URL, foreground="#5fb3ff", cursor="hand2")
        link.grid(sticky="w", pady=(2, 12))
        link.bind("<Button-1>", lambda e: webbrowser.open(PROJECT_URL))
        self.check_updates_var = tk.BooleanVar()
        # Applied immediately, like the Screens page
        ttk.Checkbutton(tab, text="Check for a new version once a day", variable=self.check_updates_var,
                        command=self.apply).grid(sticky="w")
        row = ttk.Frame(tab)
        row.grid(sticky="w", pady=(10, 0))
        ttk.Button(row, text="Check now", command=self.updates.check_now).grid(row=0, column=0)
        self.update_status_var = tk.StringVar()
        ttk.Label(row, textvariable=self.update_status_var).grid(row=0, column=1, padx=8)
        ttk.Label(tab, text="The check only asks GitHub for the latest release. Nothing is downloaded or "
                            "installed automatically.", wraplength=PAGE_TEXT, justify="left").grid(sticky="w", pady=(12, 0))

    def open_download(self):
        webbrowser.open(self.updates.url)

    def _rebuild_rotation(self, rotation):
        for child in self.rot_box.winfo_children():
            child.destroy()
        self.rot_rows = []
        for i, entry in enumerate(rotation):
            sid = entry["screen"]
            enabled, seconds = tk.BooleanVar(value=entry["enabled"]), tk.IntVar(value=entry["seconds"])
            ttk.Checkbutton(self.rot_box, text=self.screens[sid].name, variable=enabled, command=self.apply).grid(
                row=i, column=0, sticky="w")
            ttk.Spinbox(self.rot_box, from_=5, to=3600, increment=5, textvariable=seconds, width=6).grid(
                row=i, column=1, padx=6, pady=2)
            ttk.Label(self.rot_box, text="s").grid(row=i, column=2, sticky="w")
            ttk.Button(self.rot_box, text="↑", width=2, command=lambda k=i: self._move(k, -1)).grid(
                row=i, column=3, padx=(8, 2))
            ttk.Button(self.rot_box, text="↓", width=2, command=lambda k=i: self._move(k, 1)).grid(row=i, column=4)
            self.rot_rows.append((sid, enabled, seconds))

    def _move(self, index, delta):
        rotation = self._read_rotation()
        j = index + delta
        if 0 <= j < len(rotation):
            rotation[index], rotation[j] = rotation[j], rotation[index]
            self._rebuild_rotation(rotation)
            self.apply()

    def _refresh_ports(self):
        self.port_combo["values"] = ["AUTO"] + sorted(p.device for p in comports())

    def _update_warning(self):
        try:
            high = self.rev_var.get() == "A" and self.bright_var.get() > 50
        except tk.TclError:
            high = False
        self.bright_warn.configure(text="⚠ Revision A runs hot with brightness above 50%" if high else "")

    def _titlebar(self, dark):
        if platform.system() != "Windows":
            return
        try:
            import pywinstyles
            pywinstyles.change_header_color(self.root, "#1c1c1c" if dark else "#fafafa")
        except Exception:
            pass

    # ------------------------------------------------------------ config <-> widgets
    def _load_vars(self, cfg):
        self.mode_var.set(cfg["mode"])
        self.fixed_var.set(self.screens[cfg["fixed_screen"]].name)
        self._rebuild_rotation(cfg["rotation"])
        d = cfg["display"]
        self.rev_var.set(d["revision"])
        self.port_var.set(d["com_port"])
        self.orient_var.set(ORIENTATIONS.get(d["orientation"], "Landscape"))
        self.bright_var.set(int(d["brightness"]))
        self.width_var.set(int(d["width"]))
        self.height_var.set(int(d["height"]))
        self.partial_var.set(bool(d.get("partial_updates", True)))
        self.check_updates_var.set(bool(cfg.get("check_updates", True)))
        self.skip_empty_var.set(bool(cfg.get("skip_empty")))
        self.fahrenheit_var.set(bool(cfg["prefs"]["fahrenheit"]))
        self.clock_12h_var.set(bool(cfg["prefs"]["clock_12h"]))
        self.accent_var.set(accent_label(cfg["prefs"].get("accent")))
        self.remote_var.set(bool(cfg["remote"]["enabled"]))
        self.remote_port_var.set(int(cfg["remote"]["port"]))
        self.hotkeys_var.set(bool(cfg.get("hotkeys")))
        self.night_var.set(bool(cfg["night"]["enabled"]))
        self.night_start_var.set(cfg["night"]["start"])
        self.night_end_var.set(cfg["night"]["end"])
        self.night_bright_var.set(int(cfg["night"]["brightness"]))
        self.idle_var.set(int(cfg.get("idle_off_minutes") or 0))
        for sid, fields in self.field_vars.items():
            settings = cfg["screens"].get(sid, {})
            for key, (field, var) in fields.items():
                value = settings.get(key, field.default)
                var.set(choice_label(field, value) if field.kind == "choice" else value)

    def _read_rotation(self):
        rotation = []
        for sid, enabled, seconds in self.rot_rows:
            try:
                sec = max(5, int(seconds.get()))
            except (tk.TclError, ValueError):
                sec = hub_config.DEFAULT_ROTATION_S
            rotation.append({"screen": sid, "enabled": bool(enabled.get()), "seconds": sec})
        return rotation

    def _read_vars(self):
        cfg = self.engine.get_config()
        cfg["mode"] = self.mode_var.get()
        cfg["fixed_screen"] = next(sid for sid, s in self.screens.items() if s.name == self.fixed_var.get())
        cfg["rotation"] = self._read_rotation()
        cfg["check_updates"] = bool(self.check_updates_var.get())
        cfg["skip_empty"] = bool(self.skip_empty_var.get())
        cfg["prefs"] = {"fahrenheit": bool(self.fahrenheit_var.get()), "clock_12h": bool(self.clock_12h_var.get()),
                        "accent": accent_value(self.accent_var.get())}
        cfg["remote"] = {"enabled": bool(self.remote_var.get()),
                         "port": read_int(self.remote_port_var, 1024, 65535, cfg["remote"]["port"])}
        cfg["hotkeys"] = bool(self.hotkeys_var.get())
        try:
            idle_minutes = max(0, int(self.idle_var.get()))
        except (tk.TclError, ValueError):
            idle_minutes = cfg.get("idle_off_minutes", 0)
        cfg["idle_off_minutes"] = idle_minutes
        cfg["night"] = {"enabled": bool(self.night_var.get()), "start": self.night_start_var.get(),
                        "end": self.night_end_var.get(), "brightness": int(self.night_bright_var.get())}
        orientation = next(k for k, v in ORIENTATIONS.items() if v == self.orient_var.get())
        try:
            w, h = int(self.width_var.get()), int(self.height_var.get())
        except (tk.TclError, ValueError):
            w, h = cfg["display"]["width"], cfg["display"]["height"]
        cfg["display"] = {"revision": self.rev_var.get(), "com_port": self.port_var.get().strip() or "AUTO",
                          "width": min(w, h), "height": max(w, h),  # stored for portrait orientation
                          "brightness": int(self.bright_var.get()), "orientation": orientation,
                          "partial_updates": bool(self.partial_var.get())}
        for sid, fields in self.field_vars.items():
            settings = cfg["screens"].setdefault(sid, {})
            for key, (field, var) in fields.items():
                try:
                    value = var.get()
                except tk.TclError:  # e.g. invalid number typed
                    value = settings.get(key, field.default)
                if field.kind == "choice":
                    value = choice_value(field, value)
                settings[key] = value.strip() if isinstance(value, str) else value
        return cfg

    def _run_action(self, sid, action_id):
        """Action button of a screen page: the action must see what is typed in the page, even if the user
        did not click Apply first (e.g. the Spotify Client ID before "Connect account")."""
        saved = self.engine.get_config()["screens"].get(sid, {})
        if self._read_vars()["screens"].get(sid, {}) != saved:
            self.apply()
        self.engine.run_action(sid, action_id)

    def apply(self):
        self._set_config(self._read_vars())
        self.saved_var.set("Saved ✓")
        self.root.after(2500, lambda: self.saved_var.set(""))

    def _set_config(self, cfg):
        self.engine.apply(cfg)
        self.updates.enabled = bool(cfg.get("check_updates", True))
        self.hotkeys.set_enabled(bool(cfg.get("hotkeys")))
        self._configure_remote(cfg)
        try:
            hub_config.save(cfg)
        except OSError as e:
            logger.error(f"Cannot save {hub_config.HUB_CONFIG_FILE}: {e}")
        if self.tray:
            self.tray.update_menu()

    # ------------------------------------------------------------ periodic refresh
    def _tick(self):
        while not self.actions.empty():
            self.actions.get()()
        img = self.engine.preview
        if img is not None and img is not self.preview_src:
            self.preview_src = img
            thumb = img.copy()
            thumb.thumbnail(PREVIEW_MAX, Image.LANCZOS)
            self.preview_photo = ImageTk.PhotoImage(thumb)
            self.preview_label.configure(image=self.preview_photo)
        self.status_var.set(self.engine.status_text())
        for sid, var in self.screen_status.items():
            var.set(self.screens[sid].status_line())
        self.update_status_var.set(self.updates.status)
        if hotkeys.supported():
            taken = self.hotkeys.failed if self.hotkeys.thread else []
            self.hotkeys_status.set("In use by another program: " + "; ".join(taken) if taken else "")
        self.remote_status.set(self.remote.error or self.remote.address())
        while not notify.pending.empty():  # notices from the screens: shown by the tray icon
            title, message = notify.pending.get()
            if self.tray:
                try:
                    self.tray.notify(message, title)
                except Exception:  # not every system can show them
                    pass
        if self.updates.available != self.update_shown:
            self.update_shown = self.updates.available
            if self.update_shown:
                self.update_var.set(f"Version {self.update_shown} is available")
                self.update_bar.grid()
            else:
                self.update_bar.grid_remove()
            if self.tray:
                self.tray.update_menu()
        self.root.after(300, self._tick)

    # ------------------------------------------------------------ tray icon
    def _create_tray(self):
        if pystray is None:
            return None

        def run(fn):  # tray callbacks run in the tray thread: forward them to the Tk thread
            return lambda icon, item: self.actions.put(fn)

        def is_fixed(sid):
            return lambda item: (lambda c: c["mode"] == "fixed" and c["fixed_screen"] == sid)(
                self.engine.get_config())

        def is_mode(mode):
            return lambda item: self.engine.get_config()["mode"] == mode

        items = [pystray.MenuItem("Open Screen Hub", run(self.show), default=True), pystray.Menu.SEPARATOR]
        for sid, screen in self.screens.items():
            items.append(pystray.MenuItem(screen.name, run(lambda s=sid: self._set_mode("fixed", s)),
                                          checked=is_fixed(sid), radio=True))
        items += [pystray.MenuItem("Automatic rotation", run(lambda: self._set_mode("rotate")),
                                   checked=is_mode("rotate"), radio=True),
                  pystray.Menu.SEPARATOR]
        for sid, screen in self.screens.items():
            if screen.actions:
                sub = [pystray.MenuItem(label, run(lambda s=sid, a=aid: self.engine.run_action(s, a)))
                       for aid, label in screen.actions]
                items.append(pystray.MenuItem(screen.name, pystray.Menu(*sub)))
        items += [pystray.Menu.SEPARATOR,
                  pystray.MenuItem(lambda item: f"Download version {self.updates.available}", run(self.open_download),
                                   visible=lambda item: self.updates.available is not None),
                  pystray.MenuItem("Next screen", run(self.engine.next_screen)),
                  pystray.MenuItem("Reconnect display", run(self.engine.reconnect)),
                  pystray.MenuItem("Quit", run(self.quit))]
        try:
            icon = pystray.Icon("screen-hub", Image.open(ICON_PATH), "Screen Hub", menu=pystray.Menu(*items))
            if platform.system() == "Darwin":
                return None  # pystray needs the main thread on macOS, which Tk already uses
            icon.run_detached()
            return icon
        except Exception as e:
            logger.warning(f"Tray icon not available: {e}")
            return None

    # ------------------------------------------------------------ window actions
    def show(self):
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()

    def hide(self):
        self.root.withdraw()

    def quit(self):
        self.root.withdraw()
        if self.tray:
            self.tray.visible = False
            self.tray.stop()
        self.remote.stop()
        self.engine.stop()
        self.root.destroy()

    def run(self):
        self.root.mainloop()
