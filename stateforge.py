"""
stateforge.py

StateForge — Hearts of Iron IV modding tool.

Startup flow:
  1. Basic splash screen (SplashScreen from loading_screen.py)
  2. Setup screen — select game folder + mod folder, then INITIATE EDITOR
  3. Loading screen (geo map build) → EditorWindow

Console-suppression: if launched with python.exe (which attaches a console
window on Windows), we silently re-launch with pythonw.exe.

Background map: place a file named  menu_bg.png  (or .jpg / .jpeg)
inside the  assets/  sub-folder next to stateforge.py.  The setup screen
will display it as a full-window background map behind the floating UI
panels, giving the same look as HOI4's main menu.
"""

import datetime
import os
import sys
import subprocess
import traceback
import threading
import time as _time
import tkinter as tk
from tkinter import filedialog
from pathlib import Path
import json


# ---------------------------------------------------------------------------
# Console suppression (Windows only)
# ---------------------------------------------------------------------------
def _relaunch_without_console_if_needed():
    if sys.platform != "win32":
        return
    if os.environ.get("STATEFORGE_NO_RELAUNCH") == "1":
        return
    if sys.executable.lower().endswith("pythonw.exe"):
        return
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    if not pythonw.exists():
        return
    env = os.environ.copy()
    env["STATEFORGE_NO_RELAUNCH"] = "1"
    try:
        creationflags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NO_WINDOW
        subprocess.Popen(
            [str(pythonw), str(Path(__file__).resolve())] + sys.argv[1:],
            env=env, creationflags=creationflags, close_fds=True,
        )
    except OSError:
        return
    sys.exit(0)


_relaunch_without_console_if_needed()

from mod_writer import validate_mod_setup, scaffold_mod_structure, ModWriter
from editor_window import open_editor
from ui_theme import (
    PALETTE, font, FancyButton, apply_window_chrome, bring_to_front,
    log_exception, ERROR_LOG_FILE, style_stateforge_ttk, load_logo_photo, asset_path,
    HelpBox, add_tooltip,
)
from geo_map_builder import get_or_build_geo_map_data, GeoBuildError
from loading_screen import LoadingScreen
from patch_checker import run_patch_check
from mod_backup_manager import create_snapshot, list_snapshots, snapshot_dir, open_folder_in_file_manager
from mod_guard import register_game_root, register_mod_root
from updater import open_update_dialog, auto_check_for_updates
from version import APP_VERSION
import dialogs

APP_NAME = "StateForge"
APP_DIR  = (Path(sys.executable).resolve().parent
            if getattr(sys, "frozen", False) else Path(__file__).resolve().parent)
CONFIG_FILE = APP_DIR / "stateforge_config.json"

# ── Local HOI4 palette constants ───────────────────────────────────────────────
_VOID        = PALETTE.bg_void
_PANEL       = PALETTE.sidebar
_PANEL_DARK  = PALETTE.topbar
_PARCH       = PALETTE.paper
_PARCH_ALT   = PALETTE.paper_alt
_ACCENT      = PALETTE.accent
_ACCENT_DIM  = PALETTE.accent_dim
_ACCENT_GLOW = PALETTE.accent_glow
_GRID        = PALETTE.bg_panel_alt
_TEXT_LIGHT  = PALETTE.text_primary
_TEXT_DIM    = PALETTE.text_dim
_TEXT_DARK   = PALETTE.text_on_light

_SIDEBAR_W   = 286          # sidebar panel width (pixels)
_TOPBAR_H    = 38           # top status bar height (pixels)


# ── Official logo panel (sidebar) ─────────────────────────────────────────────

class _LogoCanvas(tk.Canvas):
    """Sidebar brand panel using assets/logo.transparent.png."""

    def __init__(self, parent: tk.Widget, width: int, height: int, bg_image_getter=None):
        super().__init__(parent, width=width, height=height,
                         bg=_PANEL, highlightthickness=0)
        self._aw = width
        self._ah = height
        self._bg_image_getter = bg_image_getter
        self._panel_bg_photo = None
        self._photo = None
        self.bind("<Configure>", self._on_resize)

    def start(self):
        self._draw()
        return self

    def stop(self):
        pass

    def _on_resize(self, event):
        self._aw = max(1, event.width)
        self._ah = max(1, event.height)
        self._draw()

    def _draw(self):
        self.delete("all")
        W, H = self._aw, self._ah
        raw_bg = self._bg_image_getter() if self._bg_image_getter else None
        if raw_bg is not None:
            try:
                from PIL import Image, ImageTk

                img = raw_bg.copy().resize((W, H), Image.LANCZOS).convert("RGBA")
                tint = Image.new("RGBA", img.size, (28, 30, 20, 142))
                img = Image.alpha_composite(img, tint).convert("RGB")
                self._panel_bg_photo = ImageTk.PhotoImage(img, master=self)
                self.create_image(0, 0, image=self._panel_bg_photo, anchor="nw")
            except Exception:
                self.create_rectangle(0, 0, W, H, fill=_PANEL, outline="")
        else:
            self.create_rectangle(0, 0, W, H, fill=_PANEL, outline="")

        m = 14
        self.create_rectangle(m, m, W - m, H - m, outline=_ACCENT_DIM, width=1)
        self.create_rectangle(m + 4, m + 4, W - m - 4, H - m - 4, outline=_GRID, width=1)
        sq = 5
        for cx2, cy2 in [(m, m), (W - m, m), (m, H - m), (W - m, H - m)]:
            self.create_rectangle(cx2 - sq, cy2 - sq, cx2 + sq, cy2 + sq,
                                  fill=_ACCENT_DIM, outline=_GRID, width=1)

        self._photo = load_logo_photo(W - 34, H - 34, master=self)
        if self._photo is not None:
            self.create_image(W // 2, H // 2, image=self._photo, anchor="center")
        else:
            self.create_text(W // 2, H // 2, text="LOGO MISSING",
                             fill=PALETTE.accent_warn, font=font(10, "bold"))


# ── HOI4-style step card ───────────────────────────────────────────────────────

class _StepCard(tk.Frame):
    """HOI4-style panel card with text status badge.

    Layout (from top to bottom):
      ┌─ 1px gold border ─────────────────────────────────┐
      │  dark header: [GOLD BADGE] TITLE    ✓ Valid       │
      ├─ 1px gold separator ─────────────────────────────┤
      │  parchment body  (._content — callers add here)  │
      └───────────────────────────────────────────────────┘
    """

    def __init__(self, parent: tk.Widget, number: str, label: str, **kwargs):
        super().__init__(parent, bg=PALETTE.shadow, padx=2, pady=2, **kwargs)

        wrap = tk.Frame(self, bg=PALETTE.border, padx=1, pady=1)
        wrap.pack(fill="both", expand=True)

        inner = tk.Frame(wrap, bg=_PARCH)
        inner.pack(fill="both", expand=True)

        header = tk.Frame(inner, bg=_PARCH, padx=14, pady=12)
        header.pack(fill="x")

        badge_outer = tk.Frame(header, bg=PALETTE.border_bright, padx=1, pady=1)
        badge_outer.pack(side="left", padx=(0, 12))
        badge = tk.Frame(badge_outer, bg=_PANEL, padx=9, pady=5)
        badge.pack()
        tk.Label(badge, text=number, bg=_PANEL, fg=PALETTE.text_primary,
                 font=("Segoe UI", 10, "bold")).pack()

        tk.Label(header, text=label.upper(), bg=_PARCH, fg=_TEXT_DARK,
                 font=("Segoe UI", 10, "bold")).pack(side="left")

        self._status_frame = tk.Frame(header, bg=_PARCH)
        self._status_frame.pack(side="right", padx=(0, 4))
        self._status_icon = tk.Label(self._status_frame, text="", bg=_PARCH,
                                     fg=_TEXT_DIM, font=("Segoe UI", 12, "bold"))
        self._status_icon.pack(side="left", padx=(0, 5))
        self._status_label = tk.Label(self._status_frame, text="", bg=_PARCH,
                                      fg=_TEXT_DIM, font=("Segoe UI", 9, "bold"))
        self._status_label.pack(side="left")

        tk.Frame(inner, bg=PALETTE.paper_dark, height=1).pack(fill="x")

        self._content = tk.Frame(inner, bg=_PARCH, padx=14, pady=12)
        self._content.pack(fill="both", expand=True)

    def set_status(self, state: str, text: str = ""):
        """state: 'ok' | 'warn' | 'error' | 'none'"""
        icons = {"ok": "✓", "warn": "⚠", "error": "✗", "none": ""}
        colors = {
            "ok":    PALETTE.accent_good,
            "warn":  PALETTE.accent_warn,
            "error": PALETTE.accent_danger,
            "none":  _TEXT_DIM,
        }
        labels = {"ok": text or "Valid", "warn": text or "Warning", "error": text or "Error", "none": ""}
        c = colors.get(state, _TEXT_DIM)
        self._status_icon.config(text=icons.get(state, ""), fg=c)
        self._status_label.config(text=labels.get(state, ""), fg=c)


# ── HOI4-style path display widget ────────────────────────────────────────────

class _PathBox(tk.Frame):
    """Path display with folder icon and gold left accent bar on parchment."""

    def __init__(self, parent: tk.Widget, textvariable: tk.StringVar, **kwargs):
        super().__init__(parent, bg=PALETTE.border, highlightthickness=0, **kwargs)
        inner = tk.Frame(self, bg=_PARCH_ALT)
        inner.pack(fill="x", padx=1, pady=1)
        tk.Frame(inner, bg=PALETTE.paper_dark, width=3).pack(side="left", fill="y")
        tk.Label(inner, text="📁", bg=_PARCH_ALT, fg=_TEXT_DIM,
                 font=("Segoe UI", 12), padx=6).pack(side="left")
        tk.Label(inner, textvariable=textvariable, bg=_PARCH_ALT,
                 fg=_TEXT_DARK, font=("Segoe UI", 9), anchor="w",
                 justify="left", wraplength=560, padx=4, pady=7).pack(side="left", fill="x", expand=True)


# ── main setup screen ─────────────────────────────────────────────────────────

class StateForgeApp:
    def __init__(self, root: tk.Tk):
        self.root = root
        apply_window_chrome(self.root, f"{APP_NAME} {APP_VERSION} — SETUP")
        style_stateforge_ttk(self.root)
        self.root.configure(cursor="left_ptr", bg=_VOID)
        self.root.geometry("1280x760")
        self.root.minsize(1000, 640)

        self.game_folder_path = tk.StringVar(value="No HOI4 game folder selected yet.")
        self.mod_folder_path  = tk.StringVar(value="No mod folder selected yet.")
        self.game_folder_valid = False
        self.mod_folder_ready  = False
        self.mod_backup_ready = False
        self.active_editor     = None

        # Background image state
        self._raw_bg_img = None      # PIL.Image object (kept for resizing)
        self._bg_photo   = None      # current tk.PhotoImage
        self._bg_img_id  = None      # canvas item id for background image

        # Canvas and panel ids (used for resize handling)
        self._cv:           tk.Canvas | None = None
        self._tf_id:        int | None = None  # topbar window item
        self._gold_id:      int | None = None  # gold accent line item
        self._sf_id:        int | None = None  # sidebar window item
        self._div_id:       int | None = None  # divider window item
        self._content_id:   int | None = None  # content frame window item
        self._content_panel: tk.Canvas | None = None
        self._content_body_id: int | None = None
        self._paper_photo = None

        # UI widgets
        self._logo_canvas:   _LogoCanvas | None = None
        self._topbar_logo_photo = None
        self._time_lbl:      tk.Label | None = None
        self._game_status_dot: tk.Label | None = None
        self._mod_status_dot:  tk.Label | None = None
        self._backup_status_dot:  tk.Label | None = None
        self._game_status_lbl: tk.Label | None = None
        self._mod_status_lbl:  tk.Label | None = None
        self._backup_status_lbl:  tk.Label | None = None
        self._game_card:       _StepCard | None = None
        self._mod_card:        _StepCard | None = None
        self._backup_card:     _StepCard | None = None
        self._launch_card:     _StepCard | None = None
        self._game_msg_lbl:    tk.Label | None = None
        self._mod_msg_lbl:     tk.Label | None = None
        self._backup_msg_lbl:  tk.Label | None = None
        self._scaffold_btn:    FancyButton | None = None
        self._backup_btn:      FancyButton | None = None
        self._backup_folder_btn: FancyButton | None = None
        self._patch_btn:       FancyButton | None = None
        self._initiate_btn:    FancyButton | None = None
        self._diag_lbl:        tk.Label | None = None

        self._build_ui()
        self._load_config()
        self._revalidate()

        self.root.bind("<Return>", self._on_enter_key)

    def _on_enter_key(self, _event=None):
        if self.game_folder_valid and self.mod_folder_ready:
            self._continue()

    # ── background image ───────────────────────────────────────────────────

    def _try_load_bg(self, W: int, H: int):
        """Load map background image from assets/ folder if present."""
        for name in ("menu_bg.png", "menu_bg.jpg", "menu_bg.jpeg",
                     "background.png", "background.jpg"):
            path = asset_path(name)
            if path.exists():
                try:
                    from PIL import Image, ImageTk
                    self._raw_bg_img = Image.open(path).convert("RGB")
                    self._update_bg_img(W, H)
                    return
                except Exception:
                    self._raw_bg_img = None
                    break

    def _update_bg_img(self, W: int, H: int):
        """Resize and re-apply background image to canvas."""
        if self._raw_bg_img is None or self._cv is None:
            return
        try:
            from PIL import Image, ImageTk
            img = self._raw_bg_img.copy()
            img = img.resize((W, H), Image.LANCZOS)
            # Apply a parchment wash so the map reads as old paper under the UI.
            overlay = Image.new("RGBA", img.size, (28, 30, 20, 76))
            img = img.convert("RGBA")
            img = Image.alpha_composite(img, overlay).convert("RGB")
            self._bg_photo = ImageTk.PhotoImage(img)
            if self._bg_img_id is not None:
                self._cv.itemconfigure(self._bg_img_id, image=self._bg_photo)
                self._cv.coords(self._bg_img_id, 0, 0)
            else:
                self._bg_img_id = self._cv.create_image(
                    0, 0, anchor="nw", image=self._bg_photo, tags="bg_image"
                )
                self._cv.tag_lower("bg_image")
        except Exception:
            pass

    def _draw_bg_texture(self, W: int, H: int):
        """Draw a subtle crosshatch texture when no background image exists."""
        self._cv.delete("bg_texture")
        LINE = "#6f6346"
        # Faint grid
        for x in range(0, W, 40):
            self._cv.create_line(x, 0, x, H, fill=LINE, width=1, tags="bg_texture")
        for y in range(0, H, 40):
            self._cv.create_line(0, y, W, y, fill=LINE, width=1, tags="bg_texture")
        # Diagonal lines for old-map feel
        step = 80
        for i in range(-H // step, (W + H) // step + 2):
            ox = i * step
            self._cv.create_line(ox, 0, ox + H, H, fill=LINE, width=1, tags="bg_texture")
        self._cv.tag_lower("bg_texture")

    def _paint_content_texture(self, W: int, H: int):
        if self._content_panel is None:
            return
        self._content_panel.delete("paper_texture")
        if self._raw_bg_img is not None:
            try:
                from PIL import Image, ImageTk
                img = self._raw_bg_img.copy().resize((W, H), Image.LANCZOS).convert("RGBA")
                wash = Image.new("RGBA", img.size, (216, 199, 166, 132))
                img = Image.alpha_composite(img, wash).convert("RGB")
                self._paper_photo = ImageTk.PhotoImage(img)
                self._content_panel.create_image(
                    0, 0, anchor="nw", image=self._paper_photo, tags="paper_texture"
                )
                self._content_panel.tag_lower("paper_texture")
                return
            except Exception:
                self._paper_photo = None
        self._content_panel.create_rectangle(
            0, 0, W, H, fill=_PARCH, outline="", tags="paper_texture"
        )
        for x in range(0, W, 64):
            self._content_panel.create_line(
                x, 0, x + H, H, fill=PALETTE.paper_dark, width=1, tags="paper_texture"
            )
        self._content_panel.tag_lower("paper_texture")

    # ── main canvas layout ─────────────────────────────────────────────────

    def _build_ui(self):
        W0, H0 = 1280, 760

        # ── Master canvas fills entire root window ─────────────────
        self._cv = tk.Canvas(self.root, bg=_VOID, highlightthickness=0)
        self._cv.pack(fill="both", expand=True)
        self._cv.bind("<Configure>", self._on_cv_resize)

        # Load / draw background
        self._try_load_bg(W0, H0)
        if self._raw_bg_img is None:
            self._draw_bg_texture(W0, H0)

        # ── TOP STATUS BAR (32px) ──────────────────────────────────
        self._tf = tk.Frame(self._cv, bg=_PANEL_DARK)
        self._tf_id = self._cv.create_window(
            0, 0, anchor="nw", window=self._tf, width=W0, height=_TOPBAR_H
        )
        self._build_topbar()

        # Gold accent line under topbar (2px)
        _gold_f = tk.Frame(self._cv, bg=_ACCENT)
        self._gold_id = self._cv.create_window(
            0, _TOPBAR_H, anchor="nw", window=_gold_f, width=W0, height=2
        )

        Y0 = _TOPBAR_H + 2  # content starts here

        # ── LEFT SIDEBAR (fixed width) ─────────────────────────────
        self._sf = tk.Frame(self._cv, bg=_PANEL)
        self._sf_id = self._cv.create_window(
            0, Y0, anchor="nw", window=self._sf,
            width=_SIDEBAR_W, height=H0 - Y0
        )
        self._build_sidebar()

        # 1px divider line
        _div_f = tk.Frame(self._cv, bg=_ACCENT_DIM)
        self._div_id = self._cv.create_window(
            _SIDEBAR_W, Y0, anchor="nw", window=_div_f,
            width=1, height=H0 - Y0
        )

        # ── RIGHT CONTENT AREA ─────────────────────────────────────
        content_x = _SIDEBAR_W + 1
        content_w = W0 - content_x
        self._content_panel = tk.Canvas(self._cv, bg=_PARCH, highlightthickness=0)
        self._content_id = self._cv.create_window(
            content_x, Y0, anchor="nw", window=self._content_panel,
            width=content_w, height=H0 - Y0
        )
        self._paint_content_texture(content_w, H0 - Y0)
        self._content_f = tk.Frame(self._content_panel, bg=_PARCH)
        self._content_body_id = self._content_panel.create_window(
            22, 18, anchor="nw", window=self._content_f, width=content_w - 44
        )
        self._build_content()

    def _on_cv_resize(self, event):
        """Update canvas window sizes when root window is resized."""
        W, H = event.width, event.height
        if W < 200 or H < 200:
            return
        Y0 = _TOPBAR_H + 2

        # Background
        if self._raw_bg_img is not None:
            self._update_bg_img(W, H)
        else:
            self._draw_bg_texture(W, H)

        # Update fixed-position items
        if self._tf_id is not None:
            self._cv.itemconfigure(self._tf_id, width=W)
        if self._gold_id is not None:
            self._cv.itemconfigure(self._gold_id, width=W)
        if self._sf_id is not None:
            self._cv.itemconfigure(self._sf_id, height=H - Y0)
        if self._div_id is not None:
            self._cv.itemconfigure(self._div_id, height=H - Y0)
        if self._content_id is not None:
            content_x = _SIDEBAR_W + 1
            cw = max(480, W - content_x)
            self._cv.itemconfigure(self._content_id, width=cw, height=H - Y0)
            self._paint_content_texture(cw, H - Y0)
            if self._content_panel is not None:
                self._content_panel.configure(width=cw, height=H - Y0)
            if self._content_body_id is not None and self._content_panel is not None:
                self._content_panel.itemconfigure(self._content_body_id, width=max(300, cw - 44))

    # ── top status bar ─────────────────────────────────────────────────────

    def _build_topbar(self):
        f = self._tf
        self._topbar_logo_photo = load_logo_photo(22, 22, master=f)
        if self._topbar_logo_photo is not None:
            tk.Label(f, image=self._topbar_logo_photo, bg=_PANEL_DARK,
                     padx=10).pack(side="left")
        tk.Label(f, text="StateForge", bg=_PANEL_DARK, fg=PALETTE.text_primary,
                 font=("Segoe UI", 10, "bold")).pack(side="left")
        tk.Label(f, text="//  SETUP", bg=_PANEL_DARK, fg=PALETTE.text_primary,
                 font=("Segoe UI", 9, "bold"), padx=8).pack(side="left")

        metrics = tk.Frame(f, bg=_PANEL_DARK)
        metrics.pack(side="right", padx=12)
        self._metric_labels = {}
        for key, default in [("FPS", "N/A"), ("GPU", "N/A"), ("CPU", "N/A"), ("LAT", "N/A")]:
            tk.Label(metrics, text=key, bg=_PANEL_DARK, fg=_TEXT_DIM,
                     font=("Segoe UI", 8, "bold")).pack(side="left", padx=(8, 2))
            lbl = tk.Label(metrics, text=default, bg=_PANEL_DARK, fg=_TEXT_LIGHT,
                           font=("Segoe UI", 8))
            lbl.pack(side="left")
            self._metric_labels[key] = lbl
        self._update_metrics()

    def _update_metrics(self):
        try:
            import psutil
            cpu = f"{psutil.cpu_percent(interval=0):.0f} %"
            self._metric_labels["CPU"].config(text=cpu)
        except Exception:
            pass
        try:
            self.root.after(3000, self._update_metrics)
        except tk.TclError:
            pass

    # ── left sidebar ───────────────────────────────────────────────────────

    def _build_sidebar(self):
        f = self._sf

        canvas = _LogoCanvas(f, _SIDEBAR_W, 292, bg_image_getter=lambda: self._raw_bg_img)
        canvas.pack(fill="x")
        canvas.start()
        self._logo_canvas = canvas

        tk.Frame(f, bg=_ACCENT_DIM, height=1).pack(fill="x")

        # Navigation item — SETUP
        nav = tk.Frame(f, bg=_PARCH_ALT, padx=18, pady=12)
        nav.pack(fill="x")
        nav_icon = tk.Label(nav, text="◈", bg=_PARCH_ALT, fg=_TEXT_DARK,
                            font=("Segoe UI", 17, "bold"))
        nav_icon.pack(side="left", padx=(0, 10))
        nav_text = tk.Frame(nav, bg=_PARCH_ALT)
        nav_text.pack(side="left", fill="x", expand=True)
        tk.Label(nav_text, text="SETUP", bg=_PARCH_ALT, fg=_TEXT_DARK,
                 font=("Segoe UI", 10, "bold"), anchor="w").pack(anchor="w")
        tk.Label(nav_text, text="Configure your environment", bg=_PARCH_ALT,
                 fg="#4f432d", font=("Segoe UI", 8), anchor="w").pack(anchor="w")

        tk.Frame(f, bg=_GRID, height=1).pack(fill="x")

        status = tk.Frame(f, bg=_PANEL, padx=18, pady=14)
        status.pack(fill="both", expand=True)

        hdr_row = tk.Frame(status, bg=_PANEL)
        hdr_row.pack(fill="x", pady=(0, 12))
        tk.Frame(hdr_row, bg=_ACCENT, width=3).pack(side="left", fill="y", padx=(0, 8))
        tk.Label(hdr_row, text="SYSTEM STATUS", bg=_PANEL, fg=_TEXT_DIM,
                 font=("Segoe UI", 8, "bold")).pack(side="left")

        for attr, label_text in (("_game", "HOI4 GAME"), ("_mod", "MOD FOLDER"), ("_backup", "MOD BACKUP")):
            row = tk.Frame(status, bg=_PANEL, pady=3)
            row.pack(fill="x")
            dot = tk.Label(row, text="●", bg=_PANEL, fg=_TEXT_DIM,
                           font=("Segoe UI", 11))
            dot.pack(side="left", padx=(0, 6))
            col = tk.Frame(row, bg=_PANEL)
            col.pack(side="left", fill="x", expand=True)
            tk.Label(col, text=label_text, bg=_PANEL, fg=_TEXT_LIGHT,
                     font=("Segoe UI", 8, "bold")).pack(anchor="w")
            lbl = tk.Label(col, text="not set", bg=_PANEL, fg=_TEXT_DIM,
                           font=("Segoe UI", 7))
            lbl.pack(anchor="w")
            status_text = tk.Label(col, text="", bg=_PANEL, fg=_TEXT_DIM,
                                   font=("Segoe UI", 7, "bold"))
            status_text.pack(anchor="w")
            setattr(self, f"{attr}_status_dot", dot)
            setattr(self, f"{attr}_status_lbl", lbl)

        tk.Frame(status, bg=_GRID, height=1).pack(fill="x", pady=(14, 10))

        tk.Label(status, text="© StateForge  —  Write mods, not bugs.",
                 bg=_PANEL, fg=_TEXT_DIM, font=("Segoe UI", 7),
                 justify="left", anchor="w").pack(fill="x")

    # ── right content area ─────────────────────────────────────────────────

    def _build_content(self):
        f = self._content_f

        title_row = tk.Frame(f, bg=_PARCH, pady=4)
        title_row.pack(fill="x")
        tk.Label(title_row, text="★", bg=_PARCH, fg=_TEXT_DARK,
                 font=("Segoe UI", 16)).pack(side="left", padx=(2, 8))
        tk.Label(title_row, text="SETUP", bg=_PARCH, fg=_TEXT_DARK,
                 font=("Segoe UI", 19, "bold")).pack(side="left")
        tk.Frame(title_row, bg=_ACCENT_DIM, width=2, height=24).pack(
            side="left", padx=12, pady=4)
        tk.Label(title_row, text="Configure your mod environment before entering the editor.",
                 bg=_PARCH, fg=_TEXT_DARK, font=("Segoe UI", 9)).pack(
                 side="left", pady=(4, 0))
        FancyButton(title_row, text="⬇  CHECK FOR UPDATES",
                    command=self._check_for_updates,
                    bg=PALETTE.btn_olive, fg=PALETTE.btn_olive_text,
                    hover_bg=PALETTE.btn_olive_hover,
                    border_color=PALETTE.btn_olive_border,
                    height_px=32, font_size=8, min_width_px=190,
                    tooltip="Check GitHub Releases for a newer StateForge installer.").pack(side="right", padx=(8, 0))
        tk.Label(title_row, text=f"v{APP_VERSION}", bg=_PARCH, fg=_TEXT_DIM,
                 font=font(8, "bold")).pack(side="right", padx=(0, 8))
        HelpBox(
            f,
            "Setup flow",
            "Pick the HOI4 install, pick the mod folder, create one safety snapshot, then launch. StateForge writes only to the mod folder unless a dialog explicitly says otherwise.",
            bg=_PARCH,
            wraplength=740,
            compact=True,
        ).pack(fill="x", pady=(8, 0))

        # ── Step 01: Game folder ──────────────────────────────────
        self._game_card = _StepCard(f, "01", "Hearts of Iron IV – Game Folder")
        self._game_card.pack(fill="x", pady=(10, 10))

        c = self._game_card._content
        _PathBox(c, self.game_folder_path).pack(fill="x", pady=(0, 9))
        HelpBox(
            c,
            "Game folder",
            "Select the real Hearts of Iron IV installation folder, the one that contains hoi4.exe and the vanilla common, history, map, gfx, and interface folders.",
            bg=_PARCH,
            wraplength=720,
            compact=True,
        ).pack(fill="x", pady=(0, 8))
        game_action_row = tk.Frame(c, bg=_PARCH)
        game_action_row.pack(fill="x", pady=(0, 0))
        self._game_msg_lbl = tk.Label(game_action_row, text="", bg=_PARCH,
                                      fg=_TEXT_DIM, font=font(9),
                                      anchor="w", justify="left", wraplength=520)
        self._game_msg_lbl.pack(side="left", fill="x", expand=True, padx=(0, 12))
        FancyButton(game_action_row, text="📁  SELECT HOI4 GAME FOLDER",
                    command=self._select_game,
                    bg=PALETTE.btn_green, fg=PALETTE.btn_green_text,
                    hover_bg=PALETTE.btn_green_hover,
                    border_color=PALETTE.btn_green_border,
                    height_px=40, font_size=10, min_width_px=330,
                    tooltip="Browse to the HOI4 install folder that contains hoi4.exe.").pack(side="right")

        # ── Step 02: Mod folder ───────────────────────────────────
        self._mod_card = _StepCard(f, "02", "Mod Folder")
        self._mod_card.pack(fill="x", pady=(0, 10))

        c = self._mod_card._content
        _PathBox(c, self.mod_folder_path).pack(fill="x", pady=(0, 9))
        HelpBox(
            c,
            "Mod folder",
            "Select the actual mod folder StateForge should edit. If folders are missing, Scaffold creates the required HOI4 structure without deleting your work.",
            bg=_PARCH,
            wraplength=720,
            compact=True,
        ).pack(fill="x", pady=(0, 8))
        btn_row = tk.Frame(c, bg=_PARCH)
        btn_row.pack(fill="x", pady=(0, 4))
        FancyButton(btn_row, text="📁  SELECT MOD FOLDER",
                    command=self._select_mod,
                    bg=PALETTE.btn_green, fg=PALETTE.btn_green_text,
                    hover_bg=PALETTE.btn_green_hover,
                    border_color=PALETTE.btn_green_border,
                    height_px=40, font_size=10, min_width_px=200,
                    tooltip="Browse to the mod folder StateForge should write into.").pack(side="left", padx=(0, 8))
        FancyButton(btn_row, text="＋  CREATE NEW MOD",
                    command=self._create_mod,
                    bg=PALETTE.btn_green, fg=PALETTE.btn_green_text,
                    hover_bg=PALETTE.btn_green_hover,
                    border_color=PALETTE.btn_green_border,
                    height_px=40, font_size=10, min_width_px=190,
                    tooltip="Create a fresh HOI4 mod folder and descriptor.").pack(side="left")
        self._mod_msg_lbl = tk.Label(c, text="", bg=_PARCH,
                                     fg=_TEXT_DIM, font=font(9),
                                     anchor="w", justify="left", wraplength=600)
        self._mod_msg_lbl.pack(fill="x", pady=(4, 0))
        self._scaffold_btn = FancyButton(c,
                                         text="⚙  SCAFFOLD MISSING FOLDERS INTO MOD",
                                         command=self._scaffold,
                                         bg=PALETTE.btn_olive, fg=PALETTE.btn_olive_text,
                                         hover_bg=PALETTE.btn_olive_hover,
                                         border_color=PALETTE.btn_olive_border,
                                         height_px=38, font_size=9,
                                         tooltip="Create missing required mod folders without deleting existing files.")
        self._scaffold_btn.pack(fill="x", pady=(6, 0))
        self._scaffold_btn.set_enabled(False)

        # ── Step 03: Backup + launch ──────────────────────────────
        self._launch_card = _StepCard(f, "03", "Backup & Launch Editor")
        self._launch_card.pack(fill="x", pady=(0, 0))

        c = self._launch_card._content
        HelpBox(
            c,
            "Safety gate",
            "The first launch requires a mod snapshot. Snapshots live inside .stateforge_snapshots and let you restore the mod if a generated file is not what you wanted.",
            bg=_PARCH,
            wraplength=720,
            compact=True,
        ).pack(fill="x", pady=(0, 8))
        self._backup_msg_lbl = tk.Label(c, text="", bg=_PARCH,
                                        fg=_TEXT_DIM, font=font(9),
                                        anchor="w", justify="left", wraplength=760)
        self._backup_msg_lbl.pack(fill="x", pady=(0, 5))
        backup_btn_row = tk.Frame(c, bg=_PARCH)
        backup_btn_row.pack(fill="x", pady=(0, 7))
        self._backup_btn = FancyButton(
            backup_btn_row, text="▣  CREATE MOD SAFETY SNAPSHOT",
            command=self._create_required_mod_backup,
            bg=PALETTE.btn_green, fg=PALETTE.btn_green_text,
            hover_bg=PALETTE.btn_green_hover,
            border_color=PALETTE.btn_green_border,
            height_px=36, font_size=10, min_width_px=240,
            tooltip="Create a timestamped backup of the current mod folder before editing.",
        )
        self._backup_btn.pack(side="left", fill="x", expand=True, padx=(0, 8))
        self._backup_folder_btn = FancyButton(
            backup_btn_row, text="📁  OPEN BACKUP FOLDER",
            command=self._open_mod_backup_folder,
            bg=PALETTE.btn_olive, fg=PALETTE.btn_olive_text,
            hover_bg=PALETTE.btn_olive_hover,
            border_color=PALETTE.btn_olive_border,
            height_px=36, font_size=9, min_width_px=210,
            tooltip="Open the folder where mod safety snapshots are stored.",
        )
        self._backup_folder_btn.pack(side="left")

        launch_btn_row = tk.Frame(c, bg=_PARCH)
        launch_btn_row.pack(fill="x")
        self._patch_btn = FancyButton(launch_btn_row, text="✦  CHECK / FIX PATCHES",
                                      command=self._check_patches,
                                      bg=PALETTE.btn_olive, fg=PALETTE.btn_olive_text,
                                      hover_bg=PALETTE.btn_olive_hover,
                                      border_color=PALETTE.btn_olive_border,
                                      height_px=42, font_size=9, min_width_px=250,
                                      tooltip="Run StateForge patch checks before opening the editor.")
        self._patch_btn.pack(side="left", fill="x", expand=True, padx=(0, 8))
        self._patch_btn.set_enabled(False)

        self._initiate_btn = FancyButton(launch_btn_row, text="▶▶  INITIATE EDITOR",
                                          command=self._continue,
                                          bg=PALETTE.btn_dark_green,
                                          fg=PALETTE.btn_dark_green_text,
                                          hover_bg=PALETTE.btn_dark_green_hover,
                                          border_color=PALETTE.btn_dark_green_border,
                                          height_px=42, font_size=12, min_width_px=360,
                                          tooltip="Open the full editor once setup, validation, and backup are ready.")
        self._initiate_btn.pack(side="left", fill="x", expand=True)
        self._initiate_btn.set_enabled(False)

        self._diag_lbl = tk.Label(c, text="", bg=_PARCH,
                                   fg=_TEXT_DIM, font=("Segoe UI", 9),
                                   anchor="w", justify="left", wraplength=600)
        self._diag_lbl.pack(fill="x", pady=(6, 0))
        add_tooltip(self._diag_lbl, "Shows the exact setup requirement that is still blocking launch.")

    # ── folder selection ────────────────────────────────────────────────────

    def _select_game(self):
        folder = filedialog.askdirectory(title="Select your Hearts of Iron IV game folder")
        if folder:
            self.game_folder_path.set(str(Path(folder)))
            self._save_config()
            self._revalidate()

    def _select_mod(self):
        folder = filedialog.askdirectory(title="Select your HOI4 mod folder")
        if folder:
            self.mod_folder_path.set(str(Path(folder)))
            self._save_config()
            self._revalidate()

    def _create_mod(self):
        parent_folder = filedialog.askdirectory(
            title="Select where to create your new mod folder"
        )
        if not parent_folder:
            return
        name = dialogs.ask_string(
            self.root, "New Mod Name",
            "Enter a name for the new mod folder\n(e.g. 'MyMod' — no spaces recommended):",
        )
        if not name:
            return
        new_path = Path(parent_folder) / name
        try:
            new_path.mkdir(parents=True, exist_ok=False)
        except FileExistsError:
            dialogs.show_warning(self.root, "Folder Exists",
                                  f"'{name}' already exists there — selecting it instead.")
        except OSError as exc:
            dialogs.show_error(self.root, "Could Not Create Folder", str(exc))
            return
        self.mod_folder_path.set(str(new_path))
        self._save_config()
        self._revalidate()

    def _scaffold(self):
        mod_str = self.mod_folder_path.get()
        if mod_str.startswith("No mod"):
            return
        mod_name_default = Path(mod_str).name
        try:
            actions = scaffold_mod_structure(mod_str, mod_name=mod_name_default)
        except OSError as exc:
            dialogs.show_error(self.root, "Scaffold Failed", str(exc))
            return
        if actions:
            dialogs.show_success(self.root, "Mod Scaffolded",
                                  "Folder structure created successfully.",
                                  detail="Created:\n" + "\n".join(actions))
        else:
            dialogs.show_info(self.root, "Already Complete",
                               "This mod folder already has everything StateForge needs.")
        self._revalidate()

    def _check_for_updates(self):
        try:
            open_update_dialog(self.root)
        except Exception as exc:
            log_exception("Opening updater", exc)
            dialogs.show_error(
                self.root,
                "Updater Failed",
                f"{type(exc).__name__}: {exc}",
                detail=f"Full details logged to:\n{ERROR_LOG_FILE.name}",
            )

    # ── mod backup gate ────────────────────────────────────────────────────

    def _selected_mod_path(self) -> Path | None:
        mod_str = self.mod_folder_path.get()
        if mod_str.startswith("No mod"):
            return None
        return Path(mod_str)

    def _latest_mod_snapshot(self) -> Path | None:
        mod_path = self._selected_mod_path()
        if mod_path is None or not mod_path.exists():
            return None
        snapshots = list_snapshots(mod_path)
        return snapshots[0] if snapshots else None

    def _backup_status_text(self) -> tuple[bool, str]:
        mod_path = self._selected_mod_path()
        if mod_path is None:
            return False, "Select a mod folder first."
        if not mod_path.exists():
            return False, "Selected mod folder does not exist."
        snapshot = self._latest_mod_snapshot()
        if snapshot:
            try:
                stamp = datetime.datetime.fromtimestamp(snapshot.stat().st_mtime).strftime("%Y-%m-%d %H:%M")
            except OSError:
                stamp = "unknown date"
            return True, f"✓ Mod safety snapshot verified: {snapshot.name} ({stamp})."
        return False, "⚠ Required before launch: create a safety snapshot of the selected mod folder."

    def _create_required_mod_backup(self):
        mod_path = self._selected_mod_path()
        if mod_path is None or not mod_path.exists():
            dialogs.show_warning(self.root, "Mod Folder Required",
                                  "Select a valid mod folder before creating the required safety snapshot.")
            return

        proceed = dialogs.show_yesno(
            self.root,
            "Create Mod Safety Snapshot?",
            "Create the required ZIP snapshot of the selected mod folder now?",
            detail=(
                f"Source:\n{mod_path}\n\n"
                f"Snapshot folder:\n{snapshot_dir(mod_path)}\n\n"
                "StateForge edits the mod folder, not the base HOI4 install. "
                "This snapshot protects your current mod files before the editor opens."
            ),
            yes_label="CREATE SNAPSHOT",
            no_label="CANCEL",
        )
        if not proceed:
            return

        def work(progress_cb):
            return create_snapshot(mod_path, "required_before_launch", progress=progress_cb)

        result = LoadingScreen.run_blocking(
            self.root,
            "STATEFORGE // MOD SNAPSHOT",
            work,
            hint="Creating a ZIP safety snapshot of the selected mod folder. Launch stays locked until this completes.",
            cancellable=True,
        )
        if result.cancelled:
            self._diag_lbl.config(text="Mod snapshot cancelled. Launch remains locked.")
            self._revalidate()
            return
        if result.error:
            log_exception("Creating required mod snapshot", result.error, result.traceback_text)
            dialogs.show_error(
                self.root,
                "Mod Snapshot Failed",
                f"{type(result.error).__name__}: {result.error}",
                detail=f"Full details logged to:\n{ERROR_LOG_FILE.name}",
            )
            self._diag_lbl.config(text="Mod snapshot failed. Launch remains locked.")
            self._revalidate()
            return

        snapshot_path = Path(result.result)
        self._save_config()
        dialogs.show_success(
            self.root,
            "Mod Snapshot Complete",
            "The required mod safety snapshot has been created.",
            detail=str(snapshot_path),
        )
        self._revalidate()

    def _open_mod_backup_folder(self):
        mod_path = self._selected_mod_path()
        if mod_path is None or not mod_path.exists():
            dialogs.show_warning(self.root, "No Mod Folder",
                                  "Select a mod folder before opening the backup folder.")
            return
        try:
            open_folder_in_file_manager(snapshot_dir(mod_path))
        except Exception as exc:  # noqa: BLE001
            dialogs.show_error(self.root, "Could Not Open Backup Folder", str(exc))

    # ── validation ──────────────────────────────────────────────────────────

    def _check_game_folder(self, p: Path) -> tuple[bool, str]:
        if not p.exists():
            return False, "✗ Folder does not exist."
        missing = [n for n, sub in [("hoi4.exe", ""), ("common/", "common"),
                                     ("history/", "history"), ("map/", "map")]
                   if not (p / sub if sub else p / n).exists()]
        if not missing:
            return True, "✓ Valid HOI4 installation detected."
        if len(missing) >= 3:
            return False, (f"✗ Not a HOI4 folder — missing: {', '.join(missing)}. "
                           "Navigate to your …\\steamapps\\common\\Hearts of Iron IV folder.")
        return True, f"⚠ Some items missing ({', '.join(missing)}) but can proceed."

    def _check_mod_folder(self, p: Path) -> tuple[bool, str, bool]:
        if not p.exists():
            return False, "✗ Folder does not exist.", False
        game_str = self.game_folder_path.get()
        if game_str.startswith("No HOI4"):
            return False, "Select a HOI4 game folder first.", False
        try:
            issues = validate_mod_setup(game_str, str(p))
        except OSError as exc:
            return False, f"✗ Could not read folder: {exc}", False
        broken         = [i for i in issues if i.severity == "missing_everywhere"]
        missing_in_mod = [i for i in issues if i.severity == "missing_in_mod"]
        if broken:
            return False, f"✗ Game folder missing: {', '.join(i.relative_dir for i in broken)}.", False
        if missing_in_mod:
            names = ", ".join(i.relative_dir for i in missing_in_mod)
            return True, (f"⚠ Mod folder missing: {names}. "
                          "Click SCAFFOLD to create the required structure."), True
        return True, "✓ Mod folder is ready.", False

    def _revalidate(self):
        game_str = self.game_folder_path.get()
        mod_str  = self.mod_folder_path.get()

        # Hard-lock: the moment a real game folder is known, register it as
        # protected so no editor can ever write into the core game install.
        if not game_str.startswith("No HOI4"):
            register_game_root(game_str)
        if not mod_str.startswith("No mod"):
            register_mod_root(mod_str)

        # Two color sets: one for parchment content (dark, readable on light bg)
        #                 one for dark sidebar dots (bright, readable on dark bg)
        _MSG = {
            "ok":    PALETTE.accent_good,
            "warn":  "#7b5525",
            "error": PALETTE.accent_danger,
        }
        _DOT = {
            "ok":    PALETTE.accent_good_bright,
            "warn":  PALETTE.accent_warn,
            "error": PALETTE.accent_danger_bright,
        }

        # ── Game folder ────────────────────────────────────────────
        if game_str.startswith("No HOI4"):
            self.game_folder_valid = False
            self._game_card.set_status("none")
            self._game_msg_lbl.config(text="")
            self._game_status_dot.config(fg=_TEXT_DIM)
            self._game_status_lbl.config(text="not set", fg=_TEXT_DIM)
        else:
            valid, msg = self._check_game_folder(Path(game_str))
            self.game_folder_valid = valid
            state = "ok" if msg.startswith("✓") else ("warn" if msg.startswith("⚠") else "error")
            self._game_card.set_status(state, "Valid" if valid else "Error")
            self._game_msg_lbl.config(text=msg, fg=_MSG.get(state, _TEXT_DIM))
            self._game_status_dot.config(fg=_DOT.get(state, _TEXT_DIM))
            self._game_status_lbl.config(
                text="Ready" if valid else "Error",
                fg=_DOT.get(state, _TEXT_DIM),
            )

        # ── Mod folder ─────────────────────────────────────────────
        if mod_str.startswith("No mod"):
            self.mod_folder_ready = False
            self._mod_card.set_status("none")
            self._mod_msg_lbl.config(text="")
            self._scaffold_btn.set_enabled(False)
            self._mod_status_dot.config(fg=_TEXT_DIM)
            self._mod_status_lbl.config(text="not set", fg=_TEXT_DIM)
        else:
            ready, msg, needs_scaffold = self._check_mod_folder(Path(mod_str))
            self.mod_folder_ready = ready
            state = "ok" if msg.startswith("✓") else ("warn" if msg.startswith("⚠") else "error")
            self._mod_card.set_status(state, "Valid" if ready else "Warning" if state == "warn" else "Error")
            self._mod_msg_lbl.config(text=msg, fg=_MSG.get(state, _TEXT_DIM))
            self._scaffold_btn.set_enabled(needs_scaffold)
            self._mod_status_dot.config(fg=_DOT.get(state, _TEXT_DIM))
            self._mod_status_lbl.config(
                text="Ready" if ready else "Error",
                fg=_DOT.get(state, _TEXT_DIM),
            )

        # ── Required mod backup ───────────────────────────────────
        self.mod_backup_ready, backup_msg = self._backup_status_text()
        mod_path = self._selected_mod_path()
        mod_path_exists = mod_path is not None and mod_path.exists()
        if not mod_path_exists:
            self._backup_msg_lbl.config(text=backup_msg, fg=_TEXT_DIM)
            self._backup_status_dot.config(fg=_TEXT_DIM)
            self._backup_status_lbl.config(text="not set", fg=_TEXT_DIM)
            self._backup_btn.set_text("▣  CREATE MOD SAFETY SNAPSHOT")
            self._backup_btn.set_enabled(False)
            self._backup_folder_btn.set_enabled(False)
        elif self.mod_backup_ready:
            self._backup_msg_lbl.config(text=backup_msg, fg=PALETTE.accent_good)
            self._backup_status_dot.config(fg=_DOT["ok"])
            self._backup_status_lbl.config(text="Ready", fg=_DOT["ok"])
            self._backup_btn.set_text("▣  CREATE NEW MOD SNAPSHOT")
            self._backup_btn.set_enabled(True)
            self._backup_folder_btn.set_enabled(True)
        else:
            self._backup_msg_lbl.config(text=backup_msg, fg=_MSG["warn"])
            self._backup_status_dot.config(fg=_DOT["warn"])
            self._backup_status_lbl.config(text="Required", fg=_DOT["warn"])
            self._backup_btn.set_text("▣  CREATE MOD SAFETY SNAPSHOT")
            self._backup_btn.set_enabled(True)
            self._backup_folder_btn.set_enabled(True)

        can_go = self.game_folder_valid and self.mod_folder_ready and self.mod_backup_ready
        self._patch_btn.set_enabled(can_go)
        self._initiate_btn.set_enabled(can_go)
        if can_go:
            self._launch_card.set_status("ok", "Ready")
        elif self.game_folder_valid and self.mod_folder_ready and not self.mod_backup_ready:
            self._launch_card.set_status("warn", "Backup Required")
        else:
            self._launch_card.set_status("none", "")

        if can_go:
            self._diag_lbl.config(
                text="▶  Folders and mod snapshot validated — press INITIATE EDITOR (or Enter) to begin.",
                fg=PALETTE.accent_good,
            )
        elif self.game_folder_valid and self.mod_folder_ready and not self.mod_backup_ready:
            self._diag_lbl.config(
                text="Mod safety snapshot required before opening the editor.",
                fg=PALETTE.accent_warn,
            )
        else:
            self._diag_lbl.config(text="")

    # ── editor launch ───────────────────────────────────────────────────────

    def _check_patches(self):
        game_path = self.game_folder_path.get()
        mod_path  = self.mod_folder_path.get()
        if not (self.game_folder_valid and self.mod_folder_ready and self.mod_backup_ready):
            dialogs.show_warning(self.root, "Not Ready",
                                  "Select valid game and mod folders, then create the required mod safety snapshot before running the patch checker.")
            return
        proceed = dialogs.show_yesno(
            self.root, "Check / Fix Patches",
            "Scan the selected mod and launcher descriptors for known StateForge and HOI4 script issues?",
            detail=(
                "This is backup-first and conservative. It reads the game folder, but writes only "
                "to the selected mod folder or nearby launcher .mod descriptors when fixing known "
                "descriptor syntax/version problems."
            ),
            yes_label="RUN CHECK",
            no_label="CANCEL",
        )
        if not proceed:
            return

        def work(progress_cb):
            return run_patch_check(game_path, mod_path, apply_fixes=True, progress=progress_cb)

        result = LoadingScreen.run_blocking(
            self.root, "STATEFORGE // PATCH CHECK", work,
            hint="Scanning generated Clausewitz, images, mod descriptors, and legacy StateForge output.",
            cancellable=True,
        )
        if result.cancelled:
            self._diag_lbl.config(text="Patch check cancelled.")
            return
        if result.error:
            log_exception("Running patch checker", result.error, result.traceback_text)
            dialogs.show_error(self.root, "Patch Check Failed",
                               f"{type(result.error).__name__}: {result.error}",
                               detail=f"Full details logged to:\n{ERROR_LOG_FILE.name}")
            self._diag_lbl.config(text="Patch check failed. See error log.")
            return

        report = result.result
        detail = report.summary(12)
        if report.error_count:
            dialogs.show_warning(self.root, "Patch Check Found Issues",
                                  f"Fixed {report.fixed_count} issue(s). {report.error_count} unresolved error(s) need manual review.",
                                  detail=detail)
            self._diag_lbl.config(text=f"Patch check fixed {report.fixed_count}; {report.error_count} unresolved error(s).")
        else:
            dialogs.show_success(self.root, "Patch Check Complete",
                                  f"Fixed {report.fixed_count} issue(s). No unresolved blocking errors found.",
                                  detail=detail)
            self._diag_lbl.config(text=f"Patch check complete. Fixed {report.fixed_count} issue(s).")
        self._revalidate()

    def _on_editor_close(self, editor):
        """Called when the editor window is closed — restores the setup screen."""
        try:
            editor.window.destroy()
        except tk.TclError:
            pass
        self.active_editor = None
        try:
            self.root.deiconify()
            bring_to_front(self.root)
        except tk.TclError:
            pass

    def _continue(self):
        game_path = self.game_folder_path.get()
        mod_path  = self.mod_folder_path.get()

        if game_path.startswith("No HOI4"):
            dialogs.show_warning(self.root, "Missing Game Folder",
                                  "Please select your HOI4 game folder first.")
            return
        if mod_path.startswith("No mod"):
            dialogs.show_warning(self.root, "Missing Mod Folder",
                                  "Please select your mod folder first.")
            return
        if not (self.game_folder_valid and self.mod_folder_ready):
            dialogs.show_warning(self.root, "Not Ready",
                                  "Please resolve the issues above before opening the editor.")
            return
        if not self.mod_backup_ready:
            dialogs.show_warning(
                self.root,
                "Mod Snapshot Required",
                "Create the required mod safety snapshot before opening the editor.",
                detail="Use the CREATE MOD SAFETY SNAPSHOT button on the setup screen. Any existing snapshot in the selected mod's .stateforge_snapshots folder also satisfies this requirement.",
            )
            self._revalidate()
            return

        # Re-focus an already-open editor
        if self.active_editor is not None:
            try:
                if self.active_editor.window.winfo_exists():
                    bring_to_front(self.active_editor.window)
                    return
            except (tk.TclError, AttributeError):
                self.active_editor = None

        mw = ModWriter(game_path, mod_path)
        geo_data  = None
        geo_error = None

        def do_geo_build(progress_cb):
            progress_cb("Reading province map and state definitions…", 0.05)
            return get_or_build_geo_map_data(mw, progress=progress_cb)

        result = LoadingScreen.run_blocking(
            self.root, "STATEFORGE // LOADING WORLD", do_geo_build,
            hint="Building the geographic map from provinces.bmp + state definitions. Cached after first run.",
            cancellable=True,
        )

        if result.error is not None:
            log_exception("Building/loading geo map data", result.error, result.traceback_text)
            geo_error = str(result.error)
            if not isinstance(result.error, GeoBuildError):
                geo_error = f"{type(result.error).__name__}: {result.error}"
        else:
            geo_data = result.result

        self._diag_lbl.config(text="Opening editor…")
        self.root.update_idletasks()

        try:
            editor = open_editor(self.root, game_path, mod_path,
                                 geo_data=geo_data, geo_error=geo_error)
        except Exception as exc:
            log_exception("Opening editor window", exc)
            dialogs.show_error(self.root, "Could Not Open Editor",
                               f"{type(exc).__name__}: {exc}",
                               detail=f"Full details logged to:\n{ERROR_LOG_FILE.name}")
            self._diag_lbl.config(text="Editor failed to open — check error log.")
            return

        self.active_editor = editor

        # ── HIDE setup screen while editor is open ─────────────────
        editor.window.protocol(
            "WM_DELETE_WINDOW",
            lambda: self._on_editor_close(editor),
        )
        self.root.withdraw()
        bring_to_front(editor.window)

        if geo_error:
            self._diag_lbl.config(text="Editor opened with simplified grid (real map unavailable).")
        else:
            self._diag_lbl.config(text="Editor opened with real world map.")

    # ── config persistence ──────────────────────────────────────────────────

    def _save_config(self):
        try:
            CONFIG_FILE.write_text(
                json.dumps({
                    "game_folder": self.game_folder_path.get(),
                    "mod_folder":  self.mod_folder_path.get(),
                }, indent=4),
                encoding="utf-8",
            )
        except OSError:
            pass

    def _load_config(self):
        if not CONFIG_FILE.exists():
            return
        try:
            cfg = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
            if gf := cfg.get("game_folder"):
                self.game_folder_path.set(gf)
            if mf := cfg.get("mod_folder"):
                self.mod_folder_path.set(mf)
        except (json.JSONDecodeError, OSError):
            pass


# ── startup ───────────────────────────────────────────────────────────────────

def _install_global_excepthook():
    def handle(exc_type, exc_value, exc_tb):
        tb_text = "".join(traceback.format_exception(exc_type, exc_value, exc_tb))
        log_exception("Uncaught exception (top level)", exc_value, tb_text)
        try:
            dialogs.show_error(
                None,
                "StateForge Encountered an Error",
                f"{exc_type.__name__}: {exc_value}",
                detail=f"Full details logged to:\n{ERROR_LOG_FILE.name}",
            )
        except Exception:
            pass
    sys.excepthook = handle


def main():
    _install_global_excepthook()

    from loading_screen import SplashScreen
    from stateforge_icon import get_or_create_icon
    from ui_theme import set_global_icon_path

    setup_done = threading.Event()

    def _after_splash():
        setup_done.set()

    splash = SplashScreen(on_done=_after_splash)
    splash.update_status("Generating application icon…")

    ico_path = get_or_create_icon(APP_DIR)
    if ico_path:
        set_global_icon_path(str(ico_path))
        try:
            splash.root.iconbitmap(str(ico_path))
        except Exception:
            pass

    splash.update_status("Preparing StateForge…")

    _start = _time.monotonic()

    def _finish_splash():
        elapsed = _time.monotonic() - _start
        remaining_ms = max(0, int(2200 - elapsed * 1000))
        splash.root.after(remaining_ms, splash.dismiss)

    splash.root.after(200, _finish_splash)

    while not setup_done.is_set():
        try:
            splash.root.update()
        except tk.TclError:
            break
        _time.sleep(0.016)

    # Main app root
    root = tk.Tk()

    try:
        app = StateForgeApp(root)
    except Exception as exc:
        log_exception("Building setup screen", exc)
        raise

    if ico_path:
        try:
            root.iconbitmap(str(ico_path))
        except Exception:
            pass

    # One-time backup warning
    flag = CONFIG_FILE.parent / "stateforge_backup_warned.flag"
    if not flag.exists():
        if dialogs.show_backup_warning(root):
            try:
                flag.write_text("acknowledged", encoding="utf-8")
            except OSError:
                pass

    auto_check_for_updates(root)
    root.focus_force()
    root.mainloop()


if __name__ == "__main__":
    main()
