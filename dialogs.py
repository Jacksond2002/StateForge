"""
dialogs.py

StateForge custom-themed dialog replacements.

All dialogs use the same rugged parchment-and-olive aesthetic as the rest of the UI.
Use these everywhere instead of tkinter messagebox / simpledialog.

Public API:
  show_info(parent, title, message, *, detail=None)
  show_warning(parent, title, message, *, detail=None)
  show_error(parent, title, message, *, detail=None)
  show_yesno(parent, title, message, *, detail=None, yes_label, no_label) -> bool
  show_yesno_cancel(parent, title, message, *, detail=None) -> "yes" | "no" | "cancel"
  ask_string(parent, title, prompt, *, initial="") -> str | None
  show_oob_choice(parent, tag, source) -> "import" | "fresh" | "cancel"
  show_backup_warning(parent) -> bool
"""

from __future__ import annotations
import tkinter as tk
from typing import Callable

from ui_theme import PALETTE, font, FancyButton, apply_window_chrome, bring_to_front, dark_entry


# ── internal base ─────────────────────────────────────────────────────────────

class _Dialog(tk.Toplevel):
    """Themed base Toplevel for all StateForge dialogs."""

    def __init__(self, parent: tk.Widget, title: str, *,
                 accent: str | None = None,
                 width: int = 520,
                 grab: bool = True):
        super().__init__(parent)
        self._result = None
        self._width = width
        self.resizable(False, False)
        self.configure(bg=PALETTE.bg_void)
        try:
            apply_window_chrome(self, title)
        except Exception:
            pass
        if grab:
            self.grab_set()
        bring_to_front(self)
        self.protocol("WM_DELETE_WINDOW", self._on_escape)
        tk.Frame(self, bg=accent or PALETTE.accent, height=3).pack(fill="x")

    # ── helpers ────────────────────────────────────────────────────────────

    def _body_frame(self, padx: int = 22, pady: int = 18) -> tk.Frame:
        f = tk.Frame(self, bg=PALETTE.bg_void, padx=padx, pady=pady)
        f.pack(fill="both", expand=True)
        return f

    def _icon_row(self, body: tk.Frame, icon: str, icon_color: str,
                  title: str, message: str, detail: str | None = None):
        row = tk.Frame(body, bg=PALETTE.bg_void)
        row.pack(fill="x", pady=(0, 10))
        tk.Label(row, text=icon, bg=PALETTE.bg_void, fg=icon_color,
                 font=font(22)).pack(side="left", padx=(0, 14), anchor="n")
        col = tk.Frame(row, bg=PALETTE.bg_void)
        col.pack(side="left", fill="x", expand=True)
        tk.Label(col, text=title.upper(), bg=PALETTE.bg_void, fg=PALETTE.text_primary,
                 font=font(11, "bold"), anchor="w", justify="left",
                 wraplength=self._width - 90).pack(fill="x")
        tk.Label(col, text=message, bg=PALETTE.bg_void, fg=PALETTE.text_secondary,
                 font=font(10), anchor="w", justify="left",
                 wraplength=self._width - 90).pack(fill="x", pady=(5, 0))
        if detail:
            tk.Frame(body, bg=PALETTE.border, height=1).pack(fill="x", pady=(10, 4))
            tk.Label(body, text=detail, bg=PALETTE.bg_void, fg=PALETTE.text_dim,
                     font=font(9), anchor="w", justify="left",
                     wraplength=self._width - 44).pack(fill="x")

    def _btn_row(self, body: tk.Frame) -> tk.Frame:
        f = tk.Frame(body, bg=PALETTE.bg_void)
        f.pack(fill="x", pady=(14, 0))
        return f

    def _fancy(self, parent: tk.Frame, text: str, command: Callable, *,
                primary: bool = False, danger: bool = False,
                min_width: int = 100) -> FancyButton:
        if danger:
            return FancyButton(parent, text=text, command=command,
                               bg=PALETTE.btn_olive, fg=PALETTE.accent_danger_bright,
                               hover_bg=PALETTE.btn_olive_hover, border_color=PALETTE.accent_danger,
                               height_px=34, font_size=9, min_width_px=min_width)
        if primary:
            return FancyButton(parent, text=text, command=command,
                               bg=PALETTE.btn_green, fg=PALETTE.btn_green_text,
                               hover_bg=PALETTE.btn_green_hover, border_color=PALETTE.btn_green_border,
                               height_px=34, font_size=9, min_width_px=min_width)
        return FancyButton(parent, text=text, command=command,
                           bg=PALETTE.btn_olive, fg=PALETTE.btn_olive_text,
                           hover_bg=PALETTE.btn_olive_hover, border_color=PALETTE.btn_olive_border,
                           height_px=34, font_size=9, min_width_px=min_width)

    def _center_on_parent(self):
        self.update_idletasks()
        try:
            p = self.master
            px, py = p.winfo_rootx(), p.winfo_rooty()
            pw, ph = p.winfo_width(), p.winfo_height()
        except (tk.TclError, AttributeError):
            px, py, pw, ph = 100, 100, 1200, 800
        w = max(self._width, self.winfo_reqwidth())
        h = self.winfo_reqheight()
        x = max(0, px + (pw - w) // 2)
        y = max(0, py + (ph - h) // 2)
        self.geometry(f"{w}x{h}+{x}+{y}")

    def _on_escape(self):
        self._result = None
        self.destroy()

    @property
    def result(self):
        return self._result


# ── info / warning / error ────────────────────────────────────────────────────

class _SimpleDialog(_Dialog):
    _KINDS = {
        "info":    ("ℹ", PALETTE.accent,               "Information"),
        "warning": ("⚠", PALETTE.accent_warn,          "Warning"),
        "error":   ("✖", PALETTE.accent_danger_bright, "Error"),
        "success": ("✔", PALETTE.accent_good_bright,   "Success"),
    }

    def __init__(self, parent, title, message, *,
                 kind: str = "info", detail: str | None = None, width: int = 520):
        icon, color, _ = self._KINDS.get(kind, self._KINDS["info"])
        super().__init__(parent, title, accent=color, width=width)
        body = self._body_frame()
        self._icon_row(body, icon, color, title, message, detail)
        brow = self._btn_row(body)
        self._fancy(brow, "OK", self._ok).pack(side="right")
        self.bind("<Return>", lambda _: self._ok())
        self.bind("<Escape>", lambda _: self._ok())
        self._center_on_parent()

    def _ok(self):
        self._result = True
        self.destroy()


# ── yes / no ──────────────────────────────────────────────────────────────────

class _YesNoDialog(_Dialog):
    def __init__(self, parent, title, message, *,
                 detail: str | None = None,
                 yes_label: str = "YES", no_label: str = "NO",
                 width: int = 520,
                 yes_primary: bool = True,
                 yes_danger: bool = False):
        super().__init__(parent, title, accent=PALETTE.accent_warn, width=width)
        body = self._body_frame()
        self._icon_row(body, "?", PALETTE.accent_warn, title, message, detail)
        brow = self._btn_row(body)
        self._fancy(brow, no_label, self._no,
                    min_width=110).pack(side="right", padx=(6, 0))
        self._fancy(brow, yes_label, self._yes,
                    primary=yes_primary and not yes_danger,
                    danger=yes_danger,
                    min_width=110).pack(side="right")
        self.bind("<Return>", lambda _: self._yes())
        self.bind("<Escape>", lambda _: self._no())
        self._center_on_parent()

    def _yes(self):
        self._result = True
        self.destroy()

    def _no(self):
        self._result = False
        self.destroy()


# ── yes / no / cancel ─────────────────────────────────────────────────────────

class _YesNoCancelDialog(_Dialog):
    def __init__(self, parent, title, message, *, detail: str | None = None, width: int = 560):
        super().__init__(parent, title, accent=PALETTE.accent_warn, width=width)
        body = self._body_frame()
        self._icon_row(body, "?", PALETTE.accent_warn, title, message, detail)
        brow = self._btn_row(body)
        self._fancy(brow, "CANCEL", self._cancel, min_width=100).pack(side="right", padx=(0, 0))
        self._fancy(brow, "NO", self._no, min_width=100).pack(side="right", padx=(6, 6))
        self._fancy(brow, "YES", self._yes, primary=True, min_width=100).pack(side="right")
        self.bind("<Escape>", lambda _: self._cancel())
        self._center_on_parent()

    def _yes(self):
        self._result = "yes"
        self.destroy()

    def _no(self):
        self._result = "no"
        self.destroy()

    def _cancel(self):
        self._result = "cancel"
        self.destroy()


# ── ask string ────────────────────────────────────────────────────────────────

class _AskStringDialog(_Dialog):
    def __init__(self, parent, title, prompt, *, initial: str = "", width: int = 500):
        super().__init__(parent, title, accent=PALETTE.accent, width=width)
        body = self._body_frame()
        tk.Label(body, text=prompt, bg=PALETTE.bg_void, fg=PALETTE.text_secondary,
                 font=font(10), anchor="w", justify="left",
                 wraplength=width - 44).pack(fill="x", pady=(0, 8))
        self._var = tk.StringVar(value=initial)
        ent = dark_entry(body, textvariable=self._var)
        ent.pack(fill="x", ipady=4)
        ent.focus_set()
        if initial:
            ent.select_range(0, "end")
        brow = self._btn_row(body)
        self._fancy(brow, "CANCEL", self._cancel, min_width=110).pack(side="right", padx=(6, 0))
        self._fancy(brow, "OK", self._ok, primary=True, min_width=110).pack(side="right")
        self.bind("<Return>", lambda _: self._ok())
        self.bind("<Escape>", lambda _: self._cancel())
        self._center_on_parent()

    def _ok(self):
        v = self._var.get().strip()
        if v:
            self._result = v
            self.destroy()

    def _cancel(self):
        self._result = None
        self.destroy()


# ── OOB choice ────────────────────────────────────────────────────────────────

class _OOBChoiceDialog(_Dialog):
    def __init__(self, parent, tag: str, source: str):
        super().__init__(parent, f"OOB DETECTED — {tag}", accent=PALETTE.accent_warn, width=580)
        body = self._body_frame()

        hdr = tk.Frame(body, bg=PALETTE.bg_void)
        hdr.pack(fill="x", pady=(0, 10))
        tk.Label(hdr, text="⚡", bg=PALETTE.bg_void, fg="#d0aa58",
                 font=font(22)).pack(side="left", padx=(0, 14), anchor="n")
        col = tk.Frame(hdr, bg=PALETTE.bg_void)
        col.pack(side="left", fill="x", expand=True)
        tk.Label(col, text=f"EXISTING OOB FILE FOUND FOR {tag}",
                 bg=PALETTE.bg_void, fg=PALETTE.text_primary, font=font(11, "bold"),
                 anchor="w").pack(fill="x")
        tk.Label(col,
                 text=f"A division template file was found in the {source.upper()} folder for this country.",
                 bg=PALETTE.bg_void, fg=PALETTE.text_secondary, font=font(10),
                 anchor="w", justify="left", wraplength=460).pack(fill="x", pady=(5, 0))

        # Recommendation box
        rec = tk.Frame(body, bg="#2e3d22", padx=14, pady=10)
        rec.pack(fill="x", pady=(8, 4))
        tk.Label(rec, text="★  RECOMMENDATION  — Start Fresh",
                 bg="#2e3d22", fg=PALETTE.accent, font=font(9, "bold"), anchor="w").pack(fill="x")
        tk.Label(rec,
                 text="Importing vanilla OOBs brings in equipment IDs and templates that may not match "
                      "your mod's equipment. Starting fresh lets you design divisions precisely for your "
                      "mod's tech tree and equipment roster. You can always reference the original file manually.",
                 bg="#2e3d22", fg=PALETTE.text_secondary, font=font(9), anchor="w",
                 justify="left", wraplength=520).pack(fill="x", pady=(4, 0))

        tk.Frame(body, bg=PALETTE.border, height=1).pack(fill="x", pady=(12, 0))

        brow = self._btn_row(body)
        self._fancy(brow, "CANCEL", self._cancel, min_width=100).pack(side="right", padx=(6, 0))
        self._fancy(brow, "START FRESH  ★", self._fresh, primary=True, min_width=150).pack(side="right", padx=(6, 0))
        self._fancy(brow, "IMPORT EXISTING", self._do_import, min_width=160).pack(side="left")

        self.bind("<Return>", lambda _: self._fresh())
        self.bind("<Escape>", lambda _: self._cancel())
        self._center_on_parent()

    def _do_import(self):
        self._result = "import"
        self.destroy()

    def _fresh(self):
        self._result = "fresh"
        self.destroy()

    def _cancel(self):
        self._result = "cancel"
        self.destroy()


# ── backup warning ────────────────────────────────────────────────────────────

class _BackupWarningDialog(_Dialog):
    def __init__(self, parent):
        super().__init__(parent, "STATEFORGE — BACKUP NOTICE", accent=PALETTE.accent, width=580)
        body = self._body_frame()

        hdr = tk.Frame(body, bg=PALETTE.bg_void)
        hdr.pack(fill="x", pady=(0, 10))
        tk.Label(hdr, text="🛡", bg=PALETTE.bg_void, fg=PALETTE.accent,
                 font=font(22)).pack(side="left", padx=(0, 14), anchor="n")
        col = tk.Frame(hdr, bg=PALETTE.bg_void)
        col.pack(side="left", fill="x", expand=True)
        tk.Label(col, text="AUTOMATIC FILE SAFETY",
                 bg=PALETTE.bg_void, fg=PALETTE.text_primary, font=font(12, "bold"),
                 anchor="w").pack(fill="x")
        tk.Label(col,
                 text="StateForge backs up every mod file it touches before writing.",
                 bg=PALETTE.bg_void, fg=PALETTE.text_secondary, font=font(10),
                 anchor="w").pack(fill="x", pady=(5, 0))

        rules = [
            ("BACKUPS", f"Written to  .stateforge_backups/  inside your mod folder — "
                        "never placed next to live HOI4 script files."),
            ("GAME FILES", "HOI4 game files are NEVER modified. StateForge only writes "
                           "to your mod folder using copy-on-write overrides."),
            ("RECOMMENDATION", "Keep your own external backups of anything critical. "
                               "StateForge is safe but no tool is a substitute for version control."),
        ]
        for label, text in rules:
            row = tk.Frame(body, bg="#2e3d22", padx=12, pady=8)
            row.pack(fill="x", pady=(4, 0))
            tk.Label(row, text=label, bg="#2e3d22",
                     fg=PALETTE.accent, font=font(8, "bold"), anchor="w", width=16).pack(side="left")
            tk.Label(row, text=text, bg="#2e3d22",
                     fg=PALETTE.text_secondary, font=font(9), anchor="w",
                     justify="left", wraplength=430).pack(side="left", fill="x", expand=True)

        brow = self._btn_row(body)
        self._fancy(brow, "I UNDERSTAND — DON'T SHOW AGAIN", self._ack,
                    primary=True, min_width=280).pack(side="right")
        self.bind("<Return>", lambda _: self._ack())
        self._center_on_parent()

    def _ack(self):
        self._result = True
        self.destroy()


# ── public API ────────────────────────────────────────────────────────────────

def _run(parent: tk.Widget, dlg: _Dialog):
    """Block until dlg is closed, return its result."""
    parent.wait_window(dlg)
    return dlg.result


def show_info(parent: tk.Widget, title: str, message: str,
              *, detail: str | None = None) -> None:
    _run(parent, _SimpleDialog(parent, title, message, kind="info", detail=detail))


def show_success(parent: tk.Widget, title: str, message: str,
                 *, detail: str | None = None) -> None:
    _run(parent, _SimpleDialog(parent, title, message, kind="success", detail=detail))


def show_warning(parent: tk.Widget, title: str, message: str,
                 *, detail: str | None = None) -> None:
    _run(parent, _SimpleDialog(parent, title, message, kind="warning", detail=detail))


def show_error(parent: tk.Widget, title: str, message: str,
               *, detail: str | None = None) -> None:
    _run(parent, _SimpleDialog(parent, title, message, kind="error", detail=detail))


def show_yesno(parent: tk.Widget, title: str, message: str, *,
               detail: str | None = None,
               yes_label: str = "YES", no_label: str = "NO",
               yes_primary: bool = True, yes_danger: bool = False) -> bool:
    dlg = _YesNoDialog(parent, title, message, detail=detail,
                       yes_label=yes_label, no_label=no_label,
                       yes_primary=yes_primary, yes_danger=yes_danger)
    return bool(_run(parent, dlg))


def show_yesno_cancel(parent: tk.Widget, title: str, message: str,
                      *, detail: str | None = None) -> str:
    """Returns 'yes', 'no', or 'cancel'."""
    dlg = _YesNoCancelDialog(parent, title, message, detail=detail)
    return _run(parent, dlg) or "cancel"


def ask_string(parent: tk.Widget, title: str, prompt: str,
               *, initial: str = "") -> str | None:
    dlg = _AskStringDialog(parent, title, prompt, initial=initial)
    return _run(parent, dlg)


def show_oob_choice(parent: tk.Widget, tag: str, source: str) -> str:
    """Show the 'import / start fresh / cancel' dialog for existing OOBs.
    Returns 'import', 'fresh', or 'cancel'.
    """
    dlg = _OOBChoiceDialog(parent, tag, source)
    return _run(parent, dlg) or "cancel"


def show_backup_warning(parent: tk.Widget) -> bool:
    """Show the one-time backup notice. Returns True if acknowledged."""
    dlg = _BackupWarningDialog(parent)
    return bool(_run(parent, dlg))
