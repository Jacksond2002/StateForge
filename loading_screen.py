"""
loading_screen.py

StateForge startup splash + blocking loading screen.
HOI4 parchment-and-military aesthetic throughout — no sci-fi elements.
"""

from __future__ import annotations
import queue
import threading
import traceback
import tkinter as tk
from typing import Callable, Any

from ui_theme import PALETTE, font, apply_window_chrome, bring_to_front, load_logo_photo, HelpBox


# ── Palette ────────────────────────────────────────────────────────────────────
_BG          = "#19180f"    # near-black warm brown
_PANEL       = "#2b2d20"    # aged wood
_PANEL_DARK  = "#24271b"    # topbar / window chrome
_BORDER      = "#6d5a38"    # dark border
_PARCH       = "#d8c7a7"    # parchment
_ACCENT      = "#b99045"    # primary gold
_ACCENT_DIM  = "#806334"    # dim gold
_ACCENT_GLOW = "#d0aa58"    # bright gold
_GRID        = "#3b3b29"    # dark wood divider
_TEXT_LIGHT  = "#efe6c9"    # warm cream
_TEXT_DIM    = "#8b7b58"    # muted
_TEXT_DARK   = "#241d12"    # dark (on parchment)


def _draw_hoi4_frame(canvas: tk.Canvas, x1: int, y1: int, x2: int, y2: int,
                     fill: str = _PANEL):
    """Draw a HOI4-style double-bordered panel frame on a canvas."""
    # Outer dark border
    canvas.create_rectangle(x1, y1, x2, y2, fill=fill, outline=_BORDER, width=2)
    # Inner accent border
    m = 5
    canvas.create_rectangle(x1 + m, y1 + m, x2 - m, y2 - m,
                             fill="", outline=_ACCENT_DIM, width=1)
    # Corner ornaments
    s = 5
    for cx, cy in [(x1 + m, y1 + m), (x2 - m, y1 + m),
                   (x1 + m, y2 - m), (x2 - m, y2 - m)]:
        canvas.create_rectangle(cx - s, cy - s, cx + s, cy + s,
                                 fill=_ACCENT_DIM, outline=_GRID, width=1)


# ── Official logo badge (splash/loading decoration) ──────────────────────────

class _StarCanvas(tk.Canvas):
    """Logo badge using assets/logo.transparent.png."""

    def __init__(self, parent: tk.Widget, size: int, bg: str = _PANEL_DARK):
        super().__init__(parent, width=size, height=size,
                         bg=bg, highlightthickness=0)
        self._size = size
        self._bg = bg
        self._photo = None

    def start(self):
        self._draw()
        return self

    def stop(self):
        pass

    def _draw(self):
        self.delete("all")
        s = self._size
        self.create_rectangle(0, 0, s, s, fill=self._bg, outline="")
        self._photo = load_logo_photo(s - 4, s - 4, master=self)
        if self._photo is not None:
            self.create_image(s // 2, s // 2, image=self._photo, anchor="center")
        else:
            self.create_text(s // 2, s // 2, text="SF", fill=_ACCENT,
                             font=font(max(8, s // 5), "bold"))


# ── Splash screen ─────────────────────────────────────────────────────────────

class SplashScreen:
    """
    HOI4-style startup splash shown while icon and modules load.
    Dark parchment-military aesthetic: no hex grid, no scan lines.
    """

    def __init__(self, on_done: Callable[[], None]):
        self._done = False
        self.on_done = on_done
        self._progress = 0.0

        self.root = tk.Tk()
        self.root.overrideredirect(True)
        self.root.configure(bg=_PANEL_DARK)
        self.root.attributes("-topmost", True)

        W, H = 620, 300
        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        self.root.geometry(f"{W}x{H}+{(sw - W) // 2}+{(sh - H) // 2}")

        # Gold border shell
        shell = tk.Frame(self.root, bg=_ACCENT_DIM, padx=2, pady=2)
        shell.pack(fill="both", expand=True)

        inner = tk.Frame(shell, bg=_PANEL_DARK)
        inner.pack(fill="both", expand=True)

        # Gold accent top bar
        tk.Frame(inner, bg=_ACCENT, height=3).pack(fill="x")

        # Body
        body = tk.Frame(inner, bg=_PANEL_DARK)
        body.pack(fill="both", expand=True, padx=28, pady=22)

        # Left: official logo
        left = tk.Frame(body, bg=_PANEL_DARK)
        left.pack(side="left", padx=(0, 24))
        star = _StarCanvas(left, size=170, bg=_PANEL_DARK)
        star.pack()
        star.start()
        self._star = star

        # Right: loading content
        right = tk.Frame(body, bg=_PANEL_DARK)
        right.pack(side="left", fill="both", expand=True)

        tk.Label(right, text="INITIALISING", bg=_PANEL_DARK, fg=_ACCENT,
                 font=("Segoe UI", 13, "bold"), anchor="w").pack(anchor="w", pady=(18, 20))

        # Status text
        self._status_lbl = tk.Label(right, text="Initialising…",
                                     bg=_PANEL_DARK, fg=_TEXT_LIGHT,
                                     font=("Segoe UI", 10), anchor="w")
        self._status_lbl.pack(anchor="w", fill="x")

        # HOI4-style progress bar
        bar_wrap = tk.Frame(right, bg=_ACCENT_DIM, pady=1)
        bar_wrap.pack(fill="x", pady=(10, 0))
        bar_track = tk.Frame(bar_wrap, bg=_GRID, height=10)
        bar_track.pack(fill="x", padx=1)
        bar_track.pack_propagate(False)
        self._bar = tk.Frame(bar_track, bg="#7fa05a", height=10)
        self._bar.place(relx=0, rely=0, relwidth=0.12, relheight=1)

        self._canvas = None  # kept for dismiss() compatibility

    def update_status(self, msg: str):
        try:
            self._status_lbl.configure(text=msg)
            self.root.update_idletasks()
        except tk.TclError:
            pass

    def dismiss(self):
        if self._done:
            return
        self._done = True
        if self._star is not None:
            self._star.stop()
        try:
            self.root.destroy()
        except tk.TclError:
            pass
        self.on_done()


# ── Result holder ─────────────────────────────────────────────────────────────

class LoadingCancelled(Exception):
    """Raised inside worker callbacks when the user presses Cancel."""


class _ResultHolder:
    def __init__(self):
        self.result: Any = None
        self.error: Exception | None = None
        self.traceback_text: str | None = None
        self.cancelled: bool = False


# ── Blocking loading screen ───────────────────────────────────────────────────

class LoadingScreen:
    """
    HOI4-style blocking loading dialog shown during heavy operations.
    Dark parchment-military aesthetic: gold progress bar, no sci-fi elements.
    """

    def __init__(self, parent_root: tk.Widget, title: str,
                 hint: str | None = None, cancellable: bool = True):
        self.parent_root = parent_root
        self.hint_text = hint
        self.cancellable = cancellable
        self.cancel_requested = False
        self._progress_fraction: float | None = 0.0
        self._pulse_offset = 0

        self.window = tk.Toplevel(parent_root)
        try:
            apply_window_chrome(self.window, title)
        except Exception:
            pass
        self.window.geometry("640x320")
        self.window.resizable(False, False)
        self.window.protocol(
            "WM_DELETE_WINDOW",
            self.request_cancel if cancellable else (lambda: None),
        )
        self._build_ui(title)
        bring_to_front(self.window)
        try:
            self.window.grab_set()
        except tk.TclError:
            pass

    def _build_ui(self, title: str):
        W, H = 640, 320
        self.window.configure(bg=_PANEL_DARK)

        # Outer shell (gold border)
        shell = tk.Frame(self.window, bg=_ACCENT_DIM, padx=2, pady=2)
        shell.pack(fill="both", expand=True)

        inner = tk.Frame(shell, bg=_PANEL_DARK)
        inner.pack(fill="both", expand=True)

        # Gold accent top bar
        tk.Frame(inner, bg=_ACCENT, height=3).pack(fill="x")

        # Body
        body = tk.Frame(inner, bg=_PANEL_DARK, padx=28, pady=22)
        body.pack(fill="both", expand=True)

        # Top: official logo + operation title
        top_row = tk.Frame(body, bg=_PANEL_DARK)
        top_row.pack(fill="x", pady=(0, 14))

        star = _StarCanvas(top_row, size=82, bg=_PANEL_DARK)
        star.pack(side="left", padx=(0, 16))
        star.start()
        self._star = star

        title_col = tk.Frame(top_row, bg=_PANEL_DARK)
        title_col.pack(side="left", fill="x", expand=True)
        tk.Label(title_col, text=title.upper(), bg=_PANEL_DARK, fg=_ACCENT,
                 font=("Segoe UI", 13, "bold"), anchor="w").pack(anchor="w")

        # Separator
        tk.Frame(body, bg=_GRID, height=1).pack(fill="x", pady=(0, 12))

        # Status text
        self.status_lbl = tk.Label(body, text="Starting…",
                                    bg=_PANEL_DARK, fg=_TEXT_LIGHT,
                                    font=("Segoe UI", 10),
                                    anchor="w", justify="left", wraplength=560)
        self.status_lbl.pack(anchor="w", fill="x", pady=(0, 12))

        # HOI4-style progress bar (gold fill on dark track)
        bar_wrap = tk.Frame(body, bg=_ACCENT_DIM, pady=1)
        bar_wrap.pack(fill="x", pady=(0, 10))
        bar_track = tk.Frame(bar_wrap, bg=_GRID, height=18)
        bar_track.pack(fill="x", padx=1)
        bar_track.pack_propagate(False)
        self.bar_canvas = tk.Canvas(bar_track, bg=_GRID, highlightthickness=0, height=18)
        self.bar_canvas.pack(fill="both", expand=True)

        # Hint text
        hint = (self.hint_text or
                "StateForge shows live progress instead of appearing frozen.")
        HelpBox(
            body,
            "Operation note",
            hint,
            bg=_PANEL_DARK,
            wraplength=540,
            compact=True,
        ).pack(anchor="w", fill="x")

        # Bottom row: cancel button (HOI4 style)
        bottom = tk.Frame(body, bg=_PANEL_DARK)
        bottom.pack(fill="x", pady=(10, 0))

        if self.cancellable:
            self.cancel_btn = tk.Label(
                bottom, text="✕  CANCEL",
                bg=PALETTE.btn_olive, fg=PALETTE.accent_danger_bright,
                font=font(9, "bold"), padx=16, pady=6,
                cursor="hand2", relief="flat",
            )
            self.cancel_btn.pack(side="right")
            self.cancel_btn.bind("<Button-1>", lambda _: self.request_cancel())
            self.cancel_btn.bind("<Enter>",
                                  lambda _: self.cancel_btn.configure(bg=PALETTE.btn_olive_hover))
            self.cancel_btn.bind("<Leave>",
                                  lambda _: self.cancel_btn.configure(bg=PALETTE.btn_olive))
        else:
            self.cancel_btn = tk.Label(bottom, text="", bg=_PANEL_DARK)
            self.cancel_btn.pack(side="right")

        self.window.after(55, self._draw_bar)

    def request_cancel(self):
        if not self.cancellable:
            return
        self.cancel_requested = True
        self.status_lbl.config(text="Cancelling at the next safe checkpoint…")
        try:
            self.cancel_btn.configure(text="CANCELLING…",
                                       bg=_PANEL_DARK, fg=_TEXT_DIM, cursor="arrow")
        except tk.TclError:
            pass

    def _draw_bar(self):
        try:
            self.bar_canvas.delete("all")
            w = max(1, self.bar_canvas.winfo_width())
            h = max(1, self.bar_canvas.winfo_height())

            # Track background
            self.bar_canvas.create_rectangle(0, 0, w, h, fill=_GRID, outline="")

            if self.cancel_requested:
                self.bar_canvas.create_rectangle(0, 0, w, h,
                                                  fill="#5d2a1f", outline="")
            elif self._progress_fraction is None:
                # Pulse mode
                sw = max(24, w // 4)
                x = self._pulse_offset % (w + sw) - sw
                self.bar_canvas.create_rectangle(x, 1, x + sw, h - 1,
                                                  fill="#7fa05a", outline="")
                # Leading glow
                self.bar_canvas.create_rectangle(
                    max(0, x + sw - 8), 1, min(w, x + sw + 4), h - 1,
                    fill="#7fa05a", outline=""
                )
                self._pulse_offset += 16
            else:
                fw = int(w * max(0.0, min(1.0, self._progress_fraction)))
                if fw > 0:
                    self.bar_canvas.create_rectangle(0, 1, fw, h - 1,
                                                      fill="#7fa05a", outline="")
                    # Bright leading edge
                    self.bar_canvas.create_rectangle(
                        max(0, fw - 8), 1, fw + 3, h - 1,
                        fill="#7fa05a", outline=""
                    )
                    # Segment ticks for visual interest
                    seg_w = max(40, w // 12)
                    for seg_x in range(seg_w, fw, seg_w):
                        self.bar_canvas.create_rectangle(
                            seg_x, 1, seg_x + 2, h - 1,
                            fill="#5f7b3d", outline=""
                        )

            self.window.after(55, self._draw_bar)
        except tk.TclError:
            pass

    def update_progress(self, message: str, fraction: float | None):
        if self.cancel_requested:
            return
        try:
            self.status_lbl.config(text=message)
        except tk.TclError:
            pass
        self._progress_fraction = fraction

    def close(self):
        try:
            if hasattr(self, "_star"):
                self._star.stop()
        except Exception:
            pass
        try:
            self.window.grab_release()
        except tk.TclError:
            pass
        try:
            self.window.destroy()
        except tk.TclError:
            pass

    @staticmethod
    def run_blocking(
        parent_root: tk.Widget,
        title: str,
        work_fn: Callable[[Callable[[str, float | None], None]], Any],
        hint: str | None = None,
        cancellable: bool = True,
    ) -> "_ResultHolder":
        holder = _ResultHolder()
        screen = LoadingScreen(parent_root, title, hint=hint, cancellable=cancellable)
        msg_queue: queue.Queue = queue.Queue()
        done_event = threading.Event()

        def worker_progress_cb(message: str, fraction: float | None):
            if screen.cancel_requested:
                raise LoadingCancelled("Operation cancelled by user.")
            msg_queue.put(("progress", message, fraction))

        def worker():
            try:
                holder.result = work_fn(worker_progress_cb)
            except LoadingCancelled as exc:
                holder.cancelled = True
                holder.error = exc
                holder.traceback_text = ""
            except Exception as exc:  # noqa: BLE001
                holder.error = exc
                holder.traceback_text = traceback.format_exc()
            finally:
                done_event.set()
                msg_queue.put(("done", None, None))

        threading.Thread(target=worker, daemon=True).start()

        def pump():
            try:
                while True:
                    kind, message, fraction = msg_queue.get_nowait()
                    if kind == "progress":
                        screen.update_progress(message, fraction)
                    elif kind == "done":
                        return
            except queue.Empty:
                pass
            if not done_event.is_set():
                screen.window.after(35, pump)

        screen.window.after(35, pump)

        while not done_event.is_set():
            try:
                parent_root.update()
            except tk.TclError:
                break
            done_event.wait(timeout=0.02)

        try:
            screen.close()
        except tk.TclError:
            pass

        return holder
