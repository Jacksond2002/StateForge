"""
ui_theme.py

Shared HOI4 parchment-and-military visual theme for StateForge, plus a
custom button widget that GUARANTEES visible text regardless of platform.

Why a custom button:
    On native Windows Tk (the classic "winnative" theme), tk.Button largely
    ignores fg/bg/activeforeground for text color in many Windows
    versions/themes -- the OS draws the button chrome itself, which is why
    text can disappear (e.g. dark text on a dark custom bg, or white text
    silently reset to black-on-black). The robust fix is to stop using a
    native button for anything that needs custom coloring, and instead
    build buttons out of a Canvas or Label with manual click/hover
    bindings, which always respects the colors we set because nothing
    native is drawing on top of it.

FancyButton below is a Label-based button: flat, theme-colored, with a
hover state and a guaranteed-visible text color we control completely.
"""

from __future__ import annotations
import datetime
import sys
import traceback
import tkinter as tk
from pathlib import Path


# ---------------------------------------------------------------------------
# Shared error logging -- StateForge runs with no console window (see the
# relaunch logic at the top of stateforge.py), so traceback.print_exc()
# output has nowhere visible to go anymore. Every module logs through this
# single function instead, so all errors land in one file regardless of
# which part of the app raised them.
# ---------------------------------------------------------------------------

ERROR_LOG_FILE = Path(__file__).resolve().with_name("stateforge_error.log")


def log_exception(context: str, exc: BaseException, tb_text: str | None = None):
    """Append a timestamped error block to stateforge_error.log."""
    tb_text = tb_text or traceback.format_exc()
    try:
        with open(ERROR_LOG_FILE, "a", encoding="utf-8") as f:
            f.write(f"\n{'=' * 70}\n")
            f.write(f"[{datetime.datetime.now().isoformat(timespec='seconds')}] {context}\n")
            f.write(f"{type(exc).__name__}: {exc}\n\n")
            f.write(tb_text)
            f.write("\n")
    except OSError:
        pass


# ---------------------------------------------------------------------------
# Palette -- HOI4 parchment-and-military theme
# ---------------------------------------------------------------------------

class Palette:
    # -- backgrounds -----------------------------------------------------------
    bg_void      = "#19180f"    # outermost window chrome — near-black warm brown
    bg_panel     = "#2b2d20"    # main panel/toolbar bg — aged wood/leather dark
    bg_panel_alt = "#3b3b29"    # alternating/inset panels — slightly lighter dark wood

    bg_field       = "#cfc1a2"  # input fields — aged parchment/tan
    bg_field_focus = "#e2d5b8"  # focused input — light cream parchment

    # -- borders ---------------------------------------------------------------
    border        = "#6d5a38"   # dark warm-brown border
    border_bright = "#8e794c"   # medium brown (hover highlights, separators)

    # -- gold accent -----------------------------------------------------------
    accent      = "#b99045"     # primary gold
    accent_dim  = "#806334"     # dimmer gold (subtle fills / secondary lines)
    accent_glow = "#d0aa58"     # bright/hover gold

    # -- status colors ---------------------------------------------------------
    accent_warn          = "#9f6b24"   # amber warning
    accent_danger        = "#743226"   # muted dark red
    accent_danger_bright = "#b35a3c"   # brighter red (used on dark surfaces)
    accent_good          = "#3c5f2a"   # military olive green
    accent_good_bright   = "#7fa05a"   # brighter olive (used on dark surfaces)

    # -- military green buttons ------------------------------------------------
    btn_green        = "#4a512f"   # primary action button background
    btn_green_hover  = "#59633a"   # primary button hover
    btn_green_border = "#8c7a4a"   # primary button border accent
    btn_green_text   = "#efe6c9"   # light cream-green on green buttons

    btn_olive        = "#716948"   # secondary/warning button background
    btn_olive_hover  = "#857a55"   # secondary button hover
    btn_olive_border = "#a68d4e"   # secondary button border
    btn_olive_text   = "#2a2418"   # gold-cream text on olive buttons

    btn_dark_green        = "#26391f"   # deep green for INITIATE-style hero buttons
    btn_dark_green_hover  = "#314b29"   # hero button hover
    btn_dark_green_border = "#6e8b4c"   # hero button border
    btn_dark_green_text   = "#f2ead0"   # light text on hero buttons

    # -- text ------------------------------------------------------------------
    text_primary   = "#efe6c9"  # warm cream — labels on dark bg_panel surfaces
    text_secondary = "#c8b887"  # tan/gold — secondary labels on dark surfaces
    text_dim       = "#8b7b58"  # muted brown — tertiary / disabled on dark surfaces
    text_on_accent = "#19180f"  # dark — text ON gold/accent fills
    text_on_light  = "#241d12"  # dark brown — text on parchment (bg_field / light cards)

    font_family = "Segoe UI"
    font_mono   = "Consolas"


PALETTE = Palette()

# Final StateForge skin: rugged HOI4 setup-menu parchment, dark olive panels,
# aged brass lines, and restrained military status colors.
_RUGGED_THEME_OVERRIDES = {
    "bg_void": "#19180f",
    "bg_panel": "#2f3022",
    "bg_panel_alt": "#3b3b29",
    "bg_field": "#cfc1a2",
    "bg_field_focus": "#e2d5b8",
    "border": "#6d5a38",
    "border_bright": "#8e794c",
    "accent": "#b99045",
    "accent_dim": "#806334",
    "accent_glow": "#d0aa58",
    "accent_warn": "#9f6b24",
    "accent_danger": "#743226",
    "accent_danger_bright": "#b35a3c",
    "accent_good": "#3c5f2a",
    "accent_good_bright": "#7fa05a",
    "btn_green": "#4a512f",
    "btn_green_hover": "#59633a",
    "btn_green_border": "#8c7a4a",
    "btn_green_text": "#efe6c9",
    "btn_olive": "#716948",
    "btn_olive_hover": "#857a55",
    "btn_olive_border": "#a68d4e",
    "btn_olive_text": "#2a2418",
    "btn_dark_green": "#26391f",
    "btn_dark_green_hover": "#314b29",
    "btn_dark_green_border": "#6e8b4c",
    "btn_dark_green_text": "#f2ead0",
    "text_primary": "#efe6c9",
    "text_secondary": "#c8b887",
    "text_dim": "#8b7b58",
    "text_on_accent": "#19180f",
    "text_on_light": "#241d12",
    "paper": "#d8c7a7",
    "paper_alt": "#c8b894",
    "paper_dark": "#a99772",
    "topbar": "#24271b",
    "sidebar": "#2b2d20",
    "shadow": "#121109",
    "canvas_dark": "#1d1b12",
    "code_bg": "#211d14",
}
for _name, _value in _RUGGED_THEME_OVERRIDES.items():
    setattr(PALETTE, _name, _value)


def font(size: int, weight: str = "normal", mono: bool = False) -> tuple:
    family = PALETTE.font_mono if mono else PALETTE.font_family
    if weight == "bold":
        return (family, size, "bold")
    return (family, size)


def asset_path(name: str) -> Path:
    """Resolve an asset from source, PyInstaller one-dir, or one-file layouts."""
    roots: list[Path] = []
    if hasattr(sys, "_MEIPASS"):
        roots.append(Path(getattr(sys, "_MEIPASS")))
    if getattr(sys, "frozen", False):
        roots.append(Path(sys.executable).resolve().parent)
    roots.append(Path(__file__).resolve().parent)
    roots.append(Path.cwd())

    for root in roots:
        for candidate in (root / "assets" / name, root / name):
            if candidate.exists():
                return candidate
    return Path(__file__).resolve().parent / "assets" / name


def logo_path() -> Path:
    return asset_path("logo.transparent.png")


def load_logo_photo(
    max_width: int,
    max_height: int | None = None,
    *,
    master: tk.Misc | None = None,
) -> tk.PhotoImage | None:
    """Load the official transparent logo scaled to fit the requested box."""
    path = logo_path()
    if not path.exists():
        return None
    try:
        from PIL import Image, ImageTk

        img = Image.open(path).convert("RGBA")
        bbox = img.getchannel("A").getbbox()
        if bbox:
            img = img.crop(bbox)
        max_height = max_height or max_width
        img.thumbnail((max_width, max_height), Image.LANCZOS)
        return ImageTk.PhotoImage(img, master=master)
    except Exception:
        try:
            return tk.PhotoImage(file=str(path), master=master)
        except Exception:
            return None


# ---------------------------------------------------------------------------
# FancyButton -- a Label-based button that always shows its text correctly
# ---------------------------------------------------------------------------

class FancyButton(tk.Frame):
    """A flat, hover-reactive button built from a Label inside a Frame.

    Using a Label instead of tk.Button sidesteps native button chrome
    entirely, so the chosen text/fill colors are always what's rendered --
    this is what guarantees the button text is actually visible on every
    platform, including Windows' classic theme.
    """

    def __init__(
        self,
        parent,
        text: str,
        command=None,
        bg=None,
        fg=None,
        hover_bg=None,
        disabled_bg=None,
        disabled_fg=None,
        height_px: int = 40,
        font_size: int = 10,
        bold: bool = True,
        border_color=None,
        min_width_px: int | None = None,
        tooltip: str | None = None,
        **kwargs,
    ):
        self._bg = bg or PALETTE.bg_panel_alt
        self._fg = fg or PALETTE.text_primary
        self._hover_bg = hover_bg or PALETTE.border_bright
        self._disabled_bg = disabled_bg or PALETTE.bg_panel_alt
        self._disabled_fg = disabled_fg or PALETTE.text_dim
        self._border_color = border_color or PALETTE.border_bright
        self._highlight_color = PALETTE.accent_glow
        self._shadow_color = PALETTE.shadow
        self._command = command
        self._enabled = True
        self._height_px = height_px
        # Labels placed inside Frames do not contribute to requested size.
        # Without an explicit minimum width, packed toolbar buttons can collapse
        # into tiny unreadable chips on Windows. Estimate a safe width from text.
        estimated_width = max(min_width_px or 96, len(str(text)) * max(7, font_size) + 34)

        super().__init__(parent, bg=self._border_color, highlightthickness=0, **kwargs)

        self._inner = tk.Frame(self, bg=self._bg, height=height_px, width=estimated_width)
        self._inner.pack(fill="both", expand=True, padx=1, pady=1)
        self._inner.pack_propagate(False)

        self._top_line = tk.Frame(self._inner, bg=self._highlight_color, height=1)
        self._top_line.place(x=0, y=0, relwidth=1)
        self._bottom_line = tk.Frame(self._inner, bg=self._shadow_color, height=1)
        self._bottom_line.place(x=0, rely=1.0, y=-1, relwidth=1)

        self._label = tk.Label(
            self._inner, text=text, bg=self._bg, fg=self._fg,
            font=font(font_size, "bold" if bold else "normal"),
        )
        self._label.place(relx=0.5, rely=0.5, anchor="center")

        for widget in (self, self._inner, self._label):
            widget.configure(cursor="hand2")
            widget.bind("<Enter>", self._on_enter)
            widget.bind("<Leave>", self._on_leave)
            widget.bind("<Button-1>", self._on_click)
        if tooltip:
            add_tooltip(self, tooltip)

    def _on_enter(self, _event=None):
        if self._enabled:
            self._paint(self._hover_bg, self._fg)

    def _on_leave(self, _event=None):
        if self._enabled:
            self._paint(self._bg, self._fg)

    def _on_click(self, _event=None):
        if self._enabled and self._command:
            self._command()

    def set_text(self, text: str):
        self._label.config(text=text)

    def _paint(self, bg: str, fg: str):
        self._inner.config(bg=bg)
        self._label.config(bg=bg, fg=fg)
        self._top_line.config(bg=PALETTE.accent_glow if self._enabled else PALETTE.border)
        self._bottom_line.config(bg=PALETTE.shadow)

    def set_enabled(self, enabled: bool):
        self._enabled = enabled
        if enabled:
            self._paint(self._bg, self._fg)
            self._label.config(cursor="hand2")
            self.config(bg=self._border_color)
        else:
            self._paint(self._disabled_bg, self._disabled_fg)
            self._label.config(cursor="arrow")
            self.config(bg=PALETTE.border)


class SectionHeader(tk.Frame):
    """A small gold bar + uppercase label used as a section title throughout
    the app for the HOI4 military-register aesthetic.
    """

    def __init__(self, parent, text: str, accent=None, **kwargs):
        accent = accent or PALETTE.accent
        super().__init__(parent, bg=kwargs.pop("bg", PALETTE.bg_panel), **kwargs)

        bar = tk.Frame(self, bg=accent, width=3)
        bar.pack(side="left", fill="y", padx=(0, 8))

        lbl = tk.Label(
            self, text=text.upper(), bg=self["bg"], fg=PALETTE.text_secondary,
            font=font(9, "bold"),
        )
        lbl.pack(side="left", anchor="w", pady=2)


class ToolTip:
    """Small hover note used for controls that need quick explanation."""

    def __init__(
        self,
        widget: tk.Misc,
        text: str,
        *,
        delay_ms: int = 450,
        wraplength: int = 360,
    ):
        self.widget = widget
        self.text = text
        self.delay_ms = delay_ms
        self.wraplength = wraplength
        self._after_id = None
        self._tip: tk.Toplevel | None = None
        self._bind_recursive(widget)

    def _bind_recursive(self, widget: tk.Misc):
        try:
            widget.bind("<Enter>", self._schedule, add="+")
            widget.bind("<Leave>", self._hide, add="+")
            widget.bind("<ButtonPress>", self._hide, add="+")
            for child in widget.winfo_children():
                self._bind_recursive(child)
        except tk.TclError:
            pass

    def _schedule(self, _event=None):
        self._cancel()
        try:
            self._after_id = self.widget.after(self.delay_ms, self._show)
        except tk.TclError:
            self._after_id = None

    def _cancel(self):
        if self._after_id:
            try:
                self.widget.after_cancel(self._after_id)
            except tk.TclError:
                pass
        self._after_id = None

    def _show(self):
        self._after_id = None
        if self._tip is not None:
            return
        try:
            x = self.widget.winfo_pointerx() + 16
            y = self.widget.winfo_pointery() + 14
        except tk.TclError:
            return
        tip = tk.Toplevel(self.widget)
        tip.wm_overrideredirect(True)
        tip.wm_geometry(f"+{x}+{y}")
        tip.configure(bg=PALETTE.border)
        try:
            tip.attributes("-topmost", True)
        except tk.TclError:
            pass
        inner = tk.Frame(tip, bg=PALETTE.bg_panel, padx=9, pady=7)
        inner.pack(padx=1, pady=1)
        tk.Label(
            inner,
            text=self.text,
            bg=PALETTE.bg_panel,
            fg=PALETTE.text_primary,
            justify="left",
            wraplength=self.wraplength,
            font=font(8),
        ).pack()
        self._tip = tip

    def _hide(self, _event=None):
        self._cancel()
        if self._tip is not None:
            try:
                self._tip.destroy()
            except tk.TclError:
                pass
            self._tip = None


def add_tooltip(
    widget: tk.Misc,
    text: str,
    *,
    delay_ms: int = 450,
    wraplength: int = 360,
) -> ToolTip:
    """Attach a hover tooltip and keep it alive on the widget."""
    tips = getattr(widget, "_stateforge_tooltips", None)
    if tips is None:
        tips = []
        setattr(widget, "_stateforge_tooltips", tips)
    tip = ToolTip(widget, text, delay_ms=delay_ms, wraplength=wraplength)
    tips.append(tip)
    return tip


class HelpBox(tk.Frame):
    """Dismissible in-window guidance box with the StateForge rugged skin."""

    def __init__(
        self,
        parent,
        title: str,
        text: str,
        *,
        bg: str | None = None,
        wraplength: int = 520,
        compact: bool = False,
        **kwargs,
    ):
        outer_bg = bg or PALETTE.bg_panel
        super().__init__(parent, bg=outer_bg, **kwargs)
        self._border = tk.Frame(self, bg=PALETTE.border, padx=1, pady=1)
        self._border.pack(fill="x", expand=True)
        pad_x = 8 if compact else 10
        pad_y = 5 if compact else 7
        inner = tk.Frame(self._border, bg=PALETTE.bg_panel_alt, padx=pad_x, pady=pad_y)
        inner.pack(fill="x", expand=True)
        top = tk.Frame(inner, bg=PALETTE.bg_panel_alt)
        top.pack(fill="x")
        tk.Label(
            top,
            text=f"? {title.upper()}",
            bg=PALETTE.bg_panel_alt,
            fg=PALETTE.accent,
            font=font(8, "bold"),
            anchor="w",
        ).pack(side="left", fill="x", expand=True)
        close = tk.Label(
            top,
            text="x",
            bg=PALETTE.bg_panel_alt,
            fg=PALETTE.text_dim,
            font=font(8, "bold"),
            cursor="hand2",
            padx=4,
        )
        close.pack(side="right")
        close.bind("<Button-1>", lambda _e: self.destroy())
        add_tooltip(close, "Hide this helper.")
        tk.Label(
            inner,
            text=text,
            bg=PALETTE.bg_panel_alt,
            fg=PALETTE.text_secondary,
            font=font(8),
            justify="left",
            anchor="w",
            wraplength=wraplength,
        ).pack(fill="x", pady=(3, 0))


_BUTTON_HINTS = {
    "refresh": "Reloads the current data from the game and mod folders.",
    "create country": "Opens the country creator. Files are written to the mod folder only.",
    "focus tree": "Opens the visual focus tree editor for country focus files.",
    "event / decision": "Opens the visual event, decision, trigger, and action chain editor.",
    "government": "Opens politics and ideology settings for a selected country.",
    "oob": "Opens the order of battle editor for templates, units, and stockpiles.",
    "reset view": "Returns the map camera or canvas zoom to the default view.",
    "select hoi4": "Pick the root Hearts of Iron IV install folder that contains hoi4.exe.",
    "select mod": "Pick the mod folder StateForge should edit and write into.",
    "create new mod": "Creates a new HOI4 mod folder structure in the selected location.",
    "scaffold": "Adds missing required mod folders without deleting your existing files.",
    "backup": "Creates a safety snapshot of the mod before editing.",
    "patch": "Checks generated files and applies StateForge patch fixes when available.",
    "initiate": "Opens the main editor after setup, validation, and backup checks pass.",
    "save": "Writes the current editor changes into the mod folder.",
    "write": "Writes the current editor changes into the mod folder.",
    "validate": "Runs StateForge validation and shows problems before HOI4 sees them.",
    "view code": "Shows the generated HOI4 script so you can inspect the exact output.",
    "connect": "Starts wire mode. Click a source node, choose an output, then click the target node.",
    "delete": "Removes the selected item from this editor document.",
    "import": "Copies and converts an image into the mod using the format this screen expects.",
    "render": "Opens a preview of how this content should appear in-game.",
    "cancel": "Closes this window without applying the current action.",
}


def _tooltip_text_for_button(text: str) -> str:
    clean = " ".join(str(text).replace("\n", " ").split())
    lower = clean.lower()
    for key, hint in _BUTTON_HINTS.items():
        if key in lower:
            return hint
    return f"Runs the {clean} command."


def _widget_auto_help(widget: tk.Misc) -> str | None:
    try:
        cls = widget.winfo_class()
    except tk.TclError:
        return None
    if cls in {"Entry", "TEntry"}:
        return "Type the value StateForge should write. Pressing Save/Write commits it into the mod files."
    if cls in {"Text"}:
        return "Edit multi-line text here. Keep HOI4 script syntax balanced when entering raw code."
    if cls in {"Listbox", "Treeview"}:
        return "Select an item to inspect or edit it. Double-click may open the selected item on some screens."
    if cls in {"TCombobox"}:
        return "Choose from scanned values or the safest known options for this field."
    if cls == "Canvas":
        return "Drag, select, or preview content here depending on the current editor screen."
    text = ""
    try:
        text = str(widget.cget("text"))
    except tk.TclError:
        pass
    if text and cls in {"Label", "Button"}:
        lower = text.lower()
        if any(key in lower for key in _BUTTON_HINTS):
            return _tooltip_text_for_button(text)
    return None


def install_auto_help(root: tk.Misc, *, passes: int = 5, delay_ms: int = 350):
    """Automatically attach helper tooltips to standard widgets in a window."""

    def scan(widget: tk.Misc):
        try:
            has_manual_tip = bool(getattr(widget, "_stateforge_tooltips", None))
            if not getattr(widget, "_stateforge_auto_tip", False) and not has_manual_tip:
                text = _widget_auto_help(widget)
                if text:
                    add_tooltip(widget, text)
                    setattr(widget, "_stateforge_auto_tip", True)
            for child in widget.winfo_children():
                scan(child)
        except tk.TclError:
            return

    def run(remaining: int):
        scan(root)
        if remaining > 1:
            try:
                root.after(delay_ms, lambda: run(remaining - 1))
            except tk.TclError:
                pass

    try:
        root.after(delay_ms, lambda: run(passes))
    except tk.TclError:
        pass


# ---------------------------------------------------------------------------
# Dark Tk/ttk helpers
# ---------------------------------------------------------------------------

def style_stateforge_ttk(root: tk.Misc | None = None):
    """Apply StateForge's HOI4 warm-parchment theme to ttk widgets.

    Forces comboboxes, treeviews, and scrollbars into the same warm palette
    used by the rest of the app. Safe to call more than once.
    """
    from tkinter import ttk

    style = ttk.Style(root)
    try:
        style.theme_use("clam")
    except tk.TclError:
        pass

    style.configure(
        "StateForge.Vertical.TScrollbar",
        gripcount=0, background=PALETTE.bg_panel_alt, darkcolor=PALETTE.bg_panel,
        lightcolor=PALETTE.border_bright, troughcolor=PALETTE.bg_void,
        bordercolor=PALETTE.border, arrowcolor=PALETTE.accent, relief="flat",
        width=14,
    )
    style.map(
        "StateForge.Vertical.TScrollbar",
        background=[("active", PALETTE.border_bright), ("pressed", PALETTE.accent_dim)],
        arrowcolor=[("active", PALETTE.accent_glow)],
    )
    style.configure(
        "StateForge.Horizontal.TScrollbar",
        gripcount=0, background=PALETTE.bg_panel_alt, darkcolor=PALETTE.bg_panel,
        lightcolor=PALETTE.border_bright, troughcolor=PALETTE.bg_void,
        bordercolor=PALETTE.border, arrowcolor=PALETTE.accent, relief="flat",
        width=14,
    )
    style.map(
        "StateForge.Horizontal.TScrollbar",
        background=[("active", PALETTE.border_bright), ("pressed", PALETTE.accent_dim)],
        arrowcolor=[("active", PALETTE.accent_glow)],
    )

    style.configure(
        "StateForge.TCombobox",
        fieldbackground=PALETTE.bg_field, background=PALETTE.bg_panel,
        foreground=PALETTE.text_on_light, arrowcolor=PALETTE.accent,
        bordercolor=PALETTE.border, lightcolor=PALETTE.border,
        darkcolor=PALETTE.border, insertcolor=PALETTE.accent,
        selectbackground=PALETTE.accent_dim, selectforeground=PALETTE.text_primary,
        padding=4, relief="flat",
    )
    style.map(
        "StateForge.TCombobox",
        fieldbackground=[("readonly", PALETTE.bg_field), ("active", PALETTE.bg_field_focus)],
        background=[("active", PALETTE.bg_panel_alt)],
        foreground=[("readonly", PALETTE.text_on_light)],
        arrowcolor=[("active", PALETTE.accent_glow)],
    )

    style.configure(
        "StateForge.Treeview",
        background=PALETTE.bg_panel_alt, fieldbackground=PALETTE.bg_panel_alt,
        foreground=PALETTE.text_primary, borderwidth=0, rowheight=22, font=font(9),
    )
    style.map(
        "StateForge.Treeview",
        background=[("selected", PALETTE.accent_dim)],
        foreground=[("selected", PALETTE.text_primary)],
    )


def dark_entry(parent, textvariable=None, width=None, **kwargs) -> tk.Entry:
    """Parchment-background entry field with dark text for readability."""
    entry = tk.Entry(
        parent, textvariable=textvariable, width=width, font=kwargs.pop("font", font(10)),
        bg=kwargs.pop("bg", PALETTE.bg_field), fg=kwargs.pop("fg", PALETTE.text_on_light),
        insertbackground=PALETTE.accent, relief="flat", highlightthickness=1,
        highlightbackground=PALETTE.border, highlightcolor=PALETTE.accent,
        **kwargs,
    )
    entry.configure(cursor="xterm")
    return entry


def dark_listbox(parent, **kwargs) -> tk.Listbox:
    """Parchment-background listbox with dark text."""
    lb = tk.Listbox(
        parent, bg=kwargs.pop("bg", PALETTE.bg_field), fg=kwargs.pop("fg", PALETTE.text_on_light),
        selectbackground=PALETTE.accent_dim, selectforeground=PALETTE.text_primary,
        relief="flat", borderwidth=0, highlightthickness=0,
        font=kwargs.pop("font", font(9)), activestyle="none", **kwargs,
    )
    lb.configure(cursor="hand2")
    return lb


_CACHED_ICON_PATH: str | None = None


def set_global_icon_path(path: str) -> None:
    """Call once at startup with the path to the .ico file."""
    global _CACHED_ICON_PATH
    _CACHED_ICON_PATH = path


def apply_window_chrome(window: tk.Misc, title: str):
    """Shared background setup for any top-level window in the app."""
    window.configure(bg=PALETTE.bg_void)
    window.title(title)
    install_auto_help(window)
    if _CACHED_ICON_PATH:
        try:
            window.iconbitmap(_CACHED_ICON_PATH)
        except Exception:
            pass


def bring_to_front(window: tk.Misc):
    """Force a Toplevel (or root) to actually appear in front and grab
    focus. This matters most on Windows, where a freshly created Toplevel
    can otherwise open BEHIND the parent window and look like nothing
    happened at all.
    """
    window.deiconify()
    install_auto_help(window, passes=3, delay_ms=250)
    window.lift()
    window.attributes("-topmost", True)
    window.after(150, lambda: window.attributes("-topmost", False))
    window.focus_force()
