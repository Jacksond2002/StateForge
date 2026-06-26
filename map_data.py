"""
map_data.py

Builds the data needed to draw StateForge's SIMPLIFIED map view.

Per design decision, this is explicitly NOT a real geographic render of
provinces.bmp. Real HOI4 maps are far too detailed (5000x2000px bitmaps,
thousands of unique province IDs) for a fast, simple clickable grid.

Instead, StateForge:
    1. Scans history/states/*.txt (mod folder first, falling back to game
       folder for any state not yet overridden) to discover every state
       that exists, along with its id, name, owner, and category.
    2. Reads map/definition.csv if available, purely to get a province
       count per state (used only for a small "X provinces" stat in the
       UI) -- never for pixel-accurate rendering.
    3. Arranges every discovered state onto an abstract grid (a simple
       row/column layout, NOT real latitude/longitude), sized so that
       higher state IDs don't necessarily cluster -- instead we lay states
       out in a roughly square grid ordered by state ID, which gives an
       evenly spaced, fast-loading "map-like" overview without needing any
       geographic data at all.

This keeps the editor's map screen fast to build and fast to load even on
a full vanilla HOI4 install (1000+ states) or a from-scratch mod with zero
states yet.
"""

from __future__ import annotations
import csv
import math
from dataclasses import dataclass, field
from pathlib import Path

from mod_writer import ModWriter
from state_parser import load_state_file, ParseError
from clausewitz_text import is_backup_file


STATE_HISTORY_REL = "history/states"
DEFINITION_CSV_REL = "map/definition.csv"

# Visual category -> placeholder fill color (used since we have no real
# terrain bitmap to derive color from). Loosely modeled on HOI4's own
# state-category color conventions, but entirely placeholder.
CATEGORY_COLORS = {
    "city": "#c98b4a",
    "large_city": "#d99a3f",
    "megalopolis": "#e8a431",
    "town": "#b9a26a",
    "rural": "#8fae6b",
    "pastoral": "#a8c47e",
    "tribal": "#9a8b6a",
    "wasteland": "#777777",
    "unknown": "#5e6b73",
}

DEFAULT_COLOR = "#5e6b73"
NO_DATA_COLOR = "#3a3f44"  # state file failed to parse


@dataclass
class StateSummary:
    """Lightweight per-state info used to populate the map grid + sidebar
    without needing the full parsed file (full parse happens on click).
    """
    state_id: int
    name: str
    owner: str
    category: str
    relative_path: str   # e.g. "history/states/64-Brandenburg.txt"
    is_override: bool
    province_count: int = 0
    grid_row: int = 0
    grid_col: int = 0
    load_error: str | None = None

    @property
    def fill_color(self) -> str:
        if self.load_error:
            return NO_DATA_COLOR
        return CATEGORY_COLORS.get(self.category, DEFAULT_COLOR)


def _discover_state_files(mw: ModWriter) -> dict[str, dict]:
    """Find every state file relative path, preferring the mod version
    when both exist. Returns {relative_path: {"path": Path, "is_override": bool}}

    Skips StateForge's own `.stateforge_backup_*` files defensively, the
    same way geo_map_builder.py does -- this folder is scanned by
    extension alone, so a stray backup copy would otherwise be treated as
    a real, separate state on the map.
    """
    found: dict[str, dict] = {}

    game_dir = mw.game_root / STATE_HISTORY_REL
    mod_dir = mw.mod_root / STATE_HISTORY_REL

    if game_dir.exists():
        for p in game_dir.glob("*.txt"):
            if is_backup_file(p):
                continue
            rel = f"{STATE_HISTORY_REL}/{p.name}"
            found[rel] = {"path": p, "is_override": False}

    if mod_dir.exists():
        for p in mod_dir.glob("*.txt"):
            if is_backup_file(p):
                continue
            rel = f"{STATE_HISTORY_REL}/{p.name}"
            # Mod version always wins / overwrites the game entry.
            found[rel] = {"path": p, "is_override": True}

    return found


def _province_counts_from_definition(game_root: Path, mod_root: Path) -> dict[int, int]:
    """Best-effort province-count-per-state lookup from definition.csv.
    definition.csv format (semicolon separated):
        province_id;r;g;b;type;coastal;terrain;continent
    This file does NOT directly map province->state; that mapping actually
    lives inside each state file's `provinces={ ... }` list, which is
    already authoritative and read directly when we parse a state. So this
    function is currently unused for accuracy but kept as a placeholder
    hook in case StateForge later wants total-province-count validation
    against definition.csv. For now it just returns an empty dict safely
    if the file is missing, never raising.
    """
    counts: dict[int, int] = {}
    candidate = mod_root / DEFINITION_CSV_REL
    if not candidate.exists():
        candidate = game_root / DEFINITION_CSV_REL
    if not candidate.exists():
        return counts

    try:
        with open(candidate, "r", encoding="utf-8", errors="ignore") as f:
            reader = csv.reader(f, delimiter=";")
            for row in reader:
                if not row:
                    continue
                # We don't actually have state association here; this is
                # intentionally left as a no-op count source. Returning
                # empty dict keeps callers safe.
    except OSError:
        pass

    return counts


def build_state_summaries(mw: ModWriter, active_history_date: str | None = None) -> list[StateSummary]:
    """Scan both game and mod folders, parse just enough of each state
    file to populate the map + sidebar, and return summaries sorted by
    state id (used to determine grid placement order).
    """
    files = _discover_state_files(mw)
    summaries: list[StateSummary] = []

    for rel_path, info in files.items():
        try:
            parsed = load_state_file(
                str(info["path"]),
                is_override=info["is_override"],
                active_history_date=active_history_date,
            )
            summaries.append(StateSummary(
                state_id=parsed.state_id if parsed.state_id is not None else -1,
                name=parsed.name,
                owner=parsed.owner,
                category=parsed.state_category,
                relative_path=rel_path,
                is_override=info["is_override"],
                province_count=len(parsed.provinces),
            ))
        except (ParseError, OSError, UnicodeDecodeError) as exc:
            # Don't let one malformed state file kill the whole map --
            # show it as an error tile the user can still click on to see
            # what went wrong.
            summaries.append(StateSummary(
                state_id=-1,
                name=info["path"].stem,
                owner="???",
                category="unknown",
                relative_path=rel_path,
                is_override=info["is_override"],
                load_error=str(exc),
            ))

    summaries.sort(key=lambda s: (s.state_id if s.state_id >= 0 else 999999))
    _assign_grid_positions(summaries)
    return summaries


def _assign_grid_positions(summaries: list[StateSummary]) -> None:
    """Lay states out on a roughly square grid, in state-id order, so the
    map view fills evenly regardless of how many states exist (handles
    everything from a 0-state fresh mod to a 1000+ state full vanilla map).
    """
    count = len(summaries)
    if count == 0:
        return
    cols = max(1, math.ceil(math.sqrt(count * 1.6)))  # slightly wide rectangle
    for index, summary in enumerate(summaries):
        summary.grid_row = index // cols
        summary.grid_col = index % cols


def grid_dimensions(summaries: list[StateSummary]) -> tuple[int, int]:
    """Returns (rows, cols) needed to fit all summaries."""
    if not summaries:
        return (0, 0)
    max_row = max(s.grid_row for s in summaries)
    max_col = max(s.grid_col for s in summaries)
    return (max_row + 1, max_col + 1)
