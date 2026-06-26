"""
editor_window.py

The main StateForge editor screen, opened after the user clicks
"INITIATE EDITOR" on the setup screen (and after the loading screen finishes
building/loading the real geographic map). Three-panel military editor
HUD layout:

    +----------------+--------------------------------+------------------+
    |  FILE TREE     |          WORLD MAP              |  STATE INFO      |
    |  (left)        |          (center)               |  (right)         |
    |                |   real state border shapes,     |  Selected:       |
    |  mod/          |   traced from provinces.bmp     |  Brandenburg     |
    |   history/     |   click a shape to select it    |                  |
    |    states/     |   -> highlighted border + fill   |  Owner: [GER ]   |
    |     64-...txt  |                                  |  Category: city  |
    |    countries/  |                                  |  Manpower: ...   |
    |   map/         |                                  |  [Save Changes]  |
    +----------------+--------------------------------+------------------+

v3 -- real geography:
    EditorWindow is now constructed with an OPTIONAL pre-built GeoMapData
    (from geo_map_builder.py). If geo data is available, the center panel
    draws each state as its actual traced border polygon(s) on a Canvas,
    colored by current owner/category, with click-to-select via point
    membership testing against the polygon. If geo data is unavailable
    (no provinces.bmp/definition.csv found, or the build failed), the
    panel falls back to the v2 simplified grid so the editor never simply
    breaks -- it just loses the "real map" visual, with a banner
    explaining why.

v2 hardening retained:
    - refresh_all() wraps state discovery so any exception shows a banner
      instead of killing the window.
    - Window explicitly raises/focuses itself on creation (Windows
      Toplevel-behind-parent issue).
    - FancyButton everywhere instead of native tk.Button for guaranteed
      visible text.
"""

from __future__ import annotations
import tkinter as tk
import re
from tkinter import ttk, messagebox
from pathlib import Path

from mod_writer import ModWriter
from map_data import build_state_summaries, grid_dimensions, StateSummary
from state_parser import ParsedState, ParseError
from country_colors import CountryColorResolver, repair_stateforge_partial_colors
from country_creator import CountryCreatorDialog
from country_info import load_country_info
from focus_tree_editor import open_focus_tree_launcher
from event_decision_editor import open_event_decision_launcher
from government_editor import open_government_editor
from oob_editor import open_oob_editor
from menu_editor import open_menu_editor
from start_date_manager import load_start_date_choices
from loading_screen import LoadingScreen
from ui_theme import (
    PALETTE, font, FancyButton, SectionHeader, apply_window_chrome, bring_to_front, log_exception,
    style_stateforge_ttk, dark_entry, dark_listbox, HelpBox, add_tooltip,
)


TILE_SIZE = 46
TILE_PAD = 3


class EditorWindow:
    def __init__(
        self,
        parent_root: tk.Tk,
        game_folder: str,
        mod_folder: str,
        geo_data=None,
        geo_error: str | None = None,
    ):
        self.game_folder = game_folder
        self.mod_folder = mod_folder
        self.mw = ModWriter(game_folder, mod_folder)
        repair_stateforge_partial_colors(mod_folder)
        self.color_resolver = CountryColorResolver(game_folder, mod_folder)

        # Real-map geography, if it was successfully built/loaded before
        # this window was constructed (see stateforge.py's loading-screen
        # flow). None means "use the simplified grid fallback."
        self.geo_data = geo_data
        self.geo_error = geo_error
        self.use_real_map = geo_data is not None

        self.window = tk.Toplevel(parent_root)
        apply_window_chrome(self.window, f"STATEFORGE EDITOR // {Path(mod_folder).name}")
        style_stateforge_ttk(self.window)
        self.window.configure(cursor="left_ptr")
        self.window.geometry("1380x820")
        self.window.minsize(1060, 640)

        self.summaries: list[StateSummary] = []
        self.summary_by_rel: dict[str, StateSummary] = {}
        self.selected_rel: str | None = None
        self.current_parsed: ParsedState | None = None
        self.dirty = False
        self.scan_error: str | None = None
        self.start_date_choices = load_start_date_choices(Path(game_folder), Path(mod_folder))
        self.active_start_date = self.start_date_choices[0].history_date if self.start_date_choices else "1936.1.1"
        self.start_date_var = tk.StringVar()

        # Real-map render state
        self.map_zoom = 1.0
        self.canvas_poly_ids: dict[int, str] = {}  # canvas item id -> relative_path
        self._zoom_settle_after_id = None  # debounce timer for post-zoom full rebuild
        self._redraw_after_id = None  # debounce timer for live field-edit map redraws

        self._build_layout()

        # Make absolutely sure the window is visible and on top BEFORE we
        # do any potentially slow/risky scanning work, so the user sees
        # something immediately rather than a frozen/invisible window.
        bring_to_front(self.window)
        self.window.update_idletasks()

        self.refresh_all()

    # -- layout construction ---------------------------------------------------

    def _build_layout(self):
        accent_strip = tk.Frame(self.window, bg=PALETTE.bg_panel, height=4)
        accent_strip.pack(side="top", fill="x")
        tk.Frame(accent_strip, bg=PALETTE.accent, height=2).pack(fill="x")

        toolbar = tk.Frame(self.window, bg=PALETTE.bg_panel, height=52)
        toolbar.pack(side="top", fill="x")
        toolbar.pack_propagate(False)

        button_strip = tk.Frame(toolbar, bg=PALETTE.bg_panel)
        button_strip.pack(side="left", padx=10, pady=8)

        FancyButton(
            button_strip, text="↻ REFRESH", command=self._refresh_all_with_loader,
            bg=PALETTE.btn_green, fg=PALETTE.btn_green_text, hover_bg=PALETTE.btn_green_hover,
            border_color=PALETTE.btn_green_border, height_px=34, font_size=9, min_width_px=118,
            tooltip="Reload all state summaries, country colors, and file tree entries from disk.",
        ).pack(side="left", padx=(0, 8))

        FancyButton(
            button_strip, text="＋ CREATE COUNTRY", command=self._open_country_creator,
            bg=PALETTE.btn_dark_green, fg=PALETTE.btn_dark_green_text, hover_bg=PALETTE.btn_dark_green_hover,
            border_color=PALETTE.btn_dark_green_border, height_px=34, font_size=9, min_width_px=168,
            tooltip="Create a new country, starting states, politics, colors, and optional starter army.",
        ).pack(side="left", padx=(0, 8))

        FancyButton(
            button_strip, text="FOCUS TREE EDITOR", command=self._open_focus_tree_editor,
            bg=PALETTE.btn_green, fg=PALETTE.btn_green_text, hover_bg=PALETTE.btn_green_hover,
            border_color=PALETTE.btn_green_border, height_px=34, font_size=9, min_width_px=172,
            tooltip="Open the visual focus tree editor and country focus launcher.",
        ).pack(side="left", padx=(0, 8))

        FancyButton(
            button_strip, text="EVENT / DECISION EDITOR", command=self._open_event_decision_editor,
            bg=PALETTE.btn_green, fg=PALETTE.btn_green_text, hover_bg=PALETTE.btn_green_hover,
            border_color=PALETTE.btn_green_border, height_px=34, font_size=9, min_width_px=210,
            tooltip="Open the visual node editor for events, decisions, triggers, actions, and focus hooks.",
        ).pack(side="left", padx=(0, 8))

        FancyButton(
            button_strip, text="GOVERNMENT", command=self._open_government_editor_via_prompt,
            bg=PALETTE.btn_green, fg=PALETTE.btn_green_text, hover_bg=PALETTE.btn_green_hover,
            border_color=PALETTE.btn_green_border, height_px=34, font_size=9, min_width_px=140,
            tooltip="Edit ruling party, elections, and ideology popularity for a selected country.",
        ).pack(side="left", padx=(0, 8))

        FancyButton(
            button_strip, text="OOB EDITOR", command=self._open_oob_editor,
            bg=PALETTE.btn_green, fg=PALETTE.btn_green_text, hover_bg=PALETTE.btn_green_hover,
            border_color=PALETTE.btn_green_border, height_px=34, font_size=9, min_width_px=128,
            tooltip="Design division templates, spawn units, and write country OOB files.",
        ).pack(side="left", padx=(0, 8))

        FancyButton(
            button_strip, text="MENU EDITOR", command=self._open_menu_editor,
            bg=PALETTE.btn_green, fg=PALETTE.btn_green_text, hover_bg=PALETTE.btn_green_hover,
            border_color=PALETTE.btn_green_border, height_px=34, font_size=9, min_width_px=132,
        ).pack(side="left", padx=(0, 8))

        if self.use_real_map:
            FancyButton(
                button_strip, text="RESET VIEW", command=self._reset_map_view,
                bg=PALETTE.btn_green, fg=PALETTE.btn_green_text, hover_bg=PALETTE.btn_green_hover,
                border_color=PALETTE.btn_green_border, height_px=34, font_size=9, min_width_px=118,
                tooltip="Reset the map zoom and pan back to the default view.",
            ).pack(side="left")

        self.unsaved_lbl = tk.Label(toolbar, text="", bg=PALETTE.bg_panel,
                                     fg=PALETTE.accent_warn, font=font(9, "bold"))
        self.unsaved_lbl.pack(side="right", padx=14)

        date_frame = tk.Frame(toolbar, bg=PALETTE.bg_panel)
        date_frame.pack(side="right", padx=(8, 6), pady=6)
        tk.Label(date_frame, text="ACTIVE START DATE", bg=PALETTE.bg_panel,
                 fg=PALETTE.text_dim, font=font(7, "bold")).pack(anchor="e")
        self.start_date_box = ttk.Combobox(
            date_frame,
            textvariable=self.start_date_var,
            values=self._start_date_labels(),
            style="StateForge.TCombobox",
            width=30,
            state="readonly",
        )
        self.start_date_box.pack(anchor="e")
        self.start_date_box.bind("<<ComboboxSelected>>", self._on_start_date_changed)
        self._sync_start_date_label()

        mode_frame = tk.Frame(toolbar, bg=PALETTE.bg_panel)
        mode_frame.pack(side="right", padx=(8, 4))
        map_mode_text = "REAL MAP" if self.use_real_map else "SIMPLIFIED GRID"
        map_mode_color = PALETTE.accent if self.use_real_map else PALETTE.accent_warn
        tk.Label(mode_frame, text=f"● {map_mode_text}", bg=PALETTE.bg_panel,
                 fg=map_mode_color, font=font(9, "bold")).pack(anchor="e")
        tk.Label(mode_frame, text=f"MOD: {Path(self.mod_folder).name}", bg=PALETTE.bg_panel,
                 fg=PALETTE.text_dim, font=font(8)).pack(anchor="e")

        body = tk.Frame(self.window, bg=PALETTE.bg_void)
        body.pack(side="top", fill="both", expand=True)

        paned = tk.PanedWindow(
            body, orient="horizontal", sashrelief="flat", sashwidth=4,
            bg=PALETTE.border, bd=0,
        )
        paned.pack(fill="both", expand=True)

        self.tree_frame = self._build_tree_panel(paned)
        self.map_frame = self._build_map_panel(paned)
        self.info_frame = self._build_info_panel(paned)

        paned.add(self.tree_frame, minsize=240, width=280)
        paned.add(self.map_frame, minsize=480, width=760)
        paned.add(self.info_frame, minsize=340, width=390)

        console_frame = tk.Frame(self.window, bg=PALETTE.border, height=58)
        console_frame.pack(side="bottom", fill="x")
        console_frame.pack_propagate(False)
        self.editor_console = tk.Text(
            console_frame, height=3, bg="#19180f", fg=PALETTE.text_secondary,
            insertbackground=PALETTE.accent, relief="flat", borderwidth=0,
            highlightthickness=0, font=font(9), wrap="word",
        )
        self.editor_console.pack(fill="both", expand=True, padx=1, pady=1)
        self.editor_console.configure(state="disabled")
        self._editor_status("Ready. Select a state, create a country, or edit cores/claims.")

    def _start_date_labels(self) -> list[str]:
        return [choice.label for choice in self.start_date_choices]

    def _sync_start_date_label(self):
        for choice in self.start_date_choices:
            if choice.history_date == self.active_start_date:
                self.start_date_var.set(choice.label)
                return
        self.start_date_var.set(self.active_start_date)

    def _on_start_date_changed(self, _event=None):
        label = self.start_date_var.get()
        choice = next((c for c in self.start_date_choices if c.label == label), None)
        if choice is None or choice.history_date == self.active_start_date:
            return
        if self.dirty:
            proceed = messagebox.askyesno(
                "Unsaved Changes",
                "Changing start date reloads the map and discards unsaved edits. Continue?"
            )
            if not proceed:
                self._sync_start_date_label()
                return
        self.active_start_date = choice.history_date
        self.dirty = False
        self.unsaved_lbl.config(text="")
        self.current_parsed = None
        self.selected_rel = None
        self._editor_status(
            f"Active start date set to {choice.history_date}. Map edits now read/write dated history blocks for this date."
        )
        self.refresh_all()

    # -- left: file tree --------------------------------------------------------

    def _build_tree_panel(self, parent) -> tk.Frame:
        frame = tk.Frame(parent, bg=PALETTE.bg_panel)

        SectionHeader(frame, "Mod contents", bg=PALETTE.bg_panel).pack(fill="x", padx=10, pady=(10, 6))
        HelpBox(
            frame,
            "File tree",
            "This shows the mod folder on disk. State files under history/states can be selected here or by clicking the map.",
            bg=PALETTE.bg_panel,
            wraplength=230,
            compact=True,
        ).pack(fill="x", padx=8, pady=(0, 8))

        tree_wrap = tk.Frame(frame, bg=PALETTE.border)
        tree_wrap.pack(fill="both", expand=True, padx=8, pady=(0, 8))
        tree_wrap.grid_rowconfigure(0, weight=1)
        tree_wrap.grid_columnconfigure(0, weight=1)

        self.tree = ttk.Treeview(tree_wrap, show="tree", style="StateForge.Treeview")
        tree_scroll = ttk.Scrollbar(tree_wrap, orient="vertical", command=self.tree.yview,
                                    style="StateForge.Vertical.TScrollbar")
        self.tree.configure(yscrollcommand=tree_scroll.set)
        self.tree.grid(row=0, column=0, sticky="nsew", padx=(1, 0), pady=1)
        tree_scroll.grid(row=0, column=1, sticky="ns", padx=(0, 1), pady=1)
        self.tree.bind("<<TreeviewSelect>>", self._on_tree_select)
        self.tree.configure(cursor="hand2")
        add_tooltip(self.tree, "Select a state file to load its editable owner, manpower, cores, claims, and resources.")

        return frame

    def _populate_tree(self):
        self.tree.delete(*self.tree.get_children())
        mod_root_node = self.tree.insert(
            "", "end", text=Path(self.mod_folder).name, open=True, iid="root"
        )
        try:
            self._insert_directory(mod_root_node, Path(self.mod_folder))
        except OSError as exc:
            self.tree.insert(mod_root_node, "end", text=f"⚠ Could not read folder: {exc}")

    def _insert_directory(self, parent_node: str, dir_path: Path, depth: int = 0):
        if depth > 6 or not dir_path.exists():
            return
        try:
            entries = sorted(dir_path.iterdir(), key=lambda p: (p.is_file(), p.name.lower()))
        except OSError:
            return

        for entry in entries:
            if entry.name.startswith("."):
                continue
            try:
                if entry.is_dir():
                    node = self.tree.insert(parent_node, "end", text=f"▸ {entry.name}",
                                             open=False, iid=str(entry))
                    self._insert_directory(node, entry, depth + 1)
                else:
                    rel = str(entry.relative_to(self.mod_folder)).replace("\\", "/")
                    is_state_file = rel.startswith("history/states/") and entry.suffix == ".txt"
                    icon = "◆" if is_state_file else "▪"
                    self.tree.insert(parent_node, "end", text=f"{icon} {entry.name}",
                                      iid=f"file::{rel}")
            except (OSError, tk.TclError):
                continue

    def _on_tree_select(self, _event=None):
        selection = self.tree.selection()
        if not selection:
            return
        node_id = selection[0]
        if node_id.startswith("file::"):
            rel = node_id[len("file::"):]
            if rel in self.summary_by_rel:
                self.select_state(rel, from_tree=True)

    def _open_country_creator(self):
        """Open the custom country creator dialog.

        The dialog writes new country files into the MOD folder only, then
        refreshes this editor so the newly owned starting states recolor on
        the map immediately.
        """
        if self.dirty:
            proceed = messagebox.askyesno(
                "Unsaved Changes",
                "You have unsaved state edits. Open the country creator anyway and discard those unsaved edits?"
            )
            if not proceed:
                return
            self.dirty = False
            self.unsaved_lbl.config(text="")

        def on_created(_result):
            # CountryColorResolver caches results for speed, so rebuild it
            # after the dialog writes the new per-country color file.
            self.color_resolver = CountryColorResolver(self.game_folder, self.mod_folder)
            self.refresh_all()
            self._editor_status(f"Created {_result.country_name} ({_result.tag}). Map refreshed and starting states recolored.")

        self._editor_status("Opening country creator. New countries are written to the mod folder only.")
        CountryCreatorDialog(
            self.window, self.game_folder, self.mod_folder, self.summaries, on_created=on_created
        )

    def _open_focus_tree_editor(self):
        """Open the separate visual focus-tree editor launcher."""
        self._editor_status("Opening focus tree editor. It lists countries that currently own at least one loaded state.")
        open_focus_tree_launcher(self.window, self.game_folder, self.mod_folder, self.summaries)

    def _open_event_decision_editor(self):
        """Open the separate visual event/decision chain editor launcher."""
        self._editor_status("Opening event / decision editor. It builds no-code focus → event → option → trigger/action chains.")
        open_event_decision_launcher(self.window, self.game_folder, self.mod_folder, self.summaries)

    def _open_oob_editor(self):
        """Open the Order of Battle editor for designing and deploying division templates."""
        self._editor_status("Opening OOB editor. Design division templates and deploy units for any country.")
        open_oob_editor(self.window, self.game_folder, self.mod_folder, self.summaries)

    def _open_menu_editor(self):
        """Open the frontend menu, loading screen, and bookmark editor."""
        self._editor_status("Opening menu editor. Upload frontend art and configure the HOI4 country selection bookmark.")
        open_menu_editor(self.window, self.game_folder, self.mod_folder, self.summaries)

    # -- center: map panel (real geography OR simplified grid fallback) -----------

    def _build_map_panel(self, parent) -> tk.Frame:
        frame = tk.Frame(parent, bg=PALETTE.bg_void)

        header_row = tk.Frame(frame, bg=PALETTE.bg_void)
        header_row.pack(fill="x", padx=10, pady=(10, 6))
        label = "World map — traced from provinces.bmp" if self.use_real_map \
            else "Map — terrain/land overview (simplified)"
        SectionHeader(header_row, label, bg=PALETTE.bg_void).pack(side="left")
        HelpBox(
            frame,
            "Map editing",
            "Left-click selects a state. Drag pans the map. Mouse wheel zooms on the real map. Saving writes a mod override for the selected state only.",
            bg=PALETTE.bg_void,
            wraplength=650,
            compact=True,
        ).pack(fill="x", padx=10, pady=(0, 6))

        self.scan_error_lbl = tk.Label(
            frame, text="", bg=PALETTE.bg_void, fg=PALETTE.accent_danger_bright,
            font=font(9, "bold"), anchor="w", justify="left", wraplength=700
        )
        self.scan_error_lbl.pack(fill="x", padx=10)

        if self.geo_error:
            tk.Label(
                frame, text=f"⚠ Real map unavailable ({self.geo_error}). Showing simplified grid instead.",
                bg=PALETTE.bg_void, fg=PALETTE.accent_warn, font=font(9, "bold"),
                anchor="w", justify="left", wraplength=700
            ).pack(fill="x", padx=10, pady=(0, 4))

        canvas_container = tk.Frame(frame, bg=PALETTE.bg_void)
        canvas_container.pack(fill="both", expand=True, padx=10, pady=(4, 4))

        self.map_canvas = tk.Canvas(canvas_container, bg="#19180f", highlightthickness=1,
                                     highlightbackground=PALETTE.border, cursor="tcross")
        v_scroll = ttk.Scrollbar(canvas_container, orient="vertical", command=self.map_canvas.yview,
                                 style="StateForge.Vertical.TScrollbar")
        h_scroll = ttk.Scrollbar(canvas_container, orient="horizontal", command=self.map_canvas.xview,
                                 style="StateForge.Horizontal.TScrollbar")
        self.map_canvas.configure(yscrollcommand=v_scroll.set, xscrollcommand=h_scroll.set)

        self.map_canvas.grid(row=0, column=0, sticky="nsew")
        v_scroll.grid(row=0, column=1, sticky="ns")
        h_scroll.grid(row=1, column=0, sticky="ew")
        canvas_container.grid_rowconfigure(0, weight=1)
        canvas_container.grid_columnconfigure(0, weight=1)

        # -- click vs. drag-to-pan ------------------------------------------
        # ButtonPress starts a potential pan (scan_mark) AND remembers the
        # press location; if the pointer hasn't moved more than a few
        # pixels by ButtonRelease, it's treated as a click (select state)
        # rather than a pan. This is what makes panning feel like an actual
        # "grab the map and slide it" gesture instead of every press
        # re-selecting whatever's underneath.
        self._press_xy = (0, 0)
        self._did_drag = False
        self.map_canvas.bind("<ButtonPress-1>", self._on_map_press)
        self.map_canvas.bind("<B1-Motion>", self._on_map_drag)
        self.map_canvas.bind("<ButtonRelease-1>", self._on_map_release)
        self.map_canvas.bind("<ButtonRelease-3>", self._on_map_right_click)
        add_tooltip(self.map_canvas, "Click a state to edit it. Drag to pan. Use right-click for map actions when available.")

        if self.use_real_map:
            # Smooth scroll-wheel zoom, centered on the cursor position so
            # the point under the mouse stays put -- the natural feel
            # people expect from map apps.
            self.map_canvas.bind("<MouseWheel>", self._on_map_zoom)       # Windows
            self.map_canvas.bind("<Button-4>", self._on_map_zoom)        # Linux scroll up
            self.map_canvas.bind("<Button-5>", self._on_map_zoom)        # Linux scroll down
            # Middle-mouse-drag is a common alternate pan gesture in map
            # tools, offered alongside left-drag for people who want to
            # reserve left-click purely for selection.
            self.map_canvas.bind("<ButtonPress-2>", self._on_map_press)
            self.map_canvas.bind("<B2-Motion>", self._on_map_drag)
            self.map_canvas.bind("<ButtonRelease-2>", self._on_map_release)

        legend = tk.Frame(frame, bg=PALETTE.bg_void)
        legend.pack(fill="x", padx=10, pady=(2, 10))
        legend_text = (
            "Click a state to select it  ·  color = owner's country color  ·  bright outline = selected"
            + ("  ·  scroll to zoom  ·  drag to pan" if self.use_real_map else "")
        )
        tk.Label(legend, text=legend_text, bg=PALETTE.bg_void, fg=PALETTE.text_dim,
                 font=font(8)).pack(side="left")

        return frame

    # -- color resolution: real country color, falling back to category --------

    def _fill_color_for(self, summary: StateSummary) -> str:
        """Real owner-country color if known, else the existing
        category-based placeholder color (e.g. for a load error, an
        unrecognized/custom tag with no color data, or "---" no-owner).
        """
        if summary.load_error:
            return summary.fill_color  # NO_DATA_COLOR -- keep error tiles visually distinct
        if summary.owner and summary.owner not in ("---", "???"):
            return self.color_resolver.resolve(summary.owner, fallback=summary.fill_color)
        return summary.fill_color

    # -- real map rendering -----------------------------------------------------

    def _draw_real_map(self):
        """Full rebuild of every state polygon from contour data.

        Called for selection changes, owner/category edits, and refresh --
        NOT for zooming (which uses the much cheaper canvas.scale()
        transform and never calls this). Since this clears and recreates
        every canvas item, the current scroll position (set by panning)
        would otherwise reset to the top-left on every single click. We
        capture the view as fractions before clearing and restore it
        after, so clicking a state to select it never yanks the map back
        to its starting position.
        """
        # xview()/yview() return (first_fraction, last_fraction) of the
        # scrollregion currently visible -- saving "first" is enough to
        # restore the same scroll position after rebuilding.
        try:
            view_x_frac = self.map_canvas.xview()[0]
            view_y_frac = self.map_canvas.yview()[0]
        except tk.TclError:
            view_x_frac, view_y_frac = 0.0, 0.0

        self.map_canvas.delete("all")
        self.canvas_poly_ids.clear()

        geo = self.geo_data
        if geo is None:
            return

        scaled_w = max(1, int(geo.preview_width * self.map_zoom))
        scaled_h = max(1, int(geo.preview_height * self.map_zoom))
        self.map_canvas.configure(scrollregion=(0, 0, scaled_w, scaled_h))

        for rel_path, summary in self.summary_by_rel.items():
            state_geo = geo.state_for_relpath(rel_path)
            if state_geo is None or not state_geo.contours_preview:
                continue

            is_selected = rel_path == self.selected_rel
            fill = self._fill_color_for(summary)
            outline = PALETTE.accent_glow if is_selected else "#19180f"
            width = 3 if is_selected else 1

            for contour in state_geo.contours_preview:
                if len(contour) < 3:
                    continue
                flat_points = []
                for (x, y) in contour:
                    flat_points.append(x * self.map_zoom)
                    flat_points.append(y * self.map_zoom)

                item_id = self.map_canvas.create_polygon(
                    *flat_points, fill=fill, outline=outline, width=width,
                    tags=(f"poly::{rel_path}", "poly_shape")
                )
                self.canvas_poly_ids[item_id] = rel_path

            if is_selected:
                cx, cy = state_geo.centroid_preview
                self.map_canvas.create_text(
                    cx * self.map_zoom, cy * self.map_zoom,
                    text=summary.owner, fill=PALETTE.text_primary,
                    font=("Segoe UI", max(8, int(11 * self.map_zoom)), "bold"),
                    tags=("poly_marker",),
                )


        # Restore the pre-rebuild scroll position (see docstring above).
        self.map_canvas.xview_moveto(view_x_frac)
        self.map_canvas.yview_moveto(view_y_frac)

    def _on_map_press(self, event):
        """Start of either a click (select) or a drag (pan) -- we don't
        know which yet, so just remember where the press happened and
        prime the canvas for a possible scan-drag.
        """
        self._press_xy = (event.x, event.y)
        self._did_drag = False
        self.map_canvas.scan_mark(event.x, event.y)

    def _on_map_drag(self, event):
        """Pan the view by dragging. Uses Canvas.scan_dragto, which scrolls
        the existing canvas content directly (no per-item recompute), so
        this stays smooth even with hundreds of polygons on screen.
        """
        px, py = self._press_xy
        if abs(event.x - px) > 3 or abs(event.y - py) > 3:
            self._did_drag = True
        self.map_canvas.scan_dragto(event.x, event.y, gain=1)

    def _on_map_release(self, event):
        """If the pointer never moved more than a few pixels, treat this
        as a click (select whatever's under the cursor) rather than the
        end of a pan. This is what lets click-to-select and drag-to-pan
        coexist on the same mouse button without fighting each other.
        """
        if not self._did_drag:
            self._select_state_at(event.x, event.y)
        self._did_drag = False

    def _state_rel_at(self, screen_x: int, screen_y: int) -> str | None:
        """Return the state relative path under a canvas coordinate, or None for ocean/empty space."""
        x = self.map_canvas.canvasx(screen_x)
        y = self.map_canvas.canvasy(screen_y)
        items = self.map_canvas.find_overlapping(x, y, x, y)
        for item in reversed(items):
            if self.use_real_map and item in self.canvas_poly_ids:
                return self.canvas_poly_ids[item]
            tags = self.map_canvas.gettags(item)
            for tag in tags:
                if tag.startswith("tile::") or tag.startswith("poly::"):
                    return tag.split("::", 1)[1]
        return None

    def _select_state_at(self, screen_x: int, screen_y: int):
        rel = self._state_rel_at(screen_x, screen_y)
        if rel:
            self.select_state(rel, from_tree=False)
        else:
            self._deselect_state_from_map()

    def _deselect_state_from_map(self):
        """Ocean/empty click behavior: clear the current state selection."""
        if self.dirty:
            proceed = messagebox.askyesno(
                "Unsaved Changes",
                "You have unsaved changes to the current state. Discard them and deselect?"
            )
            if not proceed:
                return
        self.selected_rel = None
        self.current_parsed = None
        self.dirty = False
        self.unsaved_lbl.config(text="")
        self._show_empty_info()
        self._draw_map()
        self._editor_status("Selection cleared. Ocean/empty map click detected.")

    def _on_map_right_click(self, event):
        rel = self._state_rel_at(event.x, event.y)
        if not rel:
            self._deselect_state_from_map()
            return
        if rel != self.selected_rel:
            self.select_state(rel, from_tree=False)
        self._show_country_info_popup(event, rel)

    def _show_country_info_popup(self, event, relative_path: str):
        summary = self.summary_by_rel.get(relative_path)
        if not summary:
            return
        tag = (summary.owner or "---").upper()
        try:
            info = load_country_info(self.game_folder, self.mod_folder, tag, self.summaries, self.mw)
        except Exception as exc:  # noqa: BLE001
            log_exception(f"Loading country info for {tag}", exc)
            self._editor_status(f"Could not load country info for {tag}: {type(exc).__name__}: {exc}", error=True)
            return

        old_popup = getattr(self, "_country_popup", None)
        if old_popup is not None:
            try:
                old_popup.destroy()
            except tk.TclError:
                pass

        popup = tk.Toplevel(self.window)
        self._country_popup = popup
        popup.overrideredirect(True)
        popup.configure(bg=PALETTE.border)
        popup.geometry(f"360x360+{event.x_root + 12}+{event.y_root + 12}")
        outer = tk.Frame(popup, bg=PALETTE.border)
        outer.pack(fill="both", expand=True)
        body = tk.Frame(outer, bg=PALETTE.bg_panel, padx=12, pady=12)
        body.pack(fill="both", expand=True, padx=1, pady=1)

        header = tk.Frame(body, bg=PALETTE.bg_panel)
        header.pack(fill="x")
        swatch = tk.Frame(header, bg=self._fill_color_for(summary), width=54, height=34, highlightthickness=1,
                          highlightbackground=PALETTE.border_bright)
        swatch.pack(side="left", padx=(0, 10))
        swatch.pack_propagate(False)
        tk.Label(swatch, text=tag, bg=self._fill_color_for(summary), fg="#19180f",
                 font=font(9, "bold")).pack(expand=True)
        title_col = tk.Frame(header, bg=PALETTE.bg_panel)
        title_col.pack(side="left", fill="x", expand=True)
        tk.Label(title_col, text=f"{info.name} ({info.tag})", bg=PALETTE.bg_panel, fg=PALETTE.text_primary,
                 font=font(12, "bold"), anchor="w", wraplength=250, justify="left").pack(fill="x")
        tk.Label(title_col, text=f"Ideology: {info.ideology}", bg=PALETTE.bg_panel, fg=PALETTE.text_secondary,
                 font=font(9), anchor="w").pack(fill="x")

        tk.Frame(body, bg=PALETTE.border, height=1).pack(fill="x", pady=10)

        details = [
            ("State", f"{summary.name} · ID {summary.state_id}"),
            ("Flag", info.flag_status),
            ("Political Power", f"{info.political_power:,}"),
            ("Command Power", f"{info.command_power:,}"),
            ("State Manpower", f"{info.total_state_manpower:,}"),
            ("Owned States", f"{info.owned_states:,}"),
            ("XP", f"Army {info.army_xp} · Navy {info.navy_xp} · Air {info.air_xp}"),
        ]
        for label, value in details:
            row = tk.Frame(body, bg=PALETTE.bg_panel)
            row.pack(fill="x", pady=2)
            tk.Label(row, text=label.upper(), bg=PALETTE.bg_panel, fg=PALETTE.text_dim,
                     font=font(8, "bold"), width=16, anchor="w").pack(side="left")
            tk.Label(row, text=value, bg=PALETTE.bg_panel, fg=PALETTE.text_primary,
                     font=font(9), anchor="w", wraplength=205, justify="left").pack(side="left", fill="x", expand=True)

        tk.Frame(body, bg=PALETTE.border, height=1).pack(fill="x", pady=10)
        tk.Label(body, text=f"Source: {info.source_path}", bg=PALETTE.bg_panel, fg=PALETTE.text_dim,
                 font=font(7), anchor="w", wraplength=320, justify="left").pack(fill="x")

        btns = tk.Frame(body, bg=PALETTE.bg_panel)
        btns.pack(fill="x", pady=(10, 0))
        FancyButton(btns, text="GOVERNMENT", command=lambda: self._open_government_editor(tag, info.name, popup),
                    bg=PALETTE.btn_green, fg=PALETTE.btn_green_text, hover_bg=PALETTE.btn_green_hover,
                    border_color=PALETTE.btn_green_border, height_px=30, font_size=8, min_width_px=110).pack(side="left")
        FancyButton(btns, text="CLOSE", command=popup.destroy, bg=PALETTE.btn_olive, fg=PALETTE.btn_olive_text,
                    hover_bg=PALETTE.btn_olive_hover, border_color=PALETTE.btn_olive_border,
                    height_px=30, font_size=8, min_width_px=86).pack(side="right")
        popup.bind("<FocusOut>", lambda _e: popup.destroy())
        popup.after(50, popup.focus_force)

    def _open_government_editor(self, tag: str, display_name: str, popup: tk.Toplevel | None = None):
        """Open the government/politics editor for an existing country tag.

        Reachable both from the map's right-click country info popup (this
        method) and from the toolbar's GOVERNMENT button (which prompts for
        a tag first since no state needs to be selected there).
        """
        if popup is not None:
            try:
                popup.destroy()
            except tk.TclError:
                pass

        def on_saved(_tag: str):
            self.color_resolver = CountryColorResolver(self.game_folder, self.mod_folder)
            self._editor_status(f"Updated government for {tag}.")

        open_government_editor(
            self.window, self.game_folder, self.mod_folder, tag,
            display_name=display_name, on_saved=on_saved,
        )

    def _open_government_editor_via_prompt(self):
        """Toolbar entry point: ask for a country tag, then open the editor.

        Pre-fills with the currently selected state's owner tag if one is
        selected, since that's the common case (just edited/inspected a
        state, now want to tweak that country's politics).
        """
        default_tag = ""
        if self.selected_rel:
            summary = self.summary_by_rel.get(self.selected_rel)
            if summary:
                default_tag = (summary.owner or "").upper()

        prompt = tk.Toplevel(self.window)
        apply_window_chrome(prompt, "STATEFORGE // SELECT COUNTRY")
        prompt.geometry("360x150")
        prompt.transient(self.window)
        prompt.grab_set()
        tk.Frame(prompt, bg=PALETTE.accent, height=3).pack(fill="x")
        body = tk.Frame(prompt, bg=PALETTE.bg_void, padx=18, pady=16)
        body.pack(fill="both", expand=True)
        tk.Label(body, text="Country tag to edit (e.g. FRA)", bg=PALETTE.bg_void,
                 fg=PALETTE.text_secondary, font=font(9, "bold")).pack(anchor="w", pady=(0, 6))
        tag_var = tk.StringVar(value=default_tag)
        entry = dark_entry(body, textvariable=tag_var)
        entry.pack(fill="x", ipady=4)
        entry.focus_set()

        def confirm(_event=None):
            tag = tag_var.get().strip().upper()
            if not re.fullmatch(r"[A-Z0-9]{2,4}", tag):
                self._editor_status("Enter a valid 2-4 character country tag first.", error=True)
                return
            prompt.destroy()
            self._open_government_editor(tag, tag)

        entry.bind("<Return>", confirm)
        btn_row = tk.Frame(body, bg=PALETTE.bg_void)
        btn_row.pack(fill="x", pady=(12, 0))
        FancyButton(btn_row, text="OPEN", command=confirm, bg=PALETTE.btn_green, fg=PALETTE.btn_green_text,
                    hover_bg=PALETTE.btn_green_hover, border_color=PALETTE.btn_green_border, height_px=34, font_size=9).pack(
            side="left", fill="x", expand=True, padx=(0, 8))
        FancyButton(btn_row, text="CANCEL", command=prompt.destroy, bg=PALETTE.btn_olive, fg=PALETTE.btn_olive_text,
                    hover_bg=PALETTE.btn_olive_hover, border_color=PALETTE.btn_olive_border, height_px=34,
                    font_size=9, min_width_px=100).pack(side="left")
        bring_to_front(prompt)

    def _on_map_zoom(self, event):
        """Smooth, cursor-centered zoom.

        Uses Canvas.scale("all", ...) to transform the EXISTING drawn
        polygons in place rather than recomputing and recreating every
        polygon from contour data on every scroll tick -- that rebuild
        approach is what made zooming feel slow/choppy before. Scaling
        existing canvas items is a fast, native Tk operation regardless of
        how many states are on screen.

        Zooming is centered on the mouse position (the point under the
        cursor stays under the cursor), which is the standard feel for
        map/diagram tools and avoids the view "jumping" on every tick.
        """
        if not self.use_real_map:
            return

        direction = 0
        if getattr(event, "delta", 0) > 0 or getattr(event, "num", None) == 4:
            direction = 1
        elif getattr(event, "delta", 0) < 0 or getattr(event, "num", None) == 5:
            direction = -1
        if direction == 0:
            return

        factor = 1.12 if direction > 0 else (1 / 1.12)
        new_zoom = max(0.15, min(8.0, self.map_zoom * factor))
        actual_factor = new_zoom / self.map_zoom
        if abs(actual_factor - 1.0) < 1e-6:
            return  # already at a zoom clamp limit, nothing to do

        anchor_x = self.map_canvas.canvasx(event.x)
        anchor_y = self.map_canvas.canvasy(event.y)

        # Scale only the polygon shapes live, for a smooth feel during
        # active scrolling. Text labels and override-marker dots are
        # deliberately excluded from this fast path -- canvas.scale()
        # moves their position correctly but does NOT rescale font size or
        # marker radius, so scaling them here would leave them looking
        # wrong-sized relative to the polygons until the next full
        # redraw. Instead we hide them immediately and let the debounced
        # rebuild below recreate them correctly once scrolling settles.
        self.map_canvas.scale("poly_shape", anchor_x, anchor_y, actual_factor, actual_factor)
        self.map_canvas.itemconfigure("poly_marker", state="hidden")
        self.map_zoom = new_zoom

        bbox = self.map_canvas.bbox("poly_shape")
        if bbox:
            pad = 200  # generous margin so panning past the edge still feels natural
            self.map_canvas.configure(scrollregion=(
                bbox[0] - pad, bbox[1] - pad, bbox[2] + pad, bbox[3] + pad
            ))

        # Debounce: only do the more expensive full rebuild (correct text
        # size, marker radius, scrollregion) once scrolling has paused for
        # a moment, rather than on every single wheel tick.
        if self._zoom_settle_after_id is not None:
            try:
                self.window.after_cancel(self._zoom_settle_after_id)
            except (tk.TclError, ValueError):
                pass
        self._zoom_settle_after_id = self.window.after(160, self._on_zoom_settled)

    def _on_zoom_settled(self):
        self._zoom_settle_after_id = None
        if self.use_real_map:
            self._draw_real_map()

    def _reset_map_view(self):
        self.map_zoom = 1.0
        if self.use_real_map:
            self._draw_real_map()
            self.map_canvas.xview_moveto(0)
            self.map_canvas.yview_moveto(0)
        else:
            self._draw_grid_map()

    # -- simplified grid fallback (used if no geo data is available) --------------

    def _draw_grid_map(self):
        self.map_canvas.delete("all")

        if not self.summaries:
            self.map_canvas.create_text(
                20, 20, anchor="nw", fill=PALETTE.text_secondary, font=font(10),
                text="No states found yet in the game or mod folder.\n\n"
                     "Once states exist in the HOI4 game install (or get created\n"
                     "in this mod), they will appear here as clickable tiles."
            )
            return

        rows, cols = grid_dimensions(self.summaries)
        full_w = cols * (TILE_SIZE + TILE_PAD) + TILE_PAD
        full_h = rows * (TILE_SIZE + TILE_PAD) + TILE_PAD
        self.map_canvas.configure(scrollregion=(0, 0, full_w, full_h))

        for summary in self.summaries:
            x0 = TILE_PAD + summary.grid_col * (TILE_SIZE + TILE_PAD)
            y0 = TILE_PAD + summary.grid_row * (TILE_SIZE + TILE_PAD)
            x1 = x0 + TILE_SIZE
            y1 = y0 + TILE_SIZE

            is_selected = summary.relative_path == self.selected_rel
            outline = PALETTE.accent_glow if is_selected else "#19180f"
            width = 3 if is_selected else 1

            self.map_canvas.create_rectangle(
                x0, y0, x1, y1,
                fill=self._fill_color_for(summary), outline=outline, width=width,
                tags=(f"tile::{summary.relative_path}",)
            )
            self.map_canvas.create_text(
                x0 + TILE_SIZE / 2, y0 + TILE_SIZE / 2 - 6,
                text=summary.owner if not summary.load_error else "!!",
                fill="#241d12", font=("Segoe UI", 9, "bold"),
                tags=(f"tile::{summary.relative_path}",)
            )
            self.map_canvas.create_text(
                x0 + TILE_SIZE / 2, y0 + TILE_SIZE / 2 + 12,
                text=str(summary.state_id) if summary.state_id >= 0 else "?",
                fill="#241d12", font=("Segoe UI", 7),
                tags=(f"tile::{summary.relative_path}",)
            )


    def _draw_map(self):
        """Dispatch to whichever render mode is active.

        Note: this does a FULL rebuild (recomputes every polygon from
        contour data). It's used for state-changing redraws (selection
        change, owner edit, refresh) -- NOT for zoom, which uses the much
        cheaper canvas.scale() transform in _on_map_zoom instead.
        """
        if self.use_real_map:
            self._draw_real_map()
        else:
            self._draw_grid_map()

    # -- right: state info panel --------------------------------------------------

    def _build_info_panel(self, parent) -> tk.Frame:
        frame = tk.Frame(parent, bg=PALETTE.bg_panel)

        SectionHeader(frame, "State details", bg=PALETTE.bg_panel).pack(fill="x", padx=10, pady=(10, 8))
        HelpBox(
            frame,
            "State details",
            "Owner, cores, claims, manpower, and category are staged here first. Use Save Changes to write them into the mod folder.",
            bg=PALETTE.bg_panel,
            wraplength=320,
            compact=True,
        ).pack(fill="x", padx=10, pady=(0, 8))

        scroll_wrap = tk.Frame(frame, bg=PALETTE.border)
        scroll_wrap.pack(fill="both", expand=True, padx=10, pady=(0, 10))
        scroll_wrap.grid_rowconfigure(0, weight=1)
        scroll_wrap.grid_columnconfigure(0, weight=1)

        self.info_canvas = tk.Canvas(scroll_wrap, bg=PALETTE.bg_panel, highlightthickness=0, cursor="left_ptr")
        info_scroll = ttk.Scrollbar(scroll_wrap, orient="vertical", command=self.info_canvas.yview,
                                    style="StateForge.Vertical.TScrollbar")
        self.info_canvas.configure(yscrollcommand=info_scroll.set)
        self.info_canvas.grid(row=0, column=0, sticky="nsew", padx=(1, 0), pady=1)
        info_scroll.grid(row=0, column=1, sticky="ns", padx=(0, 1), pady=1)

        self.info_body = tk.Frame(self.info_canvas, bg=PALETTE.bg_panel)
        self._info_window_id = self.info_canvas.create_window((0, 0), window=self.info_body, anchor="nw")
        self.info_body.bind("<Configure>", self._on_info_body_configure)
        self.info_canvas.bind("<Configure>", self._on_info_canvas_configure)
        self.info_canvas.bind("<MouseWheel>", self._on_info_mousewheel)
        self.info_body.bind("<MouseWheel>", self._on_info_mousewheel)

        self._show_empty_info()

        return frame

    def _on_info_body_configure(self, _event=None):
        try:
            self.info_canvas.configure(scrollregion=self.info_canvas.bbox("all"))
        except tk.TclError:
            pass

    def _on_info_canvas_configure(self, event):
        try:
            self.info_canvas.itemconfigure(self._info_window_id, width=event.width)
        except tk.TclError:
            pass

    def _on_info_mousewheel(self, event):
        try:
            self.info_canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")
        except tk.TclError:
            pass


    def _clear_info_body(self):
        for child in self.info_body.winfo_children():
            child.destroy()

    def _show_empty_info(self):
        self._clear_info_body()
        tk.Label(
            self.info_body, bg=PALETTE.bg_panel, fg=PALETTE.text_dim, font=font(10),
            text="Click a state on the map\nor select a file on the left\nto view its details.",
            justify="left"
        ).pack(anchor="nw", pady=20)
        HelpBox(
            self.info_body,
            "Tip",
            "The editor never edits vanilla state files directly. If a vanilla state is saved, StateForge creates a mod override copy first.",
            bg=PALETTE.bg_panel,
            wraplength=300,
            compact=True,
        ).pack(fill="x", padx=8, pady=(0, 10))

    def _render_info_for_state(self):
        self._clear_info_body()
        parsed = self.current_parsed
        if parsed is None:
            self._show_empty_info()
            return

        summary = self.summary_by_rel.get(self.selected_rel)

        tk.Label(self.info_body, text=parsed.name, bg=PALETTE.bg_panel, fg=PALETTE.text_primary,
                 font=font(13, "bold"), anchor="w", wraplength=320, justify="left").pack(fill="x", pady=(0, 2))

        tk.Label(self.info_body, text=f"State ID: {parsed.state_id}", bg=PALETTE.bg_panel,
                 fg=PALETTE.text_secondary, font=font(9), anchor="w").pack(fill="x", pady=(0, 10))
        HelpBox(
            self.info_body,
            "Editing this state",
            "Type the new values, then save. Owner tags should be valid HOI4 tags like FRA, PRE, UKR, or N01.",
            bg=PALETTE.bg_panel,
            wraplength=300,
            compact=True,
        ).pack(fill="x", pady=(0, 10))

        is_override = bool(summary and summary.is_override)
        source_text = "● MOD OVERRIDE (already duplicated)" if is_override \
            else "○ GAME BASELINE (copies to mod on save)"
        source_color = PALETTE.accent if is_override else PALETTE.accent_warn
        tk.Label(self.info_body, text=source_text, bg=PALETTE.bg_panel, fg=source_color,
                 font=font(9, "bold"), anchor="w", wraplength=320, justify="left").pack(fill="x", pady=(0, 14))

        self._add_field_row("Owner", parsed.owner, self._make_owner_setter())
        self._add_field_row("Manpower", str(parsed.manpower), self._make_manpower_setter())
        self._add_field_row("State Category", parsed.state_category, self._make_category_setter())

        tk.Frame(self.info_body, bg=PALETTE.border, height=1).pack(fill="x", pady=12)

        self._add_tag_manager("Cores", parsed.cores, parsed.add_core, parsed.remove_core, parsed.clear_cores)
        self._add_tag_manager("Claims", parsed.claims, parsed.add_claim, parsed.remove_claim, parsed.clear_claims)

        vp_text = ", ".join(f"{pid}: {pts}vp" for pid, pts in parsed.victory_points) or "(none)"
        self._add_readonly_row("Victory Points", vp_text)

        self._add_readonly_row("Provinces", f"{len(parsed.provinces)} provinces")

        buildings = parsed.buildings
        buildings_text = "\n".join(f"  {k}: {v}" for k, v in buildings.items()) if buildings else "  (none)"
        self._add_readonly_row("Buildings", buildings_text, monospace=True)

        resources = parsed.resources
        resources_text = "\n".join(f"  {k}: {v}" for k, v in resources.items()) if resources else "  (none)"
        self._add_readonly_row("Resources", resources_text, monospace=True)

        tk.Frame(self.info_body, bg=PALETTE.border, height=1).pack(fill="x", pady=12)

        FancyButton(
            self.info_body, text="SAVE CHANGES", command=self._save_current_state,
            bg="#26391f", fg=PALETTE.accent_good_bright, hover_bg="#314b29",
            border_color=PALETTE.accent_good, height_px=42,
            tooltip="Write the selected state changes into the mod folder.",
        ).pack(fill="x", pady=(0, 8))

        if is_override:
            FancyButton(
                self.info_body, text="REVERT TO GAME DEFAULT", command=self._revert_current_state,
                bg="#4a2119", fg=PALETTE.accent_danger_bright, hover_bg="#5d2a1f",
                border_color=PALETTE.accent_danger, height_px=36, font_size=9,
                tooltip="Delete the mod override for this state and fall back to the vanilla game file.",
            ).pack(fill="x")

    def _add_field_row(self, label_text: str, value: str, on_commit):
        row = tk.Frame(self.info_body, bg=PALETTE.bg_panel)
        row.pack(fill="x", pady=4)

        tk.Label(row, text=label_text, bg=PALETTE.bg_panel, fg=PALETTE.text_secondary,
                 font=font(9, "bold"), width=13, anchor="w").pack(side="left")

        var = tk.StringVar(value=value)
        entry = dark_entry(row, textvariable=var)
        entry.pack(side="left", fill="x", expand=True, padx=(6, 0), ipady=3)
        add_tooltip(entry, f"Edit {label_text}. This value is staged until Save Changes is pressed.")

        # CRITICAL: commit on every keystroke via a StringVar trace, NOT
        # just on <Return>/<FocusOut>. FancyButton (used for SAVE CHANGES)
        # is built from a tk.Label, and Tk Labels cannot receive keyboard
        # focus -- clicking one fires its own <Button-1> handler but does
        # NOT move focus away from whatever Entry the user was just typing
        # in. That means <FocusOut> never fires when you type a value and
        # then click Save directly, so the typed text never reached
        # current_parsed and Save silently wrote back the OLD value. A
        # StringVar trace fires on every edit regardless of focus changes,
        # so this can't happen no matter how the user gets from typing to
        # clicking Save.
        var.trace_add("write", lambda *_args, v=var, cb=on_commit: cb(v.get()))

        return entry

    def _add_readonly_row(self, label_text: str, value: str, monospace: bool = False):
        row = tk.Frame(self.info_body, bg=PALETTE.bg_panel)
        row.pack(fill="x", pady=4)

        tk.Label(row, text=label_text, bg=PALETTE.bg_panel, fg=PALETTE.text_secondary,
                 font=font(9, "bold"), anchor="w").pack(fill="x")

        tk.Label(row, text=value, bg=PALETTE.bg_panel, fg=PALETTE.text_primary,
                 font=font(9, mono=monospace), anchor="w", justify="left", wraplength=320).pack(fill="x")

    def _add_tag_manager(self, title: str, values: list[str], add_fn, remove_fn, clear_fn):
        panel = tk.Frame(self.info_body, bg=PALETTE.bg_panel_alt, padx=8, pady=8)
        panel.pack(fill="x", pady=(4, 8), padx=(0, 2))

        tk.Label(panel, text=title.upper(), bg=PALETTE.bg_panel_alt, fg=PALETTE.text_secondary,
                 font=font(9, "bold"), anchor="w").pack(fill="x", pady=(0, 5))

        list_wrap = tk.Frame(panel, bg=PALETTE.border)
        list_wrap.pack(fill="x", pady=(0, 6))
        listbox = dark_listbox(list_wrap, height=3)
        listbox.pack(fill="x", padx=1, pady=1)

        def redraw():
            listbox.delete(0, "end")
            current_values = values if self.current_parsed is None else (self.current_parsed.cores if title == "Cores" else self.current_parsed.claims)
            if current_values:
                for tag in current_values:
                    listbox.insert("end", tag)
            else:
                listbox.insert("end", "(none)")

        edit_row = tk.Frame(panel, bg=PALETTE.bg_panel_alt)
        edit_row.pack(fill="x")
        tag_var = tk.StringVar()
        entry = dark_entry(edit_row, textvariable=tag_var, width=6)
        entry.pack(side="left", fill="x", expand=True, ipady=3)
        add_tooltip(entry, f"Type a country tag to add to {title.lower()}.")

        def add_tag():
            tag = tag_var.get().strip().upper()
            if not tag or tag == "(NONE)":
                return
            if not re.fullmatch(r"[A-Z0-9_]{2,4}", tag):
                messagebox.showwarning("Invalid Tag", "Use a HOI4-style tag like FRA, PRE, UKR, or N01.")
                return
            if self.current_parsed:
                add_fn(tag)
                self._mark_dirty()
                redraw()
                tag_var.set("")
                self._editor_status(f"Added {tag} to {title.lower()} for state {self.current_parsed.state_id}.")

        def remove_selected():
            if not self.current_parsed:
                return
            selection = listbox.curselection()
            if not selection:
                self._editor_status(f"Select a {title[:-1].lower()} tag before removing.", error=True)
                return
            for idx in selection:
                value = listbox.get(idx)
                if value and value != "(none)":
                    remove_fn(value)
            self._mark_dirty()
            redraw()
            self._editor_status(f"Removed selected {title.lower()} tag(s).")

        def clear_all():
            if not self.current_parsed:
                return
            if not messagebox.askyesno(f"Clear {title}", f"Remove every {title.lower()} entry from this state?"):
                return
            clear_fn()
            self._mark_dirty()
            redraw()
            self._editor_status(f"Cleared all {title.lower()} from state {self.current_parsed.state_id}.")

        FancyButton(edit_row, text="ADD", command=add_tag, bg="#26391f", fg=PALETTE.accent_good_bright,
                    hover_bg="#314b29", border_color=PALETTE.accent_good, height_px=30,
                    font_size=8, min_width_px=62).pack(side="left", padx=(6, 0))
        FancyButton(edit_row, text="REMOVE", command=remove_selected, bg="#4a2119",
                    fg=PALETTE.accent_danger_bright, hover_bg="#5d2a1f", border_color=PALETTE.accent_danger,
                    height_px=30, font_size=8, min_width_px=82).pack(side="left", padx=(6, 0))
        FancyButton(edit_row, text="CLEAR", command=clear_all, bg=PALETTE.bg_panel_alt,
                    fg=PALETTE.text_primary, hover_bg=PALETTE.border_bright, border_color=PALETTE.border_bright,
                    height_px=30, font_size=8, min_width_px=70).pack(side="left", padx=(6, 0))

        entry.bind("<Return>", lambda _e: add_tag())
        redraw()

    def _editor_status(self, message: str, error: bool = False):
        console = getattr(self, "editor_console", None)
        if console is None:
            return
        console.configure(state="normal")
        console.delete("1.0", "end")
        console.insert("end", ("ERROR: " if error else "") + message)
        console.configure(fg=PALETTE.accent_danger_bright if error else PALETTE.text_secondary)
        console.configure(state="disabled")

    # -- field setters --------------------------------------------------------------

    def _make_owner_setter(self):
        def setter(value: str):
            value = value.strip().upper()
            if not value:
                return
            if self.current_parsed and self.current_parsed.owner != value:
                previous_owner = self.current_parsed.owner
                self.current_parsed.owner = value
                if value not in ("---", "???"):
                    controller = (self.current_parsed.controller or "").strip().upper()
                    if not controller or controller in ("---", "???", previous_owner):
                        self.current_parsed.controller = value
                    if value not in [tag.upper() for tag in self.current_parsed.cores]:
                        self.current_parsed.add_core(value)
                self._mark_dirty()
                if self.selected_rel in self.summary_by_rel:
                    self.summary_by_rel[self.selected_rel].owner = value
                    # Debounced redraw: typing "ENG" fires this setter on
                    # E, EN, and ENG individually (StringVar trace runs on
                    # every keystroke so Save always has the latest text
                    # even without a focus change -- see _add_field_row).
                    # Redrawing the whole map on every single keystroke
                    # would flash through wrong intermediate colors (E,
                    # then EN, then ENG) and feels janky on a 700+ state
                    # map. Instead we wait for a short pause in typing
                    # before actually redrawing.
                    self._schedule_map_redraw()
        return setter

    def _schedule_map_redraw(self, delay_ms: int = 250):
        if self._redraw_after_id is not None:
            try:
                self.window.after_cancel(self._redraw_after_id)
            except (tk.TclError, ValueError):
                pass
        self._redraw_after_id = self.window.after(delay_ms, self._do_scheduled_redraw)

    def _do_scheduled_redraw(self):
        self._redraw_after_id = None
        self._draw_map()

    def _make_manpower_setter(self):
        def setter(value: str):
            stripped = value.replace(",", "").strip()
            if stripped == "":
                # Field is mid-edit (user selected-all and is retyping, or
                # cleared it momentarily) -- don't pop a warning dialog on
                # every keystroke while it's empty; just wait for more
                # input rather than treating this as a committed value.
                return
            try:
                num = int(stripped)
            except ValueError:
                # Not yet a valid whole number (e.g. user typed "-" or a
                # stray letter mid-edit) -- same idea, stay quiet and wait
                # for the value to become parseable rather than
                # interrupting typing with a dialog on every keystroke.
                return
            if self.current_parsed and self.current_parsed.manpower != num:
                self.current_parsed.manpower = num
                self._mark_dirty()
        return setter

    def _make_category_setter(self):
        def setter(value: str):
            value = value.strip().lower()
            if not value:
                return
            if self.current_parsed and self.current_parsed.state_category != value:
                self.current_parsed.state_category = value
                self._mark_dirty()
                if self.selected_rel in self.summary_by_rel:
                    self.summary_by_rel[self.selected_rel].category = value
                    self._schedule_map_redraw()
        return setter

    def _mark_dirty(self):
        self.dirty = True
        self.unsaved_lbl.config(text="● UNSAVED CHANGES")

    # -- selection / load / save / revert -----------------------------------------

    def select_state(self, relative_path: str, from_tree: bool):
        if self.dirty and relative_path != self.selected_rel:
            proceed = messagebox.askyesno(
                "Unsaved Changes",
                "You have unsaved changes to the current state. Discard them and continue?"
            )
            if not proceed:
                return

        self.selected_rel = relative_path
        self.dirty = False
        self.unsaved_lbl.config(text="")

        try:
            self.current_parsed = self.mw.load_state(relative_path, active_history_date=self.active_start_date)
        except Exception as exc:  # noqa: BLE001 -- never let a bad file kill the click
            log_exception(f"Loading state file: {relative_path}", exc)
            messagebox.showerror("Failed to Load State",
                                  f"Could not parse this state file:\n\n{type(exc).__name__}: {exc}\n\n"
                                  f"Full details written to stateforge_error.log")
            self.current_parsed = None

        self._render_info_for_state()
        self._draw_map()

        if not from_tree:
            tree_node_id = f"file::{relative_path}"
            if self.tree.exists(tree_node_id):
                self.tree.selection_set(tree_node_id)
                self.tree.see(tree_node_id)

    def _save_current_state(self):
        if self.current_parsed is None or self.selected_rel is None:
            return
        try:
            if self.active_start_date and self.active_start_date != "1936.1.1":
                self._editor_status(
                    f"Saving state {self.current_parsed.state_id} into dated history block {self.active_start_date}. "
                    "Earlier start dates remain unchanged unless HOI4 inheritance applies."
                )
            written_path = self.mw.commit_state_edit(self.selected_rel, self.current_parsed)
        except Exception as exc:  # noqa: BLE001
            log_exception(f"Saving state file: {self.selected_rel}", exc)
            messagebox.showerror("Save Failed",
                                  f"Could not write the mod override file:\n\n{type(exc).__name__}: {exc}\n\n"
                                  f"Full details written to stateforge_error.log")
            return

        self.dirty = False
        self.unsaved_lbl.config(text="")

        if self.selected_rel in self.summary_by_rel:
            self.summary_by_rel[self.selected_rel].is_override = True

        self._populate_tree()
        self._render_info_for_state()
        self._draw_map()

        messagebox.showinfo("Saved", f"Changes written to mod override:\n\n{written_path}")

    def _revert_current_state(self):
        if self.selected_rel is None:
            return
        confirm = messagebox.askyesno(
            "Revert to Game Default",
            "This will delete the mod override file and fall back to the game's "
            "vanilla version for this state. Continue?"
        )
        if not confirm:
            return

        try:
            deleted = self.mw.revert_override(self.selected_rel)
        except OSError as exc:
            messagebox.showerror("Revert Failed", str(exc))
            self._editor_status(f"Revert failed: {exc}", error=True)
            return

        if deleted:
            self.refresh_all()
            self._editor_status("Mod override removed. State now uses game baseline.")
            messagebox.showinfo("Reverted", "Mod override removed. This state now uses the game's default again.")

    # -- top level refresh ---------------------------------------------------------


    def _refresh_all_with_loader(self):
        """User-facing refresh with a loading screen so large mods don't look frozen."""
        def work(progress):
            progress("Scanning game and mod state files...", 0.15)
            try:
                summaries = build_state_summaries(self.mw, active_history_date=self.active_start_date)
                progress(f"Loaded {len(summaries)} states. Preparing map redraw...", 0.85)
                return summaries, None
            except Exception as exc:  # noqa: BLE001
                return [], exc

        holder = LoadingScreen.run_blocking(
            self.window,
            "Refreshing StateForge",
            work,
            hint="StateForge is re-reading history/states from the game and mod folders."
        )
        if holder.error:
            log_exception("Refreshing editor", holder.error, holder.traceback_text)
            self._editor_status(f"Refresh failed: {type(holder.error).__name__}: {holder.error}", error=True)
            return
        summaries, scan_exc = holder.result
        if scan_exc:
            log_exception("Scanning state files", scan_exc)
            self.summaries = []
            self.scan_error = f"{type(scan_exc).__name__}: {scan_exc}"
        else:
            self.summaries = summaries
            self.scan_error = None
        self._finish_refresh_from_current_summaries()

    def _finish_refresh_from_current_summaries(self):
        self._finish_refresh_from_current_summaries()

    def refresh_all(self):
        """Re-scan game+mod state files and redraw everything.

        Hardened so that ANY failure during the scan (a malformed real
        HOI4 file, a permissions error, anything unexpected) shows up as a
        visible banner instead of crashing the whole editor window.
        """
        try:
            self.summaries = build_state_summaries(self.mw, active_history_date=self.active_start_date)
            self.scan_error = None
        except Exception as exc:  # noqa: BLE001 -- this is the fix for "nothing happens"
            log_exception("Scanning state files", exc)
            self.summaries = []
            self.scan_error = f"{type(exc).__name__}: {exc}"

        self.summary_by_rel = {s.relative_path: s for s in self.summaries}

        if self.scan_error:
            self.scan_error_lbl.config(
                text=f"⚠ State scan failed: {self.scan_error}\n"
                     "The editor is still open -- see stateforge_error.log for the full traceback, "
                     "and click REFRESH after fixing the underlying issue."
            )
        else:
            self.scan_error_lbl.config(text="")

        self._populate_tree()
        self._draw_map()

        if self.selected_rel and self.selected_rel in self.summary_by_rel:
            self.select_state(self.selected_rel, from_tree=False)
        else:
            self.selected_rel = None
            self.current_parsed = None
            self._show_empty_info()


def open_editor(
    parent_root: tk.Tk, game_folder: str, mod_folder: str, geo_data=None, geo_error: str | None = None
) -> EditorWindow:
    """Convenience entry point used by stateforge.py's launch button.

    geo_data: an already-built GeoMapData (from geo_map_builder), or None
    to fall back to the simplified grid. stateforge.py is responsible for
    building/loading this BEFORE calling open_editor, typically behind a
    loading screen, since the build can be slow on first run.
    """
    return EditorWindow(parent_root, game_folder, mod_folder, geo_data=geo_data, geo_error=geo_error)
