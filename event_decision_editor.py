"""
event_decision_editor.py

StateForge visual Event / Decision Chain Editor.

First real no-code chain builder for HOI4 content:
- Opens separately from the main editor.
- Lists countries with loaded owned states.
- Scans existing events/decisions/focuses and warns before writing.
- Lets users create focus hooks, country events, event options, triggers,
  actions, scripted peace-ish transfers, decisions, and simple visual wires.
- Writes only to the MOD folder. The HOI4 game directory is read-only.
- Creates timestamped backups before overwriting mod files.

This is intentionally a safe starter engine. It generates clear, simple,
StateForge-owned files instead of trying to round-trip every weird vanilla
chain pattern on day one.
"""

from __future__ import annotations

import datetime
import re
import shutil
import tkinter as tk
from tkinter import ttk, messagebox, simpledialog, filedialog
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Any

try:
    from PIL import Image, ImageTk
except Exception:
    Image = None
    ImageTk = None

from map_data import StateSummary
from country_info import load_country_info
from loading_screen import LoadingScreen, LoadingCancelled
from clausewitz_text import (
    find_nested_block, find_block, insert_into_block, ensure_balanced,
    matching_brace_end, is_backup_file, safe_backup_file,
    EventValidator, DecisionValidator, detect_placeholder_values,
    HOI4_INVALID_EFFECTS, HOI4_PLACEHOLDER_VALUES, validate_date,
)
from mod_guard import guard_path
from start_date_manager import load_start_date_choices
from ui_theme import (
    PALETTE, font, FancyButton, SectionHeader, apply_window_chrome, bring_to_front,
    style_stateforge_ttk, dark_entry, dark_listbox, log_exception, HelpBox, add_tooltip,
)
from gfx_index import (
    scan_gfx_sprites,
    scan_event_picture_assets,
    load_gfx_photo,
    normalise_gfx_name,
    is_event_picture_name,
    clear_gfx_caches,
)

EVENTS_REL = "events"
DECISIONS_REL = "common/decisions"
DECISION_CATEGORIES_REL = "common/decisions/categories"
NATIONAL_FOCUS_REL = "common/national_focus"
LOCALISATION_REL = "localisation/english"
EVENT_PICTURES_REL = "gfx/event_pictures"
EVENT_PICTURE_SIZE = (210, 176)
SAFE_EVENT_PICTURE = "GFX_report_event_001"
EVENT_WINDOW_SIZE = (581, 427)
EVENT_WINDOW_MID_Y = 121
EVENT_WINDOW_BOTTOM_Y = 221
EVENT_WINDOW_ASSETS = {
    "top": "event_report_top_win.dds",
    "mid": "event_report_tileable_midsection.dds",
    "bottom": "event_report_bottom_win.dds",
    "option": "event_option_entry.dds",
    "clip": "event_pic_clip.dds",
    "minimize": "event_button_minimize.dds",
}

NODE_W = 190
NODE_H = 92
CANVAS_W = 3400
CANVAS_H = 2200
MAX_EVENT_OPTIONS = 5
MAX_ACTION_EXTRA_EFFECTS = 5

EVENT_TYPES = ["country_event", "news_event"]
EVENT_TRIGGER_MODES = ["manual", "date"]
YES_NO = ["yes", "no"]

GENERATION_RULES = [
    "StateForge writes only mod files and backs up existing mod files first.",
    "Manual or linked events stay is_triggered_only = yes so they only fire from focuses, decisions, or other events.",
    "Date-triggered events use fire_only_once + mean_time_to_happen and keep their date guard in trigger = { }.",
    "Decision visible/available wires only accept Trigger nodes; complete wires can stack Actions, Events, or Trigger chains.",
    "Placeholders and known-invalid HOI4 commands are blocked before files are written.",
]


@dataclass
class CountryChoice:
    tag: str
    display_name: str
    state_count: int
    total_manpower: int = 0


@dataclass
class FocusRef:
    focus_id: str
    file_path: Path
    source: str  # "mod" or "game"


@dataclass
class ExistingScan:
    events: list[Path] = field(default_factory=list)
    decisions: list[Path] = field(default_factory=list)
    focuses: list[FocusRef] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


@dataclass
class ChainNode:
    uid: str
    kind: str
    title: str
    x: int = 200
    y: int = 200
    data: dict[str, Any] = field(default_factory=dict)
    links: list[dict[str, str]] = field(default_factory=list)  # {output, target}


@dataclass
class ChainDocument:
    tag: str
    namespace: str
    name: str
    nodes: list[ChainNode] = field(default_factory=list)


ACTION_TYPES = [
    "transfer_state",
    "peace_and_transfer_states",
    "conditional_white_peace",
    "declare_war",
    "white_peace",
    "add_political_power",
    "add_manpower",
    "add_stability",
    "add_war_support",
    "add_ideas",
    "remove_ideas",
    "set_country_flag",
    "clear_country_flag",
    "set_global_flag",
    "clear_global_flag",
    "country_event",
    "news_event",
    "every_country_event",
    "create_wargoal",
    "puppet",
    "annex_country",
    "create_faction",
    "add_to_faction",
    "leave_faction",
    "set_ruling_party",
    "add_popularity",
    "add_state_claim",
    "release_puppet",
    "add_equipment_to_stockpile",
    "add_tech_bonus",
    "custom_effect_text",
]

TRIGGER_TYPES = [
    "controls_state",
    "controls_province",
    "owns_state",
    "has_full_control_of_state",
    "at_war",
    "not_at_war",
    "has_war",
    "has_country_flag",
    "has_global_flag",
    "date_after",
    "has_government",
    "has_idea",
    "has_tech",
    "has_political_power",
    "has_stability",
    "has_war_support",
    "is_faction_leader",
    "is_in_faction_with",
    "has_capitulated",
    "num_divisions",
    "strength_ratio",
    "custom_trigger_text",
]

# Human-readable descriptions for each connection type, shown in the UI
CONNECTION_HELP: dict[str, str] = {
    # Action types
    "transfer_state":           "Moves ownership AND controller of a state to another country.",
    "peace_and_transfer_states": "Stacks white peace and one or more state transfers in a single option/effect.",
    "conditional_white_peace":   "Checks province control first, then white-peaces two countries if the condition passes.",
    "declare_war":              "Forces a country to declare war, using a specified war goal type.",
    "white_peace":              "Ends a war between two countries with no territorial changes.",
    "add_political_power":      "Grants or removes political power from a country.",
    "add_manpower":             "Adds manpower to a country's reserves (raw units — 500000 = 500k men, NOT thousands).",
    "add_stability":            "Changes a country's stability (0.05 = +5%).",
    "add_war_support":          "Changes a country's war support (0.05 = +5%).",
    "add_ideas":                "Adds a national spirit or idea to a country.",
    "remove_ideas":             "Removes an existing national spirit or idea.",
    "set_country_flag":         "Sets a hidden scripted flag on a country (for tracking chain state).",
    "clear_country_flag":       "Clears a previously set country flag.",
    "set_global_flag":          "Sets a hidden flag visible to every country and event scope.",
    "clear_global_flag":        "Clears a hidden global flag.",
    "country_event":            "Fires a specific event for a country after an optional delay.",
    "news_event":               "Fires a news event (appears as a news popup for all majors).",
    "every_country_event":      "Runs through every country that passes a limit and fires a country event for each one.",
    "create_wargoal":           "Adds a war goal to a country's justify-war list against a target.",
    "puppet":                   "Makes a country a puppet of another country.",
    "annex_country":            "Annexes a country, absorbing all its states and manpower.",
    "create_faction":           "Creates a new faction led by the specified country.",
    "add_to_faction":           "Adds a country to an existing faction.",
    "leave_faction":            "Forces a country to leave its current faction.",
    "set_ruling_party":         "Changes a country's ruling ideology immediately.",
    "add_popularity":           "Adjusts the popularity of an ideology in a country.",
    "add_state_claim":          "Gives a country a territorial claim on a specific state.",
    "release_puppet":           "Releases a country as a new puppet nation.",
    "add_equipment_to_stockpile": "Adds equipment directly to a country's stockpile.",
    "add_tech_bonus":           "Grants a research bonus for a technology category.",
    "custom_effect_text":       "Write raw HOI4 Clausewitz script effects directly.",
    # Trigger types
    "controls_state":           "Passes if a country controls (occupies) a specific state.",
    "controls_province":        "Passes if a country controls a specific province ID.",
    "owns_state":               "Passes if a country legally owns a specific state.",
    "has_full_control_of_state": "Passes if a country both owns and controls a state.",
    "at_war":                   "Passes if country A is currently at war with country B.",
    "not_at_war":               "Passes if the selected country is not currently in any war.",
    "has_war":                  "Passes if the country is currently in any war.",
    "has_country_flag":         "Passes if a specific scripted flag has been set on the country.",
    "has_global_flag":          "Passes if a specific global flag has been set.",
    "date_after":               "Passes once the campaign date is after the selected date.",
    "has_government":           "Passes if the country's ruling ideology matches (e.g. fascism).",
    "has_idea":                 "Passes if the country currently has a specific idea/spirit.",
    "has_tech":                 "Passes if the country has researched a specific technology.",
    "has_political_power":      "Checks daily PP gain (political_power_daily >= X). HOI4 has no trigger for stored PP.",
    "has_stability":            "Passes if stability is above/below a threshold (0.0–1.0).",
    "has_war_support":          "Passes if war support is above/below a threshold (0.0–1.0).",
    "is_faction_leader":        "Passes if the country is currently a faction leader.",
    "is_in_faction_with":       "Passes if both countries are in the same faction.",
    "has_capitulated":          "Passes if the target country has already capitulated.",
    "num_divisions":            "Uses num_of_troops (troop strength, not division count). For exact division count, use custom_trigger_text.",
    "strength_ratio":           "Passes if the strength ratio between two countries meets a threshold.",
    "custom_trigger_text":      "Write raw HOI4 Clausewitz trigger conditions directly.",
}

DECISION_EFFECT_TYPES = ACTION_TYPES

WAR_GOAL_TYPES = [
    "annex_everything",
    "take_claimed_state",
    "take_core_state",
    "liberate_country",
    "humiliate_country",
    "puppet_wargoal",
    "topple_government",
    "make_puppet",
    "call_allies_wargoal",
    "support_rebels",
]

IDEOLOGY_TYPES = ["fascism", "communism", "democratic", "neutrality"]


# ---------------------------------------------------------------------------
# file helpers
# ---------------------------------------------------------------------------


def _safe_id(value: str, fallback: str = "stateforge_item") -> str:
    value = re.sub(r"[^A-Za-z0-9_\.\-]", "_", (value or "").strip())
    value = re.sub(r"_+", "_", value).strip("_.-")
    return value or fallback


def _display_name_from_tag(tag: str) -> str:
    return tag.upper()


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8-sig", errors="ignore")
    except OSError:
        return ""


def _write_text(path: Path, text: str, bom: bool = False) -> Path:
    guard_path(path)  # hard-lock: never write into the game folder
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8-sig" if bom else "utf-8")
    return path


# An event DEFINITION always writes its id on its own line (`id = namespace.N`).
# Inline references like `country_event = { id = x.y hours = 1 }` carry trailing
# tokens, so this end-anchored match never mistakes a reference for a definition.
_EVENT_DEFINITION_ID_RE = re.compile(
    r"^\s*id\s*=\s*([A-Za-z_][A-Za-z0-9_]*\.\d+)\s*(?:#.*)?$",
    re.MULTILINE,
)


def _event_definition_ids(text: str) -> set[str]:
    """Event ids (namespace.number) defined as top-level event blocks in `text`."""
    return {m.group(1) for m in _EVENT_DEFINITION_ID_RE.finditer(text)}


def _external_event_definition_ids(mod_root: Path, exclude: Path) -> dict[str, str]:
    """Map event id -> filename for every events/*.txt except `exclude`.

    Used to stop the editor from writing a chain whose event ids already exist
    in another file: HOI4 derives one numeric id from namespace+number, and a
    collision is logged as "Failed to create id ... This might crash the game"
    -- a frequent crash-to-desktop while loading databases.
    """
    folder = mod_root / EVENTS_REL
    found: dict[str, str] = {}
    if not folder.exists():
        return found
    try:
        exclude_resolved = exclude.resolve()
    except OSError:
        exclude_resolved = exclude
    for path in sorted(folder.glob("*.txt")):
        if is_backup_file(path):
            continue
        try:
            if path.resolve() == exclude_resolved:
                continue
        except OSError:
            if path == exclude:
                continue
        for event_id in _event_definition_ids(_read_text(path)):
            found.setdefault(event_id, path.name)
    return found


def _backup_file(path: Path, mod_root: Path | None = None) -> Path | None:
    # Never put .txt backups beside live HOI4 script files. HOI4 loads them.
    # Do NOT guess from path.parents[2] -- events/*.txt are only 2 levels deep,
    # so parents[2] would be the parent of the mod folder (outside the mod).
    # safe_backup_file auto-detects the mod root via _find_mod_root_from_path
    # when mod_root is None, which is correct for any file depth.
    return safe_backup_file(path, mod_root, label="event_decision")


def _escape_loc(value: str) -> str:
    return (value or "").replace('"', "'").replace("\n", "\\n")


def _yes_no(value: Any, default: str = "no") -> str:
    if isinstance(value, bool):
        return "yes" if value else "no"
    text = str(value or "").strip().lower()
    if text in {"yes", "true", "1", "on"}:
        return "yes"
    if text in {"no", "false", "0", "off"}:
        return "no"
    return default


def _int_text(value: Any, default: str = "1", low: int = 0, high: int = 36500) -> str:
    try:
        parsed = int(str(value).strip())
    except (TypeError, ValueError):
        parsed = int(default)
    parsed = max(low, min(high, parsed))
    return str(parsed)


def _generation_rule_lines(comment_prefix: str = "# ") -> list[str]:
    lines = [f"{comment_prefix}Generated by StateForge Event / Decision Chain Editor", f"{comment_prefix}Generation rules:"]
    lines.extend(f"{comment_prefix}- {rule}" for rule in GENERATION_RULES)
    return lines


def _center_crop_to_aspect(im, aspect: float):
    w, h = im.size
    if w <= 0 or h <= 0:
        return im
    current = w / h
    if current > aspect:
        new_w = int(h * aspect)
        left = max(0, (w - new_w) // 2)
        return im.crop((left, 0, left + new_w, h))
    new_h = int(w / aspect)
    top = max(0, (h - new_h) // 2)
    return im.crop((0, top, w, top + new_h))


def _load_preview_photo(path: str | Path | None, size: tuple[int, int]):
    if Image is None or ImageTk is None or not path:
        return None
    path = Path(path)
    if not path.exists():
        return None
    try:
        with Image.open(path) as im:
            im = im.convert("RGBA")
            im.thumbnail(size, Image.LANCZOS)
            canvas = Image.new("RGBA", size, (17, 17, 17, 255))
            canvas.alpha_composite(im, ((size[0] - im.width) // 2, (size[1] - im.height) // 2))
            return ImageTk.PhotoImage(canvas)
    except Exception:
        return None


def _load_rgba(path: Path):
    if Image is None or not path or not path.exists():
        return None
    try:
        with Image.open(path) as im:
            return im.convert("RGBA")
    except Exception:
        return None


def _alpha_at(base, overlay, xy: tuple[int, int]):
    if overlay is None:
        return
    x, y = xy
    ox1 = max(0, -x)
    oy1 = max(0, -y)
    ox2 = min(overlay.width, base.width - x)
    oy2 = min(overlay.height, base.height - y)
    if ox2 <= ox1 or oy2 <= oy1:
        return
    cropped = overlay.crop((ox1, oy1, ox2, oy2))
    base.alpha_composite(cropped, (max(0, x), max(0, y)))


def _load_game_interface_asset(game_root: Path, name: str):
    return _load_rgba(game_root / "gfx/interface" / name)


def _paste_cover(base, image, box: tuple[int, int, int, int]):
    if image is None:
        return
    x1, y1, x2, y2 = box
    w, h = max(1, x2 - x1), max(1, y2 - y1)
    cropped = _center_crop_to_aspect(image, w / h).resize((w, h), Image.LANCZOS)
    base.alpha_composite(cropped, (x1, y1))


def _sprite_texture_from_text(text: str, sprite_name: str) -> str:
    pat = re.compile(r"\b(?:spriteType|corneredTileSpriteType|maskedShieldType)\s*=\s*\{", re.IGNORECASE)
    pos = 0
    while True:
        m = pat.search(text, pos)
        if not m:
            return ""
        brace = text.find("{", m.start())
        block, end = _matching_brace_block(text, brace)
        name = _first(r'\bname\s*=\s*"([^"]+)"', block, "")
        if name == sprite_name:
            return _first(r'\btexturefile\s*=\s*"([^"]+)"', block, "")
        pos = max(end + 1, m.end())


def _resolve_sprite_texture(game_root: Path, mod_root: Path, sprite_name: str) -> Path | None:
    sprite_name = normalise_gfx_name(sprite_name)
    if not sprite_name:
        return None
    sprite = scan_gfx_sprites(game_root, mod_root).get(sprite_name)
    if sprite and sprite.texture and sprite.texture.exists():
        return sprite.texture
    return None


def _compose_event_window_preview(game_root: Path, mod_root: Path, node: ChainNode):
    if Image is None:
        return None
    top = _load_game_interface_asset(game_root, EVENT_WINDOW_ASSETS["top"])
    mid = _load_game_interface_asset(game_root, EVENT_WINDOW_ASSETS["mid"])
    bottom = _load_game_interface_asset(game_root, EVENT_WINDOW_ASSETS["bottom"])
    if top is None or mid is None or bottom is None:
        return None

    canvas = Image.new("RGBA", EVENT_WINDOW_SIZE, (0, 0, 0, 0))
    _alpha_at(canvas, top, (0, 0))

    mid_height = EVENT_WINDOW_BOTTOM_Y - EVENT_WINDOW_MID_Y
    for y in range(0, mid_height, mid.height):
        tile = mid.crop((0, 0, min(mid.width, EVENT_WINDOW_SIZE[0]), min(mid.height, mid_height - y)))
        _alpha_at(canvas, tile, (0, EVENT_WINDOW_MID_Y + y))

    _alpha_at(canvas, bottom, (0, EVENT_WINDOW_BOTTOM_Y))

    picture_path = node.data.get("event_picture_path")
    picture = _load_rgba(Path(picture_path)) if picture_path else None
    if picture is None:
        texture = _resolve_sprite_texture(game_root, mod_root, node.data.get("event_picture", "GFX_report_event_001"))
        picture = _load_rgba(texture) if texture else None
    if picture is None:
        texture = _resolve_sprite_texture(game_root, mod_root, "GFX_report_event_001")
        picture = _load_rgba(texture) if texture else None
    if picture is not None:
        _paste_cover(canvas, picture, (5, EVENT_WINDOW_BOTTOM_Y + 5, 215, EVENT_WINDOW_BOTTOM_Y + 181))

    clip = _load_game_interface_asset(game_root, EVENT_WINDOW_ASSETS["clip"])
    _alpha_at(canvas, clip, (-3, EVENT_WINDOW_BOTTOM_Y + 35))
    option = _load_game_interface_asset(game_root, EVENT_WINDOW_ASSETS["option"])
    opts = [o.strip() for o in node.data.get("options", ["Option A"]) if str(o).strip()][:3] or ["Option A"]
    for idx, _opt in enumerate(opts):
        _alpha_at(canvas, option, (215, EVENT_WINDOW_BOTTOM_Y - 1 + idx * 47))
    minimize = _load_game_interface_asset(game_root, EVENT_WINDOW_ASSETS["minimize"])
    _alpha_at(canvas, minimize, (10, 45))
    return canvas


def _tag_ok(tag: str) -> bool:
    return bool(re.fullmatch(r"[A-Z0-9_]{2,4}", (tag or "").strip().upper()))


def _matching_brace_block(text: str, start_brace_index: int) -> tuple[str, int]:
    depth = 0
    in_string = False
    escape = False
    for i in range(start_brace_index, len(text)):
        ch = text[i]
        if in_string:
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == '"':
                in_string = False
            continue
        if ch == '"':
            in_string = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return text[start_brace_index + 1:i], i
    return "", start_brace_index


def _extract_blocks(text: str, key: str) -> list[str]:
    blocks = []
    pattern = re.compile(rf"\b{re.escape(key)}\s*=\s*\{{")
    pos = 0
    while True:
        m = pattern.search(text, pos)
        if not m:
            break
        brace = text.find("{", m.start())
        block, end = _matching_brace_block(text, brace)
        if block:
            blocks.append(block)
        pos = max(end + 1, m.end())
    return blocks


def _first(pattern: str, text: str, default: str = "") -> str:
    m = re.search(pattern, text, re.IGNORECASE | re.MULTILINE)
    return m.group(1).strip().strip('"') if m else default


# ---------------------------------------------------------------------------
# scanning
# ---------------------------------------------------------------------------


def _country_name(game_root: Path, mod_root: Path, tag: str) -> str:
    tag = tag.upper()
    for root in (mod_root, game_root):
        loc_dir = root / LOCALISATION_REL
        if loc_dir.exists():
            try:
                files = list(loc_dir.glob("*.yml")) + list(loc_dir.glob("*.yaml"))
            except OSError:
                files = []
            patterns = [
                re.compile(rf"^\s*{re.escape(tag)}:\d+\s*\"([^\"]+)\"", re.MULTILINE),
                re.compile(rf"^\s*{re.escape(tag)}_(democratic|fascism|communism|neutrality):\d+\s*\"([^\"]+)\"", re.MULTILINE),
            ]
            for path in files:
                text = _read_text(path)
                m = patterns[0].search(text)
                if m:
                    return m.group(1)
                m = patterns[1].search(text)
                if m:
                    return m.group(2)
    for root in (mod_root, game_root):
        folder = root / "history/countries"
        if folder.exists():
            try:
                files = sorted(p for p in folder.glob(f"{tag}*.txt") if not is_backup_file(p))
            except OSError:
                files = []
            if files:
                stem = files[0].stem
                if " - " in stem:
                    return stem.split(" - ", 1)[1].replace("_", " ")
    return _display_name_from_tag(tag)


def _build_country_choices(game_root: Path, mod_root: Path, summaries: list[StateSummary], progress=None) -> list[CountryChoice]:
    counts: dict[str, int] = {}
    manpower: dict[str, int] = {}
    for i, s in enumerate(summaries):
        if progress and i % 50 == 0:
            progress(f"Indexing country owners... {i}/{len(summaries)}", min(0.2, i / max(1, len(summaries)) * 0.2))
        tag = (s.owner or "").upper()
        if not _tag_ok(tag):
            continue
        counts[tag] = counts.get(tag, 0) + 1
        try:
            manpower[tag] = manpower.get(tag, 0) + int(getattr(s, "manpower", 0) or 0)
        except Exception:
            pass
    result = []
    for idx, (tag, count) in enumerate(sorted(counts.items())):
        if progress:
            progress(f"Reading country names... {tag}", 0.2 + min(0.2, idx / max(1, len(counts)) * 0.2))
        result.append(CountryChoice(tag, _country_name(game_root, mod_root, tag), count, manpower.get(tag, 0)))
    return result


def _scan_focuses(root: Path, tag: str, source: str, progress=None) -> list[FocusRef]:
    """Return focus IDs that belong to one country only.

    Focus Hook used to scan every focus block in any file that merely
    mentioned the selected tag. That made the picker show unrelated vanilla
    or shared-branch focuses, especially for small countries. The editor now
    behaves like a country-specific hook picker: URG only sees URG_* focuses,
    PRE only sees PRE_* focuses, etc. Backup files are ignored because HOI4
    must not treat StateForge backups as active script.
    """
    result: list[FocusRef] = []
    folder = root / NATIONAL_FOCUS_REL
    if not folder.exists():
        return result
    tag = tag.upper().strip()
    prefix = f"{tag}_"
    try:
        files = sorted(p for p in folder.glob("*.txt") if not is_backup_file(p))
    except OSError:
        return result

    seen: set[str] = set()
    for i, path in enumerate(files):
        if progress and i % 10 == 0:
            progress(f"Scanning {source} focus files... {path.name}", None)
        text = _read_text(path)
        if not text or "focus" not in text:
            continue
        # Cheap skip: if the actual tag-prefixed token is nowhere in the file,
        # do not spend time extracting every focus block.
        if prefix not in text.upper():
            continue
        for block in _extract_blocks(text, "focus"):
            focus_id = _first(r"\bid\s*=\s*([A-Za-z0-9_\.\-]+)", block, "")
            if not focus_id:
                continue
            if not focus_id.upper().startswith(prefix):
                continue
            if focus_id in seen:
                continue
            seen.add(focus_id)
            result.append(FocusRef(focus_id, path, source))
    return sorted(result, key=lambda ref: ref.focus_id.lower())


def scan_existing_content(game_root: Path, mod_root: Path, tag: str, progress=None) -> ExistingScan:
    tag = tag.upper()
    scan = ExistingScan()
    for root, label in ((mod_root, "mod"), (game_root, "game")):
        ev_dir = root / EVENTS_REL
        if ev_dir.exists():
            try:
                files = sorted(ev_dir.glob("*.txt"))
            except OSError:
                files = []
            for i, path in enumerate(files):
                if progress and i % 10 == 0:
                    progress(f"Scanning {label} events... {path.name}", 0.25)
                text = _read_text(path)
                if tag in text or f"stateforge_{tag.lower()}" in text.lower():
                    scan.events.append(path)
        dec_dir = root / DECISIONS_REL
        if dec_dir.exists():
            try:
                files = sorted(dec_dir.glob("*.txt"))
            except OSError:
                files = []
            for i, path in enumerate(files):
                if progress and i % 10 == 0:
                    progress(f"Scanning {label} decisions... {path.name}", 0.45)
                text = _read_text(path)
                if tag in text or f"{tag.lower()}" in path.name.lower():
                    scan.decisions.append(path)
    mod_focuses = _scan_focuses(mod_root, tag, "mod", progress)
    game_focuses = _scan_focuses(game_root, tag, "game", progress) if not mod_focuses else []
    scan.focuses.extend(mod_focuses or game_focuses)
    if mod_focuses:
        scan.warnings.append(
            f"Focus Hook is using {len(mod_focuses)} mod focus ID(s) for {tag}. Vanilla/game focuses are hidden because a mod focus tree exists."
        )
    elif game_focuses:
        scan.warnings.append(
            f"Focus Hook is using {len(game_focuses)} game focus ID(s) for {tag} because no mod focus IDs were found yet."
        )
    if scan.events:
        scan.warnings.append(f"Found {len(scan.events)} existing event file(s) mentioning {tag}.")
    if scan.decisions:
        scan.warnings.append(f"Found {len(scan.decisions)} existing decision file(s) mentioning {tag}.")
    if not scan.focuses:
        scan.warnings.append(f"No focus IDs were discovered for {tag}. Focus hook import will still allow manual IDs.")
    return scan


# ---------------------------------------------------------------------------
# saved chain import
# ---------------------------------------------------------------------------


def _load_localisation_map(path: Path) -> dict[str, str]:
    loc: dict[str, str] = {}
    text = _read_text(path)
    for line in text.splitlines():
        m = re.match(r'\s*([A-Za-z0-9_.\-]+):(?:\d+)?\s*"(.*)"\s*$', line)
        if not m:
            continue
        loc[m.group(1)] = m.group(2).replace("\\n", "\n")
    return loc


def _load_localisation_keys(game_root: Path, mod_root: Path, keys: set[str]) -> dict[str, str]:
    result: dict[str, str] = {}
    remaining = {k for k in keys if k}
    if not remaining:
        return result
    for root in (mod_root, game_root):
        loc_dir = root / LOCALISATION_REL
        if not loc_dir.exists():
            continue
        try:
            files = sorted(list(loc_dir.glob("*.yml")) + list(loc_dir.glob("*.yaml")))
        except OSError:
            files = []
        for path in files:
            if not remaining:
                return result
            text = _read_text(path)
            if not text or not any(k in text for k in remaining):
                continue
            for line in text.splitlines():
                m = re.match(r'\s*([A-Za-z0-9_.\-]+):(?:\d+)?\s*"(.*)"\s*$', line)
                if not m or m.group(1) not in remaining:
                    continue
                result[m.group(1)] = m.group(2).replace("\\n", "\n")
                remaining.discard(m.group(1))
    return result


def _next_uid_from_nodes(nodes: list[ChainNode], prefix: str) -> str:
    existing = {n.uid for n in nodes}
    i = 1
    while f"{prefix}_{i}" in existing:
        i += 1
    return f"{prefix}_{i}"


def _event_number_from_id(event_id: str, namespace: str, fallback: int) -> int:
    m = re.fullmatch(rf"{re.escape(namespace)}\.(\d+)", event_id or "")
    if not m:
        return fallback
    try:
        return max(1, int(m.group(1)))
    except ValueError:
        return fallback


def _uid_from_event_keys(namespace: str, title_key: str, event_number: int, nodes: list[ChainNode]) -> str:
    prefix = f"{namespace}_"
    if title_key.startswith(prefix) and title_key.endswith("_title"):
        candidate = _safe_id(title_key[len(prefix):-len("_title")], f"event_{event_number}")
        if candidate and all(n.uid != candidate for n in nodes):
            return candidate
    candidate = f"event_{event_number}"
    if all(n.uid != candidate for n in nodes):
        return candidate
    return _next_uid_from_nodes(nodes, "event")


def _option_effect_text(option_block: str) -> str:
    lines = []
    for line in option_block.splitlines():
        if re.match(r"\s*name\s*=", line):
            continue
        if not line.strip():
            continue
        lines.append(line.rstrip())
    return "\n".join(lines).strip()


def _action_from_option_effect(doc: ChainDocument, option_block: str, option_label: str, x: int, y: int) -> ChainNode | None:
    uid = _next_uid_from_nodes(doc.nodes, "action")

    m = re.search(
        r"\b([A-Z0-9_]{2,4})\s*=\s*\{.*?\bdeclare_war_on\s*=\s*\{\s*target\s*=\s*([A-Z0-9_]{2,4})\s+type\s*=\s*([A-Za-z0-9_]+)",
        option_block,
        re.IGNORECASE | re.DOTALL,
    )
    if m:
        attacker, defender, goal = m.group(1).upper(), m.group(2).upper(), m.group(3)
        return ChainNode(uid, "action", f"Declare war on {defender}", x, y, {
            "action_type": "declare_war",
            "attacker": attacker,
            "defender": defender,
            "war_goal": goal,
        })

    simple_effects = {
        "add_political_power": ("Add Political Power", "add_political_power", "amount"),
        "add_manpower": ("Add Manpower", "add_manpower", "amount"),
        "add_stability": ("Add Stability", "add_stability", "amount"),
        "add_war_support": ("Add War Support", "add_war_support", "amount"),
        "add_ideas": ("Add Idea", "add_ideas", "idea"),
        "remove_ideas": ("Remove Idea", "remove_ideas", "idea"),
        "set_country_flag": ("Set Country Flag", "set_country_flag", "flag"),
        "clr_country_flag": ("Clear Country Flag", "clear_country_flag", "flag"),
    }
    for effect, (title, action_type, value_key) in simple_effects.items():
        m = re.search(
            rf"\b([A-Z0-9_]{{2,4}})\s*=\s*\{{.*?\b{re.escape(effect)}\s*=\s*([A-Za-z0-9_.\-]+)",
            option_block,
            re.IGNORECASE | re.DOTALL,
        )
        if m:
            target, value = m.group(1).upper(), m.group(2)
            data = {"action_type": action_type, "target": target, value_key: value}
            return ChainNode(uid, "action", title, x, y, data)

    m = re.search(r"\b([A-Z0-9_]{2,4})\s*=\s*\{\s*white_peace\s*=\s*([A-Z0-9_]{2,4})\s*\}", option_block, re.IGNORECASE | re.DOTALL)
    if m:
        return ChainNode(uid, "action", f"White peace with {m.group(2).upper()}", x, y, {
            "action_type": "white_peace",
            "country_a": m.group(1).upper(),
            "country_b": m.group(2).upper(),
        })

    custom = _option_effect_text(option_block)
    if custom:
        return ChainNode(uid, "action", f"Custom effect: {option_label[:36]}", x, y, {
            "action_type": "custom_effect_text",
            "custom": custom,
        })
    return None


def _load_saved_focus_hooks(game_root: Path, mod_root: Path, doc: ChainDocument):
    event_nodes = [n for n in doc.nodes if n.kind == "event"]
    if not event_nodes:
        return
    id_to_node = {_event_id(doc, n): n for n in event_nodes}
    event_ids = list(id_to_node)
    seen: set[tuple[str, str]] = set()
    files: list[Path] = []
    for root in (mod_root, game_root):
        folder = root / NATIONAL_FOCUS_REL
        if not folder.exists():
            continue
        try:
            files.extend(p for p in sorted(folder.glob("*.txt")) if not is_backup_file(p))
        except OSError:
            pass

    y = 120
    for path in files:
        text = _read_text(path)
        if not text or not any(event_id in text for event_id in event_ids):
            continue
        for block in _extract_blocks(text, "focus"):
            focus_id = _first(r"\bid\s*=\s*([A-Za-z0-9_\.\-]+)", block, "")
            if not focus_id:
                continue
            for event_id, event_node in id_to_node.items():
                if event_id not in block:
                    continue
                key = (focus_id, event_id)
                if key in seen:
                    continue
                seen.add(key)
                uid = _next_uid_from_nodes(doc.nodes, "focus_hook")
                hook = ChainNode(uid, "focus_hook", "Focus Completion Hook", 80, y, {
                    "focus_id": focus_id,
                    "fire_on_complete": True,
                })
                hook.links.append({"output": "complete", "target": event_node.uid})
                doc.nodes.append(hook)
                y += 120


def load_saved_chain_document(game_root: Path, mod_root: Path, tag: str, display_name: str) -> ChainDocument | None:
    tag = tag.upper()
    # Try new name first; fall back to legacy stateforge_ name for migration.
    event_path = mod_root / EVENTS_REL / f"{tag.lower()}_events.txt"
    if not event_path.exists():
        event_path = mod_root / EVENTS_REL / f"stateforge_{tag.lower()}_event_chains.txt"
    if not event_path.exists():
        return None
    text = _read_text(event_path)
    if not text.strip():
        return None
    namespace = _first(r"\badd_namespace\s*=\s*([A-Za-z0-9_.\-]+)", text, f"{tag.lower()}_chain")
    doc = ChainDocument(tag, namespace, f"{display_name} Event Chain")
    # Try new loc name; fall back to legacy.
    loc_path = mod_root / LOCALISATION_REL / f"{tag.lower()}_events_l_english.yml"
    if not loc_path.exists():
        loc_path = mod_root / LOCALISATION_REL / f"stateforge_{tag.lower()}_event_chains_l_english.yml"
    loc = _load_localisation_map(loc_path)

    option_blocks: dict[str, list[str]] = {}
    pending_event_links: list[tuple[ChainNode, int, str]] = []
    event_blocks: list[tuple[str, str]] = []
    for event_type in EVENT_TYPES:
        event_blocks.extend((event_type, block) for block in _extract_blocks(text, event_type))
    for idx, (event_type, block) in enumerate(event_blocks, start=1):
        event_id = _first(r"\bid\s*=\s*([A-Za-z0-9_.\-]+)", block, f"{namespace}.{idx}")
        event_number = _event_number_from_id(event_id, namespace, idx)
        title_key = _first(r"\btitle\s*=\s*([A-Za-z0-9_.\-]+)", block, "")
        desc_key = _first(r"\bdesc\s*=\s*([A-Za-z0-9_.\-]+)", block, "")
        uid = _uid_from_event_keys(namespace, title_key, event_number, doc.nodes)
        trigger_block = (_extract_blocks(block, "trigger") or [""])[0]
        receiver = _first(r"\btag\s*=\s*([A-Z0-9_]{2,4})", trigger_block, tag).upper()
        picture = _first(r"\bpicture\s*=\s*([A-Za-z0-9_.\-]+)", block, "GFX_report_event_001")
        picture_path = _resolve_sprite_texture(game_root, mod_root, picture)
        timeout = _first(r"\btimeout_days\s*=\s*(\d+)", block, "")
        trigger_date = _first(r"\bdate\s*(?:>|>=|=)\s*([0-9]{1,4}\.[0-9]{1,2}\.[0-9]{1,2})", trigger_block, "")
        mtth_block = (_extract_blocks(block, "mean_time_to_happen") or [""])[0]
        mtth_days = _first(r"\bdays\s*=\s*(\d+)", mtth_block, "1")
        triggered_only = _first(r"\bis_triggered_only\s*=\s*(yes|no)", block, "yes").lower()
        trigger_mode = "date" if trigger_date or triggered_only == "no" else "manual"
        fire_once = _first(r"\bfire_only_once\s*=\s*(yes|no)", block, "yes")
        opts: list[str] = []
        opt_blocks = _extract_blocks(block, "option")
        for opt_idx, opt_block in enumerate(opt_blocks[:MAX_EVENT_OPTIONS], start=1):
            name_key = _first(r"\bname\s*=\s*([A-Za-z0-9_.\-]+)", opt_block, "")
            opts.append(loc.get(name_key, name_key or f"Option {opt_idx}"))
        if not opts:
            opts = ["Option A"]
        node = ChainNode(uid, "event", loc.get(title_key, title_key or f"Event {event_number}"), 260, 120 + (idx - 1) * 150, {
            "event_type": event_type,
            "receiver": receiver,
            "event_title": loc.get(title_key, title_key or f"Event {event_number}"),
            "event_desc": loc.get(desc_key, ""),
            "event_picture": picture,
            "event_number": str(event_number),
            "event_id": event_id,
            "options": opts,
            "trigger_mode": trigger_mode,
            "trigger_date": trigger_date,
            "mean_time_days": mtth_days,
            "fire_only_once": fire_once,
        })
        if timeout:
            node.data["event_timeout_days"] = timeout
        if picture_path:
            node.data["event_picture_path"] = str(picture_path)
        doc.nodes.append(node)
        option_blocks[node.uid] = opt_blocks[:MAX_EVENT_OPTIONS]

    event_by_id = {_event_id(doc, n): n for n in doc.nodes if n.kind == "event"}
    for node in [n for n in doc.nodes if n.kind == "event"]:
        for opt_idx, opt_block in enumerate(option_blocks.get(node.uid, []), start=1):
            linked = False
            for event_id, target in event_by_id.items():
                if event_id == _event_id(doc, node):
                    continue
                if re.search(rf"\b(?:country_event|news_event)\s*=\s*\{{[^{{}}]*\bid\s*=\s*{re.escape(event_id)}\b", opt_block, re.IGNORECASE | re.DOTALL):
                    node.links.append({"output": f"option_{opt_idx}", "target": target.uid})
                    linked = True
                    break
            if linked:
                continue
            action = _action_from_option_effect(doc, opt_block, node.data.get("options", ["Option"])[opt_idx - 1], node.x + 320, node.y + (opt_idx - 1) * 95)
            if action:
                doc.nodes.append(action)
                node.links.append({"output": f"option_{opt_idx}", "target": action.uid})

    if not any(n.kind == "event" for n in doc.nodes):
        return None
    _load_saved_focus_hooks(game_root, mod_root, doc)
    return doc


def _full_event_id(raw_id: str, namespace: str, fallback_index: int) -> str:
    raw_id = (raw_id or "").strip()
    if re.fullmatch(r"\d+", raw_id) and namespace:
        return f"{namespace}.{raw_id}"
    if re.fullmatch(r"[A-Za-z0-9_.\-]+\.\d+", raw_id):
        return raw_id
    return f"{namespace}.{fallback_index}" if namespace else raw_id


def load_existing_country_event_document(
    game_root: Path,
    mod_root: Path,
    tag: str,
    display_name: str,
    scan: ExistingScan,
    *,
    max_events: int = 80,
) -> ChainDocument | None:
    """Build read-only reference nodes from existing country events.

    This is a recovery/view path for countries whose focus tree fires
    vanilla/DLC or manually-authored events rather than StateForge-owned
    `TAG_events.txt` files. External event nodes are not
    written back by `build_events_text`; they are safe references for viewing
    and for focus-hook links.
    """
    tag = tag.upper()
    doc = ChainDocument(tag, f"{tag.lower()}_chain", f"{display_name} Event References")
    parsed: list[tuple[ChainNode, str, str, list[str], Path]] = []
    loc_keys: set[str] = set()
    seen_ids: set[str] = set()

    for path in scan.events:
        if len(parsed) >= max_events:
            break
        text = _read_text(path)
        if not text:
            continue
        namespace = _first(r"\badd_namespace\s*=\s*([A-Za-z0-9_.\-]+)", text, "")
        for idx, block in enumerate(_extract_blocks(text, "country_event"), start=1):
            raw_id = _first(r"\bid\s*=\s*([A-Za-z0-9_.\-]+)", block, "")
            event_id = _full_event_id(raw_id, namespace, idx)
            trigger_block = (_extract_blocks(block, "trigger") or [""])[0]
            receiver = _first(r"\btag\s*=\s*([A-Z0-9_]{2,4})", trigger_block, "").upper()
            event_hay = f"{event_id} {namespace} {receiver}".upper()
            if tag not in event_hay:
                continue
            if event_id in seen_ids:
                continue
            seen_ids.add(event_id)
            title_key = _first(r"\btitle\s*=\s*([A-Za-z0-9_.\-]+)", block, "")
            desc_key = _first(r"\bdesc\s*=\s*([A-Za-z0-9_.\-]+)", block, "")
            picture = _first(r"\bpicture\s*=\s*([A-Za-z0-9_.\-]+)", block, "GFX_report_event_001")
            option_keys: list[str] = []
            for opt_block in _extract_blocks(block, "option")[:MAX_EVENT_OPTIONS]:
                option_keys.append(_first(r"\bname\s*=\s*([A-Za-z0-9_.\-]+)", opt_block, ""))
            loc_keys.update(k for k in [title_key, desc_key, *option_keys] if k)
            uid = _safe_id(f"external_{event_id.replace('.', '_')}", _next_uid_from_nodes(doc.nodes, "external_event"))
            node = ChainNode(uid, "event", title_key or event_id, 260, 120 + len(parsed) * 150, {
                "receiver": receiver or tag,
                "event_title": title_key or event_id,
                "event_desc": desc_key or "",
                "event_picture": picture,
                "event_id": event_id,
                "options": option_keys or ["Option A"],
                "external_source": True,
                "source_path": str(path),
            })
            texture = _resolve_sprite_texture(game_root, mod_root, picture)
            if texture:
                node.data["event_picture_path"] = str(texture)
            doc.nodes.append(node)
            parsed.append((node, title_key, desc_key, option_keys, path))
            if len(parsed) >= max_events:
                break

    if not parsed:
        return None

    loc = _load_localisation_keys(game_root, mod_root, loc_keys)
    for node, title_key, desc_key, option_keys, _path in parsed:
        node.title = loc.get(title_key, title_key or node.data["event_id"])
        node.data["event_title"] = node.title
        node.data["event_desc"] = loc.get(desc_key, desc_key or "")
        opts = [loc.get(k, k) for k in option_keys if k]
        node.data["options"] = opts[:MAX_EVENT_OPTIONS] or ["Option A"]

    _load_saved_focus_hooks(game_root, mod_root, doc)
    return doc


# ---------------------------------------------------------------------------
# code generation
# ---------------------------------------------------------------------------


def _event_number_for(nodes: list[ChainNode], node: ChainNode) -> int:
    events = [n for n in nodes if n.kind == "event"]
    return events.index(node) + 1 if node in events else 1


def _event_id(doc: ChainDocument, node: ChainNode) -> str:
    if node.kind != "event":
        return ""
    stored = str(node.data.get("event_id", "")).strip()
    if re.fullmatch(r"[A-Za-z0-9_.\-]+\.\d+", stored):
        return stored
    stored_number = str(node.data.get("event_number", "")).strip()
    if stored_number.isdigit():
        return f"{doc.namespace}.{int(stored_number)}"
    return f"{doc.namespace}.{_event_number_for(doc.nodes, node)}"


def _loc_key(doc: ChainDocument, node: ChainNode, suffix: str = "") -> str:
    return f"{doc.namespace}_{node.uid}{suffix}"


def _event_picture_sprite_defs(text: str) -> dict[str, str]:
    defs: dict[str, str] = {}
    pattern = re.compile(r"\bspriteType\s*=\s*\{", re.IGNORECASE)
    pos = 0
    while True:
        match = pattern.search(text, pos)
        if not match:
            return defs
        brace = text.find("{", match.start())
        block, end = _matching_brace_block(text, brace)
        pos = max(end + 1, match.end())
        name = normalise_gfx_name(_first(r'\bname\s*=\s*"([^"]+)"', block, ""))
        texture = _first(r'\btexturefile\s*=\s*"([^"]+)"', block, "")
        if name and texture:
            defs[name] = texture.replace("\\", "/")


def _build_event_picture_gfx_text(defs: dict[str, str]) -> str:
    lines = ["spriteTypes = {"]
    for name in sorted(defs):
        lines.extend([
            "\tspriteType = {",
            f"\t\tname = \"{name}\"",
            f"\t\ttexturefile = \"{defs[name]}\"",
            "\t}",
        ])
    lines.append("}")
    return "\n".join(lines) + "\n"


def _import_event_picture(mod_root: Path, doc: ChainDocument, node: ChainNode, source_path: Path) -> tuple[str, Path, Path]:
    if Image is None:
        raise RuntimeError("Pillow is required to import event pictures. Run INSTALL_REQUIREMENTS.bat first.")
    if source_path.suffix.lower() not in {".png", ".jpg", ".jpeg", ".bmp", ".tga"}:
        raise ValueError("Event pictures must be imported from PNG, JPG, BMP, or TGA images.")
    sprite_name = _safe_id(f"GFX_stateforge_{doc.tag.lower()}_{node.uid}_event_picture", f"GFX_stateforge_{doc.tag.lower()}_event_picture")
    file_name = f"{doc.tag.lower()}_{node.uid}_event_picture.tga"
    image_path = mod_root / EVENT_PICTURES_REL / file_name
    guard_path(image_path)  # hard-lock: never write an event picture into the game folder
    image_path.parent.mkdir(parents=True, exist_ok=True)
    if image_path.exists():
        safe_backup_file(image_path, mod_root, label="event_picture")
    with Image.open(source_path) as im:
        im = im.convert("RGBA")
        im = _center_crop_to_aspect(im, EVENT_PICTURE_SIZE[0] / EVENT_PICTURE_SIZE[1])
        im = im.resize(EVENT_PICTURE_SIZE, Image.LANCZOS)
        im.save(image_path, format="TGA")

    gfx_path = mod_root / "interface" / f"stateforge_{doc.tag.lower()}_event_pictures.gfx"
    gfx_path.parent.mkdir(parents=True, exist_ok=True)
    text = _read_text(gfx_path)
    sprite_defs = _event_picture_sprite_defs(text)
    sprite_defs[sprite_name] = f"{EVENT_PICTURES_REL}/{file_name}"
    text = _build_event_picture_gfx_text(sprite_defs)
    if not ensure_balanced(text):
        raise ValueError("Generated event picture .gfx file would have mismatched braces.")
    if gfx_path.exists():
        safe_backup_file(gfx_path, mod_root, label="event_picture")
    _write_text(gfx_path, text)
    clear_gfx_caches()
    return sprite_name, image_path, gfx_path


def _state_name_to_id(value: str) -> str:
    # Accept either raw numeric ID or "85 - Danzig" style labels.
    m = re.search(r"\d+", value or "")
    return m.group(0) if m else "0"


def _country_effect_lines(ind: str, target_tag: str, scope_tag: str, effects: list[str]) -> list[str]:
    """Write country effects directly when already in that country scope."""
    target = (target_tag or "").strip().upper()
    scope = (scope_tag or "").strip().upper()
    if target and target == scope:
        return [f"{ind}{effect}" for effect in effects]
    lines = [f"{ind}{target_tag} = {{"]
    lines.extend(f"{ind}\t{effect}" for effect in effects)
    lines.append(f"{ind}}}")
    return lines


def _build_action_effect(
    doc: ChainDocument,
    action: ChainNode,
    depth: int = 2,
    scope_tag: str | None = None,
) -> list[str]:
    t = action.data.get("action_type", "custom_effect_text")
    d = action.data
    ind = "\t" * depth
    current_scope = (scope_tag or doc.tag).strip().upper()
    lines: list[str] = []

    if t == "transfer_state":
        to_tag = _safe_id(d.get("to_tag", doc.tag).upper(), doc.tag)
        state_ids = d.get("states", [])
        if not state_ids:
            single = _state_name_to_id(d.get("state", "0"))
            state_ids = [single]
        for sid in state_ids:
            lines.extend(_country_effect_lines(ind, to_tag, current_scope, [f"transfer_state = {sid}"]))
    elif t == "peace_and_transfer_states":
        a = _safe_id(d.get("country_a", doc.tag).upper(), doc.tag)
        b = _safe_id(d.get("country_b", "POL").upper(), "POL")
        to_tag = _safe_id(d.get("to_tag", doc.tag).upper(), doc.tag)
        state_ids = d.get("states", [])
        if not state_ids:
            single = _state_name_to_id(d.get("state", "0"))
            state_ids = [single]
        lines.extend(_country_effect_lines(ind, a, current_scope, [f"white_peace = {b}"]))
        for sid in state_ids:
            lines.extend(_country_effect_lines(ind, to_tag, current_scope, [f"transfer_state = {sid}"]))
    elif t == "conditional_white_peace":
        controller = _safe_id(d.get("controller", doc.tag).upper(), doc.tag)
        province = _int_text(d.get("province", "0"), "0", 0, 999999)
        a = _safe_id(d.get("country_a", doc.tag).upper(), doc.tag)
        b = _safe_id(d.get("country_b", "POL").upper(), "POL")
        lines.extend([
            f"{ind}if = {{",
            f"{ind}\tlimit = {{",
            f"{ind}\t\t{controller} = {{",
            f"{ind}\t\t\tcontrols_province = {province}",
            f"{ind}\t\t}}",
            f"{ind}\t}}",
        ])
        lines.extend(_country_effect_lines(ind + "\t", a, current_scope, [f"white_peace = {b}"]))
        lines.append(f"{ind}}}")
    elif t == "declare_war":
        attacker = _safe_id(d.get("attacker", doc.tag).upper(), doc.tag)
        defender = _safe_id(d.get("defender", "POL").upper(), "POL")
        goal = _safe_id(d.get("war_goal", "annex_everything"), "annex_everything")
        lines.extend(_country_effect_lines(
            ind, attacker, current_scope,
            [f"declare_war_on = {{ target = {defender} type = {goal} }}"],
        ))
    elif t == "white_peace":
        a = _safe_id(d.get("country_a", doc.tag).upper(), doc.tag)
        b = _safe_id(d.get("country_b", "POL").upper(), "POL")
        lines.extend(_country_effect_lines(ind, a, current_scope, [f"white_peace = {b}"]))
    elif t == "add_political_power":
        tag = _safe_id(d.get("target", doc.tag).upper(), doc.tag)
        amount = d.get("amount", "50") or "50"
        lines.extend(_country_effect_lines(ind, tag, current_scope, [f"add_political_power = {amount}"]))
    elif t == "add_manpower":
        tag = _safe_id(d.get("target", doc.tag).upper(), doc.tag)
        amount = d.get("amount", "5000") or "5000"
        lines.extend(_country_effect_lines(ind, tag, current_scope, [f"add_manpower = {amount}"]))
    elif t == "add_ideas":
        tag = _safe_id(d.get("target", doc.tag).upper(), doc.tag)
        idea = _safe_id(d.get("idea", "idea_id_here"), "idea_id_here")
        lines.extend(_country_effect_lines(ind, tag, current_scope, [f"add_ideas = {idea}"]))
    elif t == "remove_ideas":
        tag = _safe_id(d.get("target", doc.tag).upper(), doc.tag)
        idea = _safe_id(d.get("idea", "idea_id_here"), "idea_id_here")
        lines.extend(_country_effect_lines(ind, tag, current_scope, [f"remove_ideas = {idea}"]))
    elif t == "set_country_flag":
        tag = _safe_id(d.get("target", doc.tag).upper(), doc.tag)
        flag = _safe_id(d.get("flag", f"{doc.tag}_chain_flag"), f"{doc.tag}_chain_flag")
        lines.extend(_country_effect_lines(ind, tag, current_scope, [f"set_country_flag = {flag}"]))
    elif t == "set_global_flag":
        flag = _safe_id(d.get("flag", f"{doc.tag}_global_chain_flag"), f"{doc.tag}_global_chain_flag")
        lines.append(f"{ind}set_global_flag = {flag}")
    elif t == "clear_global_flag":
        flag = _safe_id(d.get("flag", f"{doc.tag}_global_chain_flag"), f"{doc.tag}_global_chain_flag")
        lines.append(f"{ind}clr_global_flag = {flag}")
    elif t == "country_event":
        target = _safe_id(d.get("target", doc.tag).upper(), doc.tag)
        ev = d.get("event_id", f"{doc.namespace}.1")
        days = d.get("days", "1") or "1"
        lines.extend(_country_effect_lines(ind, target, current_scope, [f"country_event = {{ id = {ev} days = {days} }}"]))
    elif t == "news_event":
        ev = d.get("event_id", "news_event_id_here")
        days = d.get("days", "1") or "1"
        lines.append(f"{ind}news_event = {{ id = {ev} days = {days} }}")
    elif t == "every_country_event":
        ev = d.get("event_id", f"{doc.namespace}.1") or f"{doc.namespace}.1"
        days = _int_text(d.get("days", "1"), "1", 0, 36500)
        limit = (d.get("limit", "always = yes") or "always = yes").strip()
        lines.extend([f"{ind}every_country = {{", f"{ind}\tlimit = {{"])
        for line in limit.splitlines():
            if line.strip():
                lines.append(f"{ind}\t\t{line.strip()}")
        lines.extend([
            f"{ind}\t}}",
            f"{ind}\tcountry_event = {{ id = {ev} days = {days} }}",
            f"{ind}}}",
        ])
    elif t == "add_stability":
        tag = _safe_id(d.get("target", doc.tag).upper(), doc.tag)
        amount = d.get("amount", "0.05") or "0.05"
        lines.extend(_country_effect_lines(ind, tag, current_scope, [f"add_stability = {amount}"]))
    elif t == "add_war_support":
        tag = _safe_id(d.get("target", doc.tag).upper(), doc.tag)
        amount = d.get("amount", "0.05") or "0.05"
        lines.extend(_country_effect_lines(ind, tag, current_scope, [f"add_war_support = {amount}"]))
    elif t == "clear_country_flag":
        tag = _safe_id(d.get("target", doc.tag).upper(), doc.tag)
        flag = _safe_id(d.get("flag", f"{doc.tag}_chain_flag"), f"{doc.tag}_chain_flag")
        lines.extend(_country_effect_lines(ind, tag, current_scope, [f"clr_country_flag = {flag}"]))
    elif t == "create_wargoal":
        tag = _safe_id(d.get("attacker", doc.tag).upper(), doc.tag)
        target = _safe_id(d.get("defender", "COUNTRY_TAG").upper(), "COUNTRY_TAG")
        goal = d.get("war_goal", "annex_everything") or "annex_everything"
        lines.extend(_country_effect_lines(ind, tag, current_scope, [f"create_wargoal = {{ type = {goal} target = {target} }}"]))
    elif t == "puppet":
        master = _safe_id(d.get("master", doc.tag).upper(), doc.tag)
        subject = _safe_id(d.get("subject", "COUNTRY_TAG").upper(), "COUNTRY_TAG")
        lines.extend(_country_effect_lines(ind, master, current_scope, [f"puppet = {subject}"]))
    elif t == "annex_country":
        master = _safe_id(d.get("master", doc.tag).upper(), doc.tag)
        target = _safe_id(d.get("subject", "COUNTRY_TAG").upper(), "COUNTRY_TAG")
        lines.extend(_country_effect_lines(
            ind, master, current_scope,
            [f"annex_country = {{ target = {target} transfer_troops = yes }}"],
        ))
    elif t == "create_faction":
        tag = _safe_id(d.get("target", doc.tag).upper(), doc.tag)
        name = d.get("faction_name", f"{doc.tag}_faction") or f"{doc.tag}_faction"
        lines.extend(_country_effect_lines(ind, tag, current_scope, [f"create_faction = \"{name}\""]))
    elif t == "add_to_faction":
        leader = _safe_id(d.get("leader", doc.tag).upper(), doc.tag)
        member = _safe_id(d.get("member", "COUNTRY_TAG").upper(), "COUNTRY_TAG")
        lines.extend(_country_effect_lines(ind, leader, current_scope, [f"add_to_faction = {member}"]))
    elif t == "leave_faction":
        tag = _safe_id(d.get("target", doc.tag).upper(), doc.tag)
        lines.extend(_country_effect_lines(ind, tag, current_scope, ["leave_faction = yes"]))
    elif t == "set_ruling_party":
        tag = _safe_id(d.get("target", doc.tag).upper(), doc.tag)
        ideology = d.get("ideology", "fascism") or "fascism"
        lines.extend(_country_effect_lines(
            ind, tag, current_scope,
            [f"set_politics = {{ ruling_party = {ideology} elections_allowed = no }}"],
        ))
    elif t == "add_popularity":
        tag = _safe_id(d.get("target", doc.tag).upper(), doc.tag)
        ideology = d.get("ideology", "fascism") or "fascism"
        amount = d.get("amount", "0.1") or "0.1"
        lines.extend(_country_effect_lines(
            ind, tag, current_scope,
            [f"add_popularity = {{ ideology = {ideology} popularity = {amount} }}"],
        ))
    elif t == "add_state_claim":
        tag = _safe_id(d.get("target", doc.tag).upper(), doc.tag)
        state_id = _state_name_to_id(d.get("state", "0"))
        lines.extend(_country_effect_lines(ind, tag, current_scope, [f"{state_id} = {{ add_claim_by = {tag} }}"]))
    elif t == "release_puppet":
        # puppet = TAG is the correct HOI4 effect to create a puppet.
        # 'release = TAG' is a peace-conference-only token and invalid here.
        # 'give_independence = TAG' releases an existing puppet to independence.
        tag = _safe_id(d.get("master", doc.tag).upper(), doc.tag)
        subject = _safe_id(d.get("subject", "POL").upper(), "POL")
        lines.extend(_country_effect_lines(ind, tag, current_scope, [f"puppet = {subject}"]))
    elif t == "add_equipment_to_stockpile":
        tag = _safe_id(d.get("target", doc.tag).upper(), doc.tag)
        equip = d.get("equipment", "infantry_equipment_1") or "infantry_equipment_1"
        amount = d.get("amount", "500") or "500"
        lines.extend(_country_effect_lines(
            ind, tag, current_scope,
            [f"add_equipment_to_stockpile = {{ type = {equip} amount = {amount} producer = {tag} }}"],
        ))
    elif t == "add_tech_bonus":
        tag = _safe_id(d.get("target", doc.tag).upper(), doc.tag)
        cat = d.get("category", "infantry_weapons") or "infantry_weapons"
        bonus = d.get("bonus", "0.5") or "0.5"
        lines.extend(_country_effect_lines(
            ind, tag, current_scope,
            [f"add_tech_bonus = {{ name = sf_bonus bonus = {bonus} uses = 1 category = {cat} }}"],
        ))
    else:
        custom = d.get("custom", "# custom effect here") or "# custom effect here"
        for line in custom.splitlines():
            lines.append(f"{ind}{line}")
    # Extra raw effects (extra_effect_1 / ... / extra_effect_N)
    for i in range(1, MAX_ACTION_EXTRA_EFFECTS + 1):
        extra = d.get(f"extra_effect_{i}", "").strip()
        if extra:
            for line in extra.splitlines():
                lines.append(f"{ind}{line}")
    return lines


def _build_trigger_limit(doc: ChainDocument, trigger: ChainNode, depth: int = 3) -> list[str]:
    t = trigger.data.get("trigger_type", "controls_state")
    d = trigger.data
    ind = "\t" * depth
    lines: list[str] = []
    if t == "controls_state":
        state_id = _state_name_to_id(d.get("state", "0"))
        tag = _safe_id(d.get("country", doc.tag).upper(), doc.tag)
        lines.extend([f"{ind}{state_id} = {{", f"{ind}\tis_controlled_by = {tag}", f"{ind}}}"])
    elif t == "controls_province":
        province = _int_text(d.get("province", "0"), "0", 0, 999999)
        tag = _safe_id(d.get("country", doc.tag).upper(), doc.tag)
        lines.extend([f"{ind}{tag} = {{", f"{ind}\tcontrols_province = {province}", f"{ind}}}"])
    elif t == "owns_state":
        state_id = _state_name_to_id(d.get("state", "0"))
        tag = _safe_id(d.get("country", doc.tag).upper(), doc.tag)
        lines.extend([f"{ind}{state_id} = {{", f"{ind}\tis_owned_by = {tag}", f"{ind}}}"])
    elif t == "has_full_control_of_state":
        state_id = _state_name_to_id(d.get("state", "0"))
        tag = _safe_id(d.get("country", doc.tag).upper(), doc.tag)
        lines.extend([f"{ind}{tag} = {{", f"{ind}\thas_full_control_of_state = {state_id}", f"{ind}}}"])
    elif t == "at_war":
        a = _safe_id(d.get("country_a", doc.tag).upper(), doc.tag)
        b = _safe_id(d.get("country_b", "POL").upper(), "POL")
        lines.extend([f"{ind}{a} = {{", f"{ind}\thas_war_with = {b}", f"{ind}}}"])
    elif t == "not_at_war":
        tag = _safe_id(d.get("country", doc.tag).upper(), doc.tag)
        lines.extend([f"{ind}{tag} = {{", f"{ind}\tNOT = {{ has_war = yes }}", f"{ind}}}"])
    elif t == "has_country_flag":
        tag = _safe_id(d.get("country", doc.tag).upper(), doc.tag)
        flag = _safe_id(d.get("flag", f"{doc.tag}_chain_flag"), f"{doc.tag}_chain_flag")
        lines.extend([f"{ind}{tag} = {{", f"{ind}\thas_country_flag = {flag}", f"{ind}}}"])
    elif t == "has_global_flag":
        flag = _safe_id(d.get("flag", f"{doc.tag}_global_chain_flag"), f"{doc.tag}_global_chain_flag")
        lines.append(f"{ind}has_global_flag = {flag}")
    elif t == "date_after":
        date_value = d.get("date", "1939.1.1") or "1939.1.1"
        lines.append(f"{ind}date > {date_value}")
    elif t == "has_war":
        tag = _safe_id(d.get("country", doc.tag).upper(), doc.tag)
        lines.extend([f"{ind}{tag} = {{", f"{ind}\thas_war = yes", f"{ind}}}"])
    elif t == "has_government":
        tag = _safe_id(d.get("country", doc.tag).upper(), doc.tag)
        ideology = d.get("ideology", "fascism") or "fascism"
        lines.extend([f"{ind}{tag} = {{", f"{ind}\thas_government = {ideology}", f"{ind}}}"])
    elif t == "has_idea":
        tag = _safe_id(d.get("country", doc.tag).upper(), doc.tag)
        idea = d.get("idea", "idea_id_here") or "idea_id_here"
        lines.extend([f"{ind}{tag} = {{", f"{ind}\thas_idea = {idea}", f"{ind}}}"])
    elif t == "has_tech":
        tag = _safe_id(d.get("country", doc.tag).upper(), doc.tag)
        tech = d.get("tech", "tech_id_here") or "tech_id_here"
        lines.extend([f"{ind}{tag} = {{", f"{ind}\thas_tech = {tech}", f"{ind}}}"])
    elif t == "has_political_power":
        # HOI4 has no 'has_political_power' trigger for accumulated PP.
        # 'political_power_daily >= X' checks daily PP gain (valid HOI4 trigger).
        # To check accumulated PP, use a scripted trigger with check_variable instead.
        tag = _safe_id(d.get("country", doc.tag).upper(), doc.tag)
        amount = d.get("amount", "1") or "1"
        lines.extend([
            f"{ind}{tag} = {{",
            f"{ind}\t# NOTE: Checks daily PP gain, not stored PP. Replace if you need stored PP.",
            f"{ind}\tpolitical_power_daily >= {amount}",
            f"{ind}}}",
        ])
    elif t == "has_stability":
        tag = _safe_id(d.get("country", doc.tag).upper(), doc.tag)
        amount = d.get("amount", "0.5") or "0.5"
        lines.extend([f"{ind}{tag} = {{", f"{ind}\thas_stability >= {amount}", f"{ind}}}"])
    elif t == "has_war_support":
        tag = _safe_id(d.get("country", doc.tag).upper(), doc.tag)
        amount = d.get("amount", "0.5") or "0.5"
        lines.extend([f"{ind}{tag} = {{", f"{ind}\thas_war_support >= {amount}", f"{ind}}}"])
    elif t == "is_faction_leader":
        tag = _safe_id(d.get("country", doc.tag).upper(), doc.tag)
        lines.extend([f"{ind}{tag} = {{", f"{ind}\tis_faction_leader = yes", f"{ind}}}"])
    elif t == "is_in_faction_with":
        tag_a = _safe_id(d.get("country_a", doc.tag).upper(), doc.tag)
        tag_b = _safe_id(d.get("country_b", "POL").upper(), "POL")
        lines.extend([f"{ind}{tag_a} = {{", f"{ind}\tis_in_faction_with = {tag_b}", f"{ind}}}"])
    elif t == "has_capitulated":
        tag = _safe_id(d.get("country", "POL").upper(), "POL")
        lines.extend([f"{ind}{tag} = {{", f"{ind}\thas_capitulated = yes", f"{ind}}}"])
    elif t == "num_divisions":
        # HOI4 has no 'num_divisions' trigger. Use 'num_of_troops' to measure
        # total troop strength (counts individual units/battalions, not divisions).
        # For an exact division count, a scripted trigger is required.
        tag = _safe_id(d.get("country", doc.tag).upper(), doc.tag)
        count = d.get("amount", "10") or "10"
        lines.extend([
            f"{ind}{tag} = {{",
            f"{ind}\t# NOTE: num_of_troops counts battalion strength, not full divisions.",
            f"{ind}\tnum_of_troops >= {count}",
            f"{ind}}}",
        ])
    elif t == "strength_ratio":
        tag_a = _safe_id(d.get("country_a", doc.tag).upper(), doc.tag)
        tag_b = _safe_id(d.get("country_b", "POL").upper(), "POL")
        ratio = d.get("ratio", "1.5") or "1.5"
        lines.extend([f"{ind}compare_countries_strength = {{", f"{ind}\tcountry_a = {tag_a}", f"{ind}\tcountry_b = {tag_b}", f"{ind}\tstrength_ratio >= {ratio}", f"{ind}}}"])
    else:
        custom = d.get("custom", "always = yes") or "always = yes"
        for line in custom.splitlines():
            lines.append(f"{ind}{line}")
    return lines


def _effects_for_target(
    doc: ChainDocument,
    nodes_by_id: dict[str, ChainNode],
    target_id: str,
    depth: int = 3,
    scope_tag: str | None = None,
    visited: set[str] | None = None,
) -> list[str]:
    target = nodes_by_id.get(target_id)
    if not target:
        return []
    ind = "\t" * depth
    visited = set(visited or set())
    if target.uid in visited:
        return [f"{ind}# StateForge skipped a repeated node link to avoid an infinite loop: {target.title}"]
    visited.add(target.uid)
    current_scope = (scope_tag or doc.tag).strip().upper()
    if target.kind == "event":
        event_type = target.data.get("event_type", "country_event")
        if event_type == "news_event":
            return [f"{ind}news_event = {{ id = {_event_id(doc, target)} days = 1 }}"]
        receiver = _safe_id(target.data.get("receiver", doc.tag).upper(), doc.tag)
        return _country_effect_lines(
            ind, receiver, current_scope,
            [f"country_event = {{ id = {_event_id(doc, target)} days = 1 }}"],
        )
    if target.kind == "action":
        lines = _build_action_effect(doc, target, depth, scope_tag=current_scope)
        for link in target.links:
            if link.get("output", "next") in {"next", "complete", "success"}:
                lines.extend(_effects_for_target(
                    doc, nodes_by_id, link.get("target", ""), depth,
                    scope_tag=current_scope, visited=visited.copy(),
                ))
        return lines
    if target.kind == "trigger":
        lines = [f"{ind}if = {{", f"{ind}\tlimit = {{"]
        lines.extend(_build_trigger_limit(doc, target, depth + 2))
        lines.append(f"{ind}\t}}")
        for link in target.links:
            lines.extend(_effects_for_target(
                doc, nodes_by_id, link.get("target", ""), depth + 1,
                scope_tag=current_scope, visited=visited.copy(),
            ))
        lines.append(f"{ind}}}")
        return lines
    if target.kind == "decision":
        return [f"{ind}# Decision node {target.title} is written to common/decisions, not fired directly."]
    if target.kind == "focus_hook":
        return [f"{ind}# Focus hook node is handled by patching the focus completion reward."]
    return []


def build_events_text(doc: ChainDocument) -> str:
    nodes_by_id = {n.uid: n for n in doc.nodes}
    lines = [
        *_generation_rule_lines(),
        f"# Chain: {doc.name}",
        f"add_namespace = {doc.namespace}",
        "",
    ]
    for node in doc.nodes:
        if node.kind != "event" or node.data.get("external_source"):
            continue
        event_type = node.data.get("event_type", "country_event")
        if event_type not in EVENT_TYPES:
            event_type = "country_event"
        receiver = _safe_id(node.data.get("receiver", doc.tag).upper(), doc.tag)
        title_key = _loc_key(doc, node, "_title")
        desc_key = _loc_key(doc, node, "_desc")
        picture = normalise_gfx_name(node.data.get("event_picture", SAFE_EVENT_PICTURE), SAFE_EVENT_PICTURE)
        timeout_raw = str(node.data.get("event_timeout_days", "")).strip()
        timeout_days = 0
        if timeout_raw:
            try:
                timeout_days = max(0, min(3650, int(timeout_raw)))
            except ValueError:
                timeout_days = 0
        trigger_mode = node.data.get("trigger_mode", "manual")
        trigger_date = str(node.data.get("trigger_date", "")).strip()
        mean_time_days = _int_text(node.data.get("mean_time_days", "1"), "1", 1, 3650)
        fire_once = _yes_no(node.data.get("fire_only_once", "yes"), "yes")

        lines.extend([
            f"{event_type} = {{",
            f"\tid = {_event_id(doc, node)}",
            f"\ttitle = {title_key}",
            f"\tdesc = {desc_key}",
            f"\tpicture = {picture}",
        ])
        if timeout_days:
            lines.append(f"\ttimeout_days = {timeout_days}")
        if trigger_mode == "date" and trigger_date:
            lines.append("\tis_triggered_only = no")
            if fire_once == "yes":
                lines.append("\tfire_only_once = yes")
            lines.extend(["", "\ttrigger = {"])
            if event_type == "country_event":
                lines.append(f"\t\ttag = {receiver}")
            else:
                lines.append("\t\talways = yes")
            lines.append(f"\t\tdate > {trigger_date}")
            lines.extend([
                "\t}",
                "",
                "\tmean_time_to_happen = {",
                f"\t\tdays = {mean_time_days}",
                "\t}",
                "",
            ])
        else:
            lines.extend([
                "\tis_triggered_only = yes",
                "",
                "\ttrigger = {",
            ])
            if event_type == "country_event":
                lines.append(f"\t\ttag = {receiver}")
            else:
                lines.append("\t\talways = yes")
            lines.extend(["\t}", ""])
        opts = [o.strip() for o in node.data.get("options", ["Option A"]) if str(o).strip()][:MAX_EVENT_OPTIONS]
        if not opts:
            opts = ["Option A"]
        for idx, opt in enumerate(opts, start=1):
            out_name = f"option_{idx}"
            loc_key = _loc_key(doc, node, f"_option_{idx}")
            lines.extend(["\toption = {", f"\t\tname = {loc_key}"])
            linked = [l.get("target", "") for l in node.links if l.get("output") == out_name]
            if not linked:
                lines.append("\t\t# No connected effect yet.")
            for target_id in linked:
                lines.extend(_effects_for_target(
                    doc, nodes_by_id, target_id, depth=2,
                    scope_tag=receiver,
                ))
            lines.append("\t}")
            lines.append("")
        lines.append("}")
        lines.append("")
    return "\n".join(lines)


def build_localisation_text(doc: ChainDocument) -> str:
    lines = ["l_english:"]
    for node in doc.nodes:
        if node.kind == "event" and not node.data.get("external_source"):
            lines.append(f' {_loc_key(doc, node, "_title")}:0 "{_escape_loc(node.data.get("event_title", node.title))}"')
            lines.append(f' {_loc_key(doc, node, "_desc")}:0 "{_escape_loc(node.data.get("event_desc", "Event description."))}"')
            opts = [o.strip() for o in node.data.get("options", ["Option A"]) if str(o).strip()][:MAX_EVENT_OPTIONS]
            if not opts:
                opts = ["Option A"]
            for idx, opt in enumerate(opts, start=1):
                lines.append(f' {_loc_key(doc, node, f"_option_{idx}")}:0 "{_escape_loc(opt)}"')
        elif node.kind == "decision":
            did = _safe_id(node.data.get("decision_id", node.uid), node.uid)
            lines.append(f' {did}:0 "{_escape_loc(node.data.get("title", node.title))}"')
            lines.append(f' {did}_desc:0 "{_escape_loc(node.data.get("desc", "Decision description."))}"')
    return "\n".join(lines) + "\n"


def build_decision_category_text(doc: ChainDocument) -> str:
    """Generate the category definition file required by HOI4.

    HOI4 will not show decisions in the decisions panel unless the category
    name used in common/decisions/ is ALSO defined in
    common/decisions/categories/. Without this file the decisions file loads
    but is invisible to the player.
    """
    category = f"{doc.tag.lower()}_decisions"
    lines = [
        f"# Generated by StateForge Event / Decision Chain Editor",
        f"# HOI4 requires this file so the '{category}' tab appears in the decisions panel.",
        f"{category} = {{",
        "\ticon = generic_political_discourse",
        "",
        "\tpriority = {",
        "\t\tbase = 1",
        "\t}",
        "",
        "\tvisible = {",
        f"\t\toriginal_tag = {doc.tag}",
        "\t}",
        "}",
    ]
    return "\n".join(lines) + "\n"


def build_decisions_text(doc: ChainDocument) -> str:
    decision_nodes = [n for n in doc.nodes if n.kind == "decision"]
    if not decision_nodes:
        return ""
    nodes_by_id = {n.uid: n for n in doc.nodes}
    category = f"{doc.tag.lower()}_decisions"
    lines = [
        *_generation_rule_lines(),
        f"{category} = {{",
        "",
    ]
    for node in decision_nodes:
        did = _safe_id(node.data.get("decision_id", node.uid), node.uid)
        cost = str(node.data.get("cost", "")).strip()
        days_remove = str(node.data.get("days_remove", "")).strip()
        fire_once = _yes_no(node.data.get("fire_only_once", "no"), "no")
        ai_factor = str(node.data.get("ai_factor", "0")).strip() or "0"
        lines.extend([
            f"\t{did} = {{",
            "\t\ticon = generic_political_discourse",
            "\t\tallowed = {",
            f"\t\t\toriginal_tag = {doc.tag}",
            "\t\t}",
        ])
        if cost:
            lines.append(f"\t\tcost = {_int_text(cost, '0', 0, 999999)}")
        if days_remove:
            lines.append(f"\t\tdays_remove = {_int_text(days_remove, '1', 1, 36500)}")
        if fire_once == "yes":
            lines.append("\t\tfire_only_once = yes")

        lines.append("\t\tvisible = {")
        visible_triggers = [
            nodes_by_id.get(l.get("target", ""))
            for l in node.links
            if l.get("output") == "visible"
        ]
        visible_triggers = [t for t in visible_triggers if t and t.kind == "trigger"]
        if visible_triggers:
            for trig in visible_triggers:
                lines.extend(_build_trigger_limit(doc, trig, depth=3))
        else:
            lines.append("\t\t\talways = yes")

        lines.extend(["\t\t}", "\t\tavailable = {"])
        available_triggers = [
            nodes_by_id.get(l.get("target", ""))
            for l in node.links
            if l.get("output") == "available"
        ]
        available_triggers = [t for t in available_triggers if t and t.kind == "trigger"]
        if available_triggers:
            for trig in available_triggers:
                lines.extend(_build_trigger_limit(doc, trig, depth=3))
        else:
            lines.append("\t\t\talways = yes")
        lines.extend(["\t\t}", "\t\tcomplete_effect = {"])
        effects = [l.get("target", "") for l in node.links if l.get("output") in {"complete", "next"}]
        if not effects:
            lines.append("\t\t\t# No connected decision effect yet.")
        for target in effects:
            lines.extend(_effects_for_target(
                doc, nodes_by_id, target, depth=3,
                scope_tag=doc.tag,
            ))
        lines.append("\t\t}")
        cancel_effects = [l.get("target", "") for l in node.links if l.get("output") == "cancel"]
        if cancel_effects:
            lines.append("\t\tcancel_effect = {")
            for target in cancel_effects:
                lines.extend(_effects_for_target(
                    doc, nodes_by_id, target, depth=3,
                    scope_tag=doc.tag,
                ))
            lines.append("\t\t}")
        lines.extend([
            "\t\tai_will_do = {",
            f"\t\t\tfactor = {ai_factor}",
            "\t\t}",
            "\t}",
            "",
        ])
    lines.append("}")
    return "\n".join(lines) + "\n"


def write_chain_files(doc: ChainDocument, mod_root: Path) -> list[Path]:
    written: list[Path] = []
    # Plain TAG_events.txt — HOI4 cares about file content, not the tool name.
    event_path = mod_root / EVENTS_REL / f"{doc.tag.lower()}_events.txt"
    loc_path = mod_root / LOCALISATION_REL / f"{doc.tag.lower()}_events_l_english.yml"

    # Migration: remove old stateforge_*-named files that would otherwise be
    # double-loaded by HOI4 alongside the new files (duplicate namespaces crash).
    for old_name, new_path in [
        (f"stateforge_{doc.tag.lower()}_event_chains.txt", event_path),
        (f"stateforge_{doc.tag.lower()}_event_chains_l_english.yml", loc_path),
    ]:
        old_path = new_path.parent / old_name
        if old_path.exists() and old_path.resolve() != new_path.resolve():
            _backup_file(old_path, mod_root)
            old_path.unlink(missing_ok=True)

    events_text = build_events_text(doc)
    # Refuse to write files that contain unfilled placeholder values.
    placeholders = detect_placeholder_values(events_text)
    if placeholders:
        raise ValueError(
            f"Generated event file contains unfilled placeholder(s): "
            f"{', '.join(placeholders)}. Fill in real values before saving."
        )
    event_errors = [i for i in EventValidator(doc.namespace).validate(events_text, str(event_path)) if i.is_error]
    if event_errors:
        raise ValueError(
            "Generated event file failed validation: "
            + "; ".join(str(i) for i in event_errors[:8])
        )

    # Cross-file guard: refuse to write a chain whose event ids already exist in
    # another events file. HOI4 derives one numeric id from namespace+number, so
    # a collision is logged as "Failed to create id ... This might crash the
    # game" and routinely crashes to desktop on load.
    external_ids = _external_event_definition_ids(mod_root, event_path)
    collisions = sorted(eid for eid in _event_definition_ids(events_text) if eid in external_ids)
    if collisions:
        details = "; ".join(f"{eid} (already in {external_ids[eid]})" for eid in collisions[:8])
        raise ValueError(
            "Generated event file would create duplicate event id(s) that can "
            "crash HOI4 on load: " + details + ". Change this chain's namespace, "
            "or remove the duplicate event(s) from the other file first."
        )

    _backup_file(event_path, mod_root)
    _backup_file(loc_path, mod_root)
    written.append(_write_text(event_path, events_text))
    written.append(_write_text(loc_path, build_localisation_text(doc), bom=True))
    decision_text = build_decisions_text(doc)
    if decision_text.strip():
        dec_placeholders = detect_placeholder_values(decision_text)
        if dec_placeholders:
            raise ValueError(
                f"Generated decision file contains unfilled placeholder(s): "
                f"{', '.join(dec_placeholders)}. Fill in real values before saving."
            )
        dec_errors = [i for i in DecisionValidator().validate(decision_text, f"{doc.tag.lower()}_decisions.txt") if i.is_error]
        if dec_errors:
            raise ValueError(
                "Generated decision file failed validation: "
                + "; ".join(str(i) for i in dec_errors[:8])
            )
        dec_path = mod_root / DECISIONS_REL / f"{doc.tag.lower()}_decisions.txt"

        # Migration: clean up old stateforge_ named files to avoid double-loading.
        old_dec_path = mod_root / DECISIONS_REL / f"stateforge_{doc.tag.lower()}_decisions.txt"
        if old_dec_path.exists() and old_dec_path.resolve() != dec_path.resolve():
            _backup_file(old_dec_path, mod_root)
            old_dec_path.unlink(missing_ok=True)

        _backup_file(dec_path, mod_root)
        written.append(_write_text(dec_path, decision_text))

        # HOI4 requires a category definition in common/decisions/categories/ for
        # the decision category tab to appear in-game. Without this file the
        # decisions load without errors but are invisible in the decisions panel.
        cat_path = mod_root / DECISION_CATEGORIES_REL / f"{doc.tag.lower()}_decisions.txt"

        old_cat_path = mod_root / DECISION_CATEGORIES_REL / f"stateforge_{doc.tag.lower()}_decisions.txt"
        if old_cat_path.exists() and old_cat_path.resolve() != cat_path.resolve():
            _backup_file(old_cat_path, mod_root)
            old_cat_path.unlink(missing_ok=True)

        _backup_file(cat_path, mod_root)
        written.append(_write_text(cat_path, build_decision_category_text(doc)))
    return written


# ---------------------------------------------------------------------------
# focus hook patching
# ---------------------------------------------------------------------------


def _find_focus_file_for_id(game_root: Path, mod_root: Path, focus_id: str) -> tuple[Path | None, str]:
    for root, label in ((mod_root, "mod"), (game_root, "game")):
        folder = root / NATIONAL_FOCUS_REL
        if not folder.exists():
            continue
        try:
            files = sorted(p for p in folder.glob("*.txt") if not is_backup_file(p))
        except OSError:
            files = []
        pat = re.compile(rf"\bid\s*=\s*{re.escape(focus_id)}\b")
        for path in files:
            text = _read_text(path)
            if pat.search(text):
                return path, label
    return None, ""


def _insert_focus_event_call(text: str, focus_id: str, event_id: str) -> tuple[str, bool]:
    """Patch a specific `focus = { id = focus_id ... }` block so completing
    it also fires `event_id`, by adding/extending its completion_reward.

    Uses brace-aware block location (see clausewitz_text.py) instead of
    plain string concatenation, so the inserted line always gets its own
    properly indented line and never collapses onto the same line as a
    block's closing brace (which previously produced output like
    `...days = 1 }}` -- syntactically tolerated by the parser, but fragile
    against any further edits and exactly the kind of malformed-looking
    output that erodes trust in the generated files).
    """
    focus_pattern = re.compile(r"\bfocus\s*=\s*\{")
    pos = 0
    while True:
        m = focus_pattern.search(text, pos)
        if not m:
            break
        brace = text.find("{", m.start())
        end = matching_brace_end(text, brace)
        if end == -1:
            break
        block = text[brace + 1:end]
        if re.search(rf"\bid\s*=\s*{re.escape(focus_id)}\b", block):
            if event_id in block:
                return text, False

            reward_span = find_block(block, "completion_reward")
            new_line = f"country_event = {{ id = {event_id} days = 1 }}"

            if reward_span is not None:
                # Re-anchor the block-relative span onto the full-text
                # coordinate space (offset by where this focus block's
                # contents begin), then insert inside it at the correct
                # depth (one tab deeper than the focus block's own fields).
                absolute_inner_start = (brace + 1) + reward_span.inner_start
                absolute_inner_end = (brace + 1) + reward_span.inner_end
                from clausewitz_text import BlockSpan
                absolute_span = BlockSpan(
                    key="completion_reward", outer_start=0,
                    inner_start=absolute_inner_start, inner_end=absolute_inner_end,
                    outer_end=0,
                )
                new_text = insert_into_block(text, absolute_span, new_line, indent="\t\t\t")
            else:
                # No completion_reward yet on this focus -- add one, placed
                # just before the focus block's own closing brace.
                from clausewitz_text import BlockSpan
                focus_span = BlockSpan(
                    key="focus", outer_start=m.start(),
                    inner_start=brace + 1, inner_end=end, outer_end=end + 1,
                )
                addition = f"completion_reward = {{\n\t\t\t{new_line}\n\t\t}}"
                new_text = insert_into_block(text, focus_span, addition, indent="\t\t")

            if not ensure_balanced(new_text):
                # Don't risk writing a corrupted focus file -- leave the
                # original text untouched and report no change was made.
                return text, False
            return new_text, True
        pos = max(end + 1, m.end())
    return text, False


def apply_focus_hooks(doc: ChainDocument, game_root: Path, mod_root: Path) -> list[Path]:
    written: list[Path] = []
    first_event = next((n for n in doc.nodes if n.kind == "event"), None)
    for node in doc.nodes:
        if node.kind != "focus_hook":
            continue
        if not node.data.get("fire_on_complete", True):
            continue
        focus_id = node.data.get("focus_id", "").strip()
        if not focus_id:
            continue
        target_event_node = None
        linked_targets = [l.get("target", "") for l in node.links]
        for target in linked_targets:
            maybe = next((n for n in doc.nodes if n.uid == target and n.kind == "event"), None)
            if maybe:
                target_event_node = maybe
                break
        target_event_node = target_event_node or first_event
        if not target_event_node:
            continue
        event_id = _event_id(doc, target_event_node)
        src_path, source = _find_focus_file_for_id(game_root, mod_root, focus_id)
        if not src_path:
            continue
        if source == "game":
            rel = src_path.relative_to(game_root)
            mod_path = mod_root / rel
            guard_path(mod_path)  # hard-lock: copy the vanilla focus file INTO the mod
            mod_path.parent.mkdir(parents=True, exist_ok=True)
            if not mod_path.exists():
                shutil.copy2(src_path, mod_path)
            src_path = mod_path
        _backup_file(src_path, mod_root)
        text = _read_text(src_path)
        new_text, changed = _insert_focus_event_call(text, focus_id, event_id)
        if changed:
            _write_text(src_path, new_text)
            written.append(src_path)
    return written


def write_disable_overrides(game_root: Path, mod_root: Path, tag: str, include_events: bool = False) -> list[Path]:
    """Create empty mod override files for likely vanilla/DLC decision/event files.

    This is intentionally cautious. It only stubs files whose filename or text
    strongly mentions the selected tag. The game directory is never changed.
    """
    written: list[Path] = []
    tag = tag.upper()
    candidates: list[Path] = []
    for rel in [DECISIONS_REL] + ([EVENTS_REL] if include_events else []):
        folder = game_root / rel
        if not folder.exists():
            continue
        try:
            files = sorted(folder.glob("*.txt"))
        except OSError:
            files = []
        for path in files:
            text = _read_text(path)
            name_l = path.name.lower()
            if tag.lower() in name_l or re.search(rf"\b{re.escape(tag)}\b", text):
                candidates.append(path)
    for src in candidates:
        rel = src.relative_to(game_root)
        dst = mod_root / rel
        _backup_file(dst, mod_root)
        header = (
            f"# Disabled by StateForge for {tag}.\n"
            "# This empty override prevents the original game/DLC file from loading in this mod.\n"
            "# Delete this override to restore vanilla content.\n"
        )
        written.append(_write_text(dst, header))
    return written


# ---------------------------------------------------------------------------
# UI
# ---------------------------------------------------------------------------


class EventDecisionLauncher(tk.Toplevel):
    def __init__(self, parent, game_folder: str, mod_folder: str, summaries: list[StateSummary], preselect_tag: str | None = None):
        super().__init__(parent)
        self.parent = parent
        self.game_root = Path(game_folder)
        self.mod_root = Path(mod_folder)
        self.summaries = summaries
        self.preselect_tag = (preselect_tag or "").upper()
        self.choices: list[CountryChoice] = []
        apply_window_chrome(self, "STATEFORGE // EVENT & DECISION EDITOR")
        style_stateforge_ttk(self)
        self.geometry("880x660")
        self.minsize(760, 560)
        self._build_shell()
        bring_to_front(self)
        self.after(80, self._load_choices)

    def _build_shell(self):
        tk.Frame(self, bg=PALETTE.accent, height=3).pack(fill="x")
        top = tk.Frame(self, bg=PALETTE.bg_void, padx=24, pady=18)
        top.pack(fill="x")
        tk.Label(top, text="EVENT / DECISION CHAIN EDITOR", bg=PALETTE.bg_void, fg=PALETTE.text_primary,
                 font=font(20, "bold")).pack(anchor="w")
        tk.Label(top, text="Build focus → event → option → trigger/action chains without writing raw HOI4 code.",
                 bg=PALETTE.bg_void, fg=PALETTE.text_secondary, font=font(10)).pack(anchor="w", pady=(4, 0))
        HelpBox(
            top,
            "Chain workflow",
            "Pick a country, then build nodes left-to-right: focus hooks or decisions start the chain, events present options, triggers gate conditions, and actions write effects.",
            bg=PALETTE.bg_void,
            wraplength=760,
            compact=True,
        ).pack(fill="x", pady=(10, 0))

        body = tk.Frame(self, bg=PALETTE.bg_void, padx=24)
        body.pack(fill="both", expand=True)
        row = tk.Frame(body, bg=PALETTE.bg_void)
        row.pack(fill="x", pady=(0, 10))
        tk.Label(row, text="Search", bg=PALETTE.bg_void, fg=PALETTE.text_secondary, font=font(9, "bold")).pack(side="left")
        self.search_var = tk.StringVar()
        ent = dark_entry(row, textvariable=self.search_var)
        ent.pack(side="left", fill="x", expand=True, padx=(10, 0), ipady=3)
        add_tooltip(ent, "Filter the country list by tag or display name.")
        self.search_var.trace_add("write", lambda *_: self._populate())

        wrap = tk.Frame(body, bg=PALETTE.border)
        wrap.pack(fill="both", expand=True, pady=(0, 14))
        wrap.grid_rowconfigure(0, weight=1)
        wrap.grid_columnconfigure(0, weight=1)
        self.canvas = tk.Canvas(wrap, bg=PALETTE.bg_panel, highlightthickness=0)
        scroll = ttk.Scrollbar(wrap, orient="vertical", command=self.canvas.yview, style="StateForge.Vertical.TScrollbar")
        self.canvas.configure(yscrollcommand=scroll.set)
        self.canvas.grid(row=0, column=0, sticky="nsew", padx=(1, 0), pady=1)
        scroll.grid(row=0, column=1, sticky="ns", padx=(0, 1), pady=1)
        self.inner = tk.Frame(self.canvas, bg=PALETTE.bg_panel)
        self.inner_id = self.canvas.create_window((0, 0), window=self.inner, anchor="nw")
        self.inner.bind("<Configure>", lambda _e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>", lambda e: self.canvas.itemconfigure(self.inner_id, width=e.width))

    def _load_choices(self):
        holder = LoadingScreen.run_blocking(
            self,
            "Loading event editor",
            lambda progress: _build_country_choices(self.game_root, self.mod_root, self.summaries, progress),
            hint="Scanning loaded states and country history. Press Cancel to return to the editor.",
        )
        if holder.cancelled:
            self.destroy()
            return
        if holder.error:
            log_exception("Loading EventDecisionLauncher choices", holder.error, holder.traceback_text)
            messagebox.showerror("Load Failed", f"{type(holder.error).__name__}: {holder.error}")
            return
        self.choices = holder.result or []
        self._populate()
        if self.preselect_tag:
            match = next((c for c in self.choices if c.tag.upper() == self.preselect_tag), None)
            if match:
                self.after(120, lambda c=match: self._open_country(c))

    def _populate(self):
        for child in self.inner.winfo_children():
            child.destroy()
        q = self.search_var.get().strip().lower()
        shown = 0
        for choice in self.choices:
            hay = f"{choice.tag} {choice.display_name}".lower()
            if q and q not in hay:
                continue
            shown += 1
            row = tk.Frame(self.inner, bg=PALETTE.bg_panel_alt, padx=10, pady=9)
            row.pack(fill="x", padx=8, pady=5)
            left = tk.Frame(row, bg=PALETTE.bg_panel_alt)
            left.pack(side="left", fill="x", expand=True)
            tk.Label(left, text=f"{choice.tag} — {choice.display_name}", bg=PALETTE.bg_panel_alt,
                     fg=PALETTE.text_primary, font=font(11, "bold"), anchor="w").pack(fill="x")
            tk.Label(left, text=f"{choice.state_count} owned loaded states · Event/decision chains write to mod only",
                     bg=PALETTE.bg_panel_alt, fg=PALETTE.text_secondary, font=font(9), anchor="w").pack(fill="x")
            FancyButton(row, text="OPEN CHAIN EDITOR", command=lambda c=choice: self._open_country(c),
                        bg=PALETTE.bg_panel_alt, fg=PALETTE.text_primary, hover_bg=PALETTE.border_bright,
                        border_color=PALETTE.border_bright, height_px=34, min_width_px=170, font_size=9).pack(side="right", padx=(12, 0))
        if shown == 0:
            tk.Label(self.inner, text="No matching countries. Make sure states have valid owners first.",
                     bg=PALETTE.bg_panel, fg=PALETTE.text_dim, font=font(10)).pack(anchor="w", padx=12, pady=18)

    def _open_country(self, choice: CountryChoice):
        def work(progress):
            progress(f"Scanning existing events/decisions for {choice.tag}...", 0.1)
            scan = scan_existing_content(self.game_root, self.mod_root, choice.tag, progress)
            progress("Preparing chain canvas...", 0.9)
            return scan
        holder = LoadingScreen.run_blocking(self, f"Loading {choice.tag} chain tools", work,
                                            hint="StateForge is indexing existing events, decisions, and focus IDs.")
        if holder.cancelled:
            return
        if holder.error:
            log_exception("Loading country event/decision scan", holder.error, holder.traceback_text)
            messagebox.showerror("Scan Failed", f"{type(holder.error).__name__}: {holder.error}")
            return
        EventDecisionEditor(self, self.game_root, self.mod_root, self.summaries, choice, holder.result or ExistingScan())


class EventPicturePicker(tk.Toplevel):
    def __init__(
        self,
        parent,
        pictures: list[str],
        current: str,
        on_pick: Callable[[str], None],
        picture_paths: dict[str, Path] | None = None,
    ):
        super().__init__(parent)
        self.pictures = sorted({normalise_gfx_name(p, SAFE_EVENT_PICTURE) for p in pictures})
        self.current = normalise_gfx_name(current, SAFE_EVENT_PICTURE)
        self.on_pick = on_pick
        self.picture_paths = picture_paths or {}
        self.preview_photo = None
        apply_window_chrome(self, "Choose Event Picture GFX")
        style_stateforge_ttk(self)
        self.geometry("760x660")
        self.minsize(560, 500)
        self._build_ui()
        bring_to_front(self)

    def _build_ui(self):
        tk.Frame(self, bg=PALETTE.accent, height=3).pack(fill="x")
        body = tk.Frame(self, bg=PALETTE.bg_void, padx=18, pady=16)
        body.pack(fill="both", expand=True)
        SectionHeader(body, "In-game event picture references", bg=PALETTE.bg_void).pack(fill="x", pady=(0, 10))
        tk.Label(
            body,
            text="Only event-picture sprites are listed here. These save as picture = GFX_report_event... in generated country_event blocks.",
            bg=PALETTE.bg_void, fg=PALETTE.text_dim, font=font(8), wraplength=700, justify="left",
        ).pack(fill="x", pady=(0, 10))
        self.search_var = tk.StringVar()
        ent = dark_entry(body, textvariable=self.search_var)
        ent.pack(fill="x", ipady=3, pady=(0, 10))

        split = tk.PanedWindow(body, orient="horizontal", sashwidth=4, bg=PALETTE.border, bd=0)
        split.pack(fill="both", expand=True)

        list_wrap = tk.Frame(split, bg=PALETTE.border)
        list_wrap.grid_rowconfigure(0, weight=1)
        list_wrap.grid_columnconfigure(0, weight=1)
        self.listbox = dark_listbox(list_wrap)
        scroll = ttk.Scrollbar(list_wrap, orient="vertical", command=self.listbox.yview, style="StateForge.Vertical.TScrollbar")
        self.listbox.configure(yscrollcommand=scroll.set)
        self.listbox.grid(row=0, column=0, sticky="nsew", padx=(1, 0), pady=1)
        scroll.grid(row=0, column=1, sticky="ns", padx=(0, 1), pady=1)
        split.add(list_wrap, minsize=300, width=420)

        preview_panel = tk.Frame(split, bg=PALETTE.bg_panel, padx=14, pady=14)
        split.add(preview_panel, minsize=250, width=290)
        tk.Label(preview_panel, text="EVENT PHOTO PREVIEW", bg=PALETTE.bg_panel,
                 fg=PALETTE.text_secondary, font=font(8, "bold")).pack(anchor="w")
        self.preview_canvas = tk.Canvas(preview_panel, width=230, height=190, bg="#211d14",
                                        highlightthickness=1, highlightbackground=PALETTE.border)
        self.preview_canvas.pack(fill="x", pady=(8, 10))
        self.preview_name = tk.Label(preview_panel, text="", bg=PALETTE.bg_panel, fg=PALETTE.text_primary,
                                     font=font(9, "bold"), wraplength=240, justify="left")
        self.preview_name.pack(fill="x")
        self.preview_path = tk.Label(preview_panel, text="", bg=PALETTE.bg_panel, fg=PALETTE.text_dim,
                                     font=font(8), wraplength=240, justify="left")
        self.preview_path.pack(fill="x", pady=(6, 12))
        FancyButton(preview_panel, text="USE SELECTED EVENT GFX", command=self._choose,
                    bg=PALETTE.bg_field, fg=PALETTE.text_primary, hover_bg=PALETTE.border_bright,
                    border_color=PALETTE.border_bright, height_px=36, font_size=9,
                    min_width_px=210).pack(fill="x", pady=(10, 0))

        self.search_var.trace_add("write", lambda *_: self._populate())
        self.listbox.bind("<<ListboxSelect>>", lambda _e: self._render_preview())
        self.listbox.bind("<Double-Button-1>", lambda _e: self._choose())
        self._populate()
        self._select_current()

    def _populate(self):
        q = self.search_var.get().strip().lower()
        self.listbox.delete(0, "end")
        shown = 0
        for name in self.pictures:
            if not q or q in name.lower():
                self.listbox.insert("end", name)
                shown += 1
                if shown >= 700:
                    self.listbox.insert("end", "... refine search to show more event pictures ...")
                    break
        if shown == 0:
            self._render_preview()

    def _select_current(self):
        items = self.listbox.get(0, "end")
        try:
            idx = list(items).index(self.current)
        except ValueError:
            idx = 0 if items else None
        if idx is not None:
            self.listbox.selection_set(idx)
            self.listbox.see(idx)
        self._render_preview()

    def _selected_picture(self) -> str | None:
        sel = self.listbox.curselection()
        if not sel:
            return None
        value = self.listbox.get(sel[0])
        if value.startswith("..."):
            return None
        return normalise_gfx_name(value, SAFE_EVENT_PICTURE)

    def _render_preview(self):
        self.preview_canvas.delete("all")
        name = self._selected_picture()
        if not name:
            self.preview_name.config(text="No event picture selected")
            self.preview_path.config(text="")
            self.preview_canvas.create_text(115, 95, text="select an event GFX", fill=PALETTE.text_dim, font=font(9))
            return
        self.preview_name.config(text=name)
        path = self.picture_paths.get(name)
        self.preview_path.config(text=str(path) if path else "No texture path found in .gfx.")
        self.preview_photo = load_gfx_photo(name, self.picture_paths, (210, 176))
        if self.preview_photo is not None:
            self.preview_canvas.create_image(115, 95, image=self.preview_photo)
        else:
            short = name.replace("GFX_report_event_", "").replace("GFX_news_event_", "").replace("GFX_event_", "")
            self.preview_canvas.create_rectangle(10, 8, 220, 184, fill="#16150d", outline="#8e794c")
            self.preview_canvas.create_text(115, 95, text=short, fill=PALETTE.text_secondary,
                                            font=font(9, "bold"), width=190)

    def _choose(self):
        name = self._selected_picture()
        if not name:
            return
        self.on_pick(name)
        self.destroy()


class EventDecisionEditor(tk.Toplevel):
    def __init__(self, parent, game_root: Path, mod_root: Path, summaries: list[StateSummary], choice: CountryChoice, scan: ExistingScan):
        super().__init__(parent)
        self.game_root = game_root
        self.mod_root = mod_root
        self.summaries = summaries
        self.choice = choice
        self.scan = scan
        self.doc = (
            load_saved_chain_document(game_root, mod_root, choice.tag, choice.display_name)
            or load_existing_country_event_document(game_root, mod_root, choice.tag, choice.display_name, scan)
            or ChainDocument(
                choice.tag,
                f"{choice.tag.lower()}_chain",
                f"{choice.display_name} Event Chain",
            )
        )
        self.selected: ChainNode | None = None
        self.node_items: dict[int, str] = {}
        self.pending_connect: ChainNode | None = None
        self.drag_node: ChainNode | None = None
        self.start_date_values = [choice.history_date for choice in load_start_date_choices(game_root, mod_root)]
        self.dirty = False
        apply_window_chrome(self, f"STATEFORGE EVENT CHAIN // {choice.tag}")
        style_stateforge_ttk(self)
        self.geometry("1500x900")
        self.minsize(1180, 720)
        self._build_ui()
        self._draw()
        bring_to_front(self)

    def _build_ui(self):
        tk.Frame(self, bg=PALETTE.accent, height=3).pack(fill="x")
        toolbar = tk.Frame(self, bg=PALETTE.bg_panel, height=60)
        toolbar.pack(fill="x")
        toolbar.pack_propagate(False)
        left = tk.Frame(toolbar, bg=PALETTE.bg_panel)
        left.pack(side="left", padx=10, pady=10)
        FancyButton(left, text="＋ EVENT", command=self._add_event, bg="#26391f", fg=PALETTE.accent_good_bright,
                    hover_bg="#314b29", border_color=PALETTE.accent_good, height_px=36, font_size=9, min_width_px=105,
                    tooltip="Add a country or news event node with options and picture settings.").pack(side="left", padx=(0, 7))
        FancyButton(left, text="＋ ACTION", command=self._add_action, bg=PALETTE.bg_panel_alt, fg=PALETTE.text_primary,
                    hover_bg=PALETTE.border_bright, border_color=PALETTE.border_bright, height_px=36, font_size=9, min_width_px=105,
                    tooltip="Add an effect node such as war, peace, land transfer, flags, manpower, or custom script.").pack(side="left", padx=(0, 7))
        FancyButton(left, text="＋ TRIGGER", command=self._add_trigger, bg=PALETTE.bg_panel_alt, fg=PALETTE.text_primary,
                    hover_bg=PALETTE.border_bright, border_color=PALETTE.border_bright, height_px=36, font_size=9, min_width_px=115,
                    tooltip="Add a condition node. Linked actions fire only when the trigger passes.").pack(side="left", padx=(0, 7))
        FancyButton(left, text="＋ DECISION", command=self._add_decision, bg=PALETTE.bg_panel_alt, fg=PALETTE.text_primary,
                    hover_bg=PALETTE.border_bright, border_color=PALETTE.border_bright, height_px=36, font_size=9, min_width_px=120,
                    tooltip="Add a decision with visible, available, complete, and cancel outputs.").pack(side="left", padx=(0, 7))
        FancyButton(left, text="＋ FOCUS HOOK", command=self._add_focus_hook, bg=PALETTE.bg_panel_alt, fg=PALETTE.text_primary,
                    hover_bg=PALETTE.border_bright, border_color=PALETTE.border_bright, height_px=36, font_size=9, min_width_px=145,
                    tooltip="Patch a focus completion reward so it fires this chain.").pack(side="left", padx=(0, 7))
        FancyButton(left, text="CONNECT", command=self._begin_connect, bg="#2f2618", fg=PALETTE.accent_warn,
                    hover_bg="#4a3d24", border_color=PALETTE.accent_warn, height_px=36, font_size=9, min_width_px=105,
                    tooltip="Click a source node, choose an output, then click the target node.").pack(side="left", padx=(0, 7))
        FancyButton(left, text="WRITE / SAVE", command=self._save, bg=PALETTE.bg_panel_alt, fg=PALETTE.text_primary,
                    hover_bg=PALETTE.border_bright, border_color=PALETTE.border_bright, height_px=36, font_size=9, min_width_px=132).pack(side="left", padx=(0, 7))
        FancyButton(left, text="</> VIEW CODE", command=self._open_live_code, bg="#2f3022", fg=PALETTE.accent,
                    hover_bg="#2f3022", border_color=PALETTE.accent_dim, height_px=36, font_size=9, min_width_px=130).pack(side="left", padx=(0, 7))

        right = tk.Frame(toolbar, bg=PALETTE.bg_panel)
        right.pack(side="right", padx=12)
        FancyButton(right, text="DISABLE VANILLA/DLC CONTENT", command=self._disable_vanilla_dialog,
                    bg="#4a2119", fg=PALETTE.accent_danger_bright, hover_bg="#5d2a1f",
                    border_color=PALETTE.accent_danger, height_px=36, font_size=8, min_width_px=230).pack(side="right")
        tk.Label(right, text=f"{self.choice.tag} — {self.choice.display_name}", bg=PALETTE.bg_panel,
                 fg=PALETTE.text_secondary, font=font(10, "bold")).pack(side="right", padx=(0, 12))

        body = tk.PanedWindow(self, orient="horizontal", sashwidth=4, bg=PALETTE.border, bd=0)
        body.pack(fill="both", expand=True)
        canvas_panel = tk.Frame(body, bg=PALETTE.bg_void)
        inspector = tk.Frame(body, bg=PALETTE.bg_panel)
        body.add(canvas_panel, minsize=700, width=990)
        body.add(inspector, minsize=360, width=470)

        header = tk.Frame(canvas_panel, bg=PALETTE.bg_void)
        header.pack(fill="x", padx=10, pady=(10, 5))
        SectionHeader(header, "Scenario chain canvas", bg=PALETTE.bg_void).pack(side="left")
        tk.Label(header, text="drag nodes · connect outputs · write mod files", bg=PALETTE.bg_void,
                 fg=PALETTE.text_dim, font=font(8)).pack(side="left", padx=10)
        HelpBox(
            canvas_panel,
            "Node canvas",
            "Drag nodes to organize the chain. Event option wires use option_1, option_2, or option_3. Decision wires use visible, available, complete, or cancel. Action wires can chain with next.",
            bg=PALETTE.bg_void,
            wraplength=760,
            compact=True,
        ).pack(fill="x", padx=10, pady=(0, 8))

        wrap = tk.Frame(canvas_panel, bg=PALETTE.border)
        wrap.pack(fill="both", expand=True, padx=10, pady=(0, 8))
        wrap.grid_rowconfigure(0, weight=1)
        wrap.grid_columnconfigure(0, weight=1)
        self.canvas = tk.Canvas(wrap, bg="#2f3022", highlightthickness=0, cursor="fleur")
        v = ttk.Scrollbar(wrap, orient="vertical", command=self.canvas.yview, style="StateForge.Vertical.TScrollbar")
        h = ttk.Scrollbar(wrap, orient="horizontal", command=self.canvas.xview, style="StateForge.Horizontal.TScrollbar")
        self.canvas.configure(yscrollcommand=v.set, xscrollcommand=h.set, scrollregion=(-600, -500, CANVAS_W, CANVAS_H))
        self.canvas.grid(row=0, column=0, sticky="nsew", padx=(1, 0), pady=(1, 0))
        v.grid(row=0, column=1, sticky="ns", padx=(0, 1), pady=(1, 0))
        h.grid(row=1, column=0, sticky="ew", padx=(1, 0), pady=(0, 1))
        self.canvas.bind("<ButtonPress-1>", self._on_press)
        self.canvas.bind("<B1-Motion>", self._on_drag)
        self.canvas.bind("<ButtonRelease-1>", lambda _e: setattr(self, "drag_node", None))
        self.canvas.bind("<Button-3>", self._on_right_click)
        add_tooltip(self.canvas, "Click a node to edit it. Drag nodes to move them. Use CONNECT to wire outputs into target nodes.")

        console_wrap = tk.Frame(canvas_panel, bg=PALETTE.border, height=70)
        console_wrap.pack(fill="x", padx=10, pady=(0, 10))
        console_wrap.pack_propagate(False)
        self.status_box = tk.Text(console_wrap, height=4, bg="#19180f", fg=PALETTE.text_secondary,
                                  insertbackground=PALETTE.accent, relief="flat", borderwidth=0,
                                  highlightthickness=0, font=font(9), wrap="word")
        self.status_box.pack(fill="both", expand=True, padx=1, pady=1)
        self.status_box.configure(state="disabled")

        SectionHeader(inspector, "Node settings", bg=PALETTE.bg_panel).pack(fill="x", padx=10, pady=(10, 8))
        HelpBox(
            inspector,
            "Node settings",
            "Select a node to edit its fields. The links panel at the bottom shows every outgoing wire and lets you clear bad connections.",
            bg=PALETTE.bg_panel,
            wraplength=350,
            compact=True,
        ).pack(fill="x", padx=10, pady=(0, 8))
        iw = tk.Frame(inspector, bg=PALETTE.border)
        iw.pack(fill="both", expand=True, padx=10, pady=(0, 10))
        iw.grid_rowconfigure(0, weight=1)
        iw.grid_columnconfigure(0, weight=1)
        self.inspect_canvas = tk.Canvas(iw, bg=PALETTE.bg_panel, highlightthickness=0)
        scroll = ttk.Scrollbar(iw, orient="vertical", command=self.inspect_canvas.yview, style="StateForge.Vertical.TScrollbar")
        self.inspect_canvas.configure(yscrollcommand=scroll.set)
        self.inspect_canvas.grid(row=0, column=0, sticky="nsew", padx=(1, 0), pady=1)
        scroll.grid(row=0, column=1, sticky="ns", padx=(0, 1), pady=1)
        self.inspect_body = tk.Frame(self.inspect_canvas, bg=PALETTE.bg_panel)
        self.inspect_id = self.inspect_canvas.create_window((0, 0), window=self.inspect_body, anchor="nw")
        self.inspect_body.bind("<Configure>", lambda _e: self.inspect_canvas.configure(scrollregion=self.inspect_canvas.bbox("all")))
        self.inspect_canvas.bind("<Configure>", lambda e: self.inspect_canvas.itemconfigure(self.inspect_id, width=e.width))
        self._status(self._initial_status())
        self._show_empty_inspector()

    def _initial_status(self):
        if self.doc.nodes:
            event_count = sum(1 for n in self.doc.nodes if n.kind == "event")
            action_count = sum(1 for n in self.doc.nodes if n.kind == "action")
            hook_count = sum(1 for n in self.doc.nodes if n.kind == "focus_hook")
            msg = f"Loaded saved chain: {event_count} event(s), {action_count} action node(s), {hook_count} focus hook(s)."
        else:
            msg = "Ready. Add an event, focus hook, action, trigger, or decision."
        if self.scan.warnings:
            msg += "\nWarnings: " + "; ".join(self.scan.warnings[:4])
        return msg

    def _status(self, text: str, error: bool = False):
        self.status_box.configure(state="normal")
        self.status_box.delete("1.0", "end")
        self.status_box.insert("end", ("ERROR: " if error else "") + text)
        self.status_box.configure(fg=PALETTE.accent_danger_bright if error else PALETTE.text_secondary)
        self.status_box.configure(state="disabled")

    def _node_at(self, event) -> ChainNode | None:
        x = self.canvas.canvasx(event.x)
        y = self.canvas.canvasy(event.y)
        for item in reversed(self.canvas.find_overlapping(x, y, x, y)):
            uid = self.node_items.get(item)
            if uid:
                return next((n for n in self.doc.nodes if n.uid == uid), None)
        return None

    def _on_press(self, event):
        node = self._node_at(event)
        if node:
            if self.pending_connect and self.pending_connect is not node:
                self._finish_connect(node)
                return
            self.drag_node = node
            self._select(node)
        else:
            self.canvas.scan_mark(event.x, event.y)
            self.drag_node = None

    def _on_right_click(self, event):
        node = self._node_at(event)
        if not node:
            return
        self._select(node)
        menu = tk.Menu(self, tearoff=0, bg=PALETTE.bg_panel, fg=PALETTE.text_primary,
                       activebackground=PALETTE.accent_dim, activeforeground=PALETTE.text_primary)
        if node.kind == "event":
            menu.add_command(label="Render this node in window", command=lambda n=node: self._render_event_popup(n))
            menu.add_command(label="Import event photo...", command=lambda n=node: self._import_event_photo(n))
        else:
            menu.add_command(label="Select node", command=lambda n=node: self._select(n))
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

    def _render_event_popup(self, node: ChainNode):
        if node.kind != "event":
            return
        win = tk.Toplevel(self)
        apply_window_chrome(win, f"EVENT PREVIEW // {_event_id(self.doc, node)}")
        win.configure(bg="#19180f")
        win.geometry(f"{EVENT_WINDOW_SIZE[0]}x{EVENT_WINDOW_SIZE[1]}")
        win.resizable(False, False)
        preview = _compose_event_window_preview(self.game_root, self.mod_root, node)
        if preview is None or ImageTk is None:
            win.geometry("620x520")
            tk.Label(
                win,
                text="HOI4 event window art could not be loaded. Check the game folder path.",
                bg="#19180f", fg="#efe6c9", font=font(10), wraplength=540,
            ).pack(fill="both", expand=True, padx=20, pady=20)
            bring_to_front(win)
            return
        photo = ImageTk.PhotoImage(preview)
        win._event_preview_photo = photo
        canvas = tk.Canvas(win, width=EVENT_WINDOW_SIZE[0], height=EVENT_WINDOW_SIZE[1],
                           bg="#19180f", highlightthickness=0, bd=0)
        canvas.pack(fill="both", expand=True)
        canvas.create_image(0, 0, image=photo, anchor="nw")

        title = node.data.get("event_title", node.title)
        desc = node.data.get("event_desc", "Event description.")
        canvas.create_text(14 + 551 // 2, 70, text=title, fill="#241d12",
                           font=font(14, "bold"), width=551, justify="center", anchor="n")
        canvas.create_text(31, 121, text=desc, fill="#2f2618",
                           font=font(10), width=512, justify="left", anchor="nw")
        timeout = str(node.data.get("event_timeout_days", "")).strip()
        if timeout:
            canvas.create_text(31, 204, text=f"Auto-resolves after {timeout} days",
                               fill="#806334", font=font(8, "bold"), anchor="w")
        opts = [o.strip() for o in node.data.get("options", ["Option A"]) if str(o).strip()][:3] or ["Option A"]
        for idx, opt in enumerate(opts):
            canvas.create_text(215 + 150, EVENT_WINDOW_BOTTOM_Y - 1 + idx * 47 + 23,
                               text=opt, fill="#241d12", font=font(10, "bold"),
                               width=292, justify="center", anchor="center")
        bring_to_front(win)

    def _import_event_photo(self, node: ChainNode):
        if node.kind != "event":
            return
        if Image is None:
            messagebox.showerror("Pillow Missing", "Pillow is required for event photo import. Run INSTALL_REQUIREMENTS.bat first.")
            return
        path = filedialog.askopenfilename(
            title=f"Choose event photo for {node.title}",
            filetypes=[("Image files", "*.png *.jpg *.jpeg *.tga *.bmp"), ("PNG files", "*.png"), ("JPEG files", "*.jpg *.jpeg"), ("All files", "*.*")],
        )
        if not path:
            return
        def work(progress):
            progress("Cropping and converting event photo...", 0.4)
            result = _import_event_picture(self.mod_root, self.doc, node, Path(path))
            progress("Writing interface sprite...", 0.85)
            return result
        holder = LoadingScreen.run_blocking(
            self,
            f"Importing Event Photo",
            work,
            hint=f"StateForge writes a {EVENT_PICTURE_SIZE[0]}x{EVENT_PICTURE_SIZE[1]} TGA event picture and an interface sprite into the mod folder.",
        )
        if holder.cancelled:
            return
        if holder.error:
            log_exception("Importing event photo", holder.error, holder.traceback_text)
            messagebox.showerror("Event Photo Import Failed", f"{type(holder.error).__name__}: {holder.error}\n\nSee stateforge_error.log for details.")
            return
        sprite, image_path, gfx_path = holder.result
        node.data["event_picture"] = sprite
        node.data["event_picture_path"] = str(image_path)
        self.dirty = True
        self._render_inspector()
        self._draw()
        messagebox.showinfo("Event Photo Imported", f"Wrote:\n{image_path}\n{gfx_path}")

    def _set_event_picture(self, node: ChainNode, sprite_name: str, picture_paths: dict[str, Path] | None = None):
        sprite = normalise_gfx_name(sprite_name, SAFE_EVENT_PICTURE)
        node.data["event_picture"] = sprite
        path = (picture_paths or {}).get(sprite) or _resolve_sprite_texture(self.game_root, self.mod_root, sprite)
        if path:
            node.data["event_picture_path"] = str(path)
        else:
            node.data.pop("event_picture_path", None)
        self.dirty = True
        self._render_inspector()
        self._draw()
        self._status(f"Event picture set to {sprite}.")

    def _choose_existing_event_picture(self, node: ChainNode):
        if node.kind != "event":
            return

        def work(progress):
            progress("Scanning installed event picture GFX...", 0.1)
            return scan_event_picture_assets(self.game_root, self.mod_root, progress=progress)

        holder = LoadingScreen.run_blocking(
            self,
            "Loading Event Picture GFX",
            work,
            hint="StateForge scans interface/*.gfx and only lists sprites that are safe for event picture = references.",
        )
        if holder.cancelled:
            return
        if holder.error:
            log_exception("Scanning event picture GFX", holder.error, holder.traceback_text)
            messagebox.showerror("GFX Scan Failed", f"{type(holder.error).__name__}: {holder.error}\n\nSee stateforge_error.log for details.")
            return
        pictures, picture_paths = holder.result
        EventPicturePicker(
            self,
            pictures,
            node.data.get("event_picture", SAFE_EVENT_PICTURE),
            lambda sprite, n=node, paths=picture_paths: self._set_event_picture(n, sprite, paths),
            picture_paths=picture_paths,
        )

    def _on_drag(self, event):
        if self.drag_node:
            self.drag_node.x = int(self.canvas.canvasx(event.x) - NODE_W // 2)
            self.drag_node.y = int(self.canvas.canvasy(event.y) - NODE_H // 2)
            self.dirty = True
            self._draw()
        else:
            self.canvas.scan_dragto(event.x, event.y, gain=1)

    def _draw(self):
        self.canvas.delete("all")
        self.node_items.clear()
        min_x = min([-600] + [n.x - 400 for n in self.doc.nodes])
        min_y = min([-500] + [n.y - 300 for n in self.doc.nodes])
        max_x = max([CANVAS_W] + [n.x + NODE_W + 600 for n in self.doc.nodes])
        max_y = max([CANVAS_H] + [n.y + NODE_H + 600 for n in self.doc.nodes])
        self.canvas.configure(scrollregion=(min_x, min_y, max_x, max_y))
        # Grid lines
        for x in range(int(min_x), int(max_x), 160):
            self.canvas.create_line(x, min_y, x, max_y, fill="#2f3022")
        for y in range(int(min_y), int(max_y), 120):
            self.canvas.create_line(min_x, y, max_x, y, fill="#2f3022")

        lookup = {n.uid: n for n in self.doc.nodes}

        # Draw connection arrows first (behind nodes)
        for src in self.doc.nodes:
            for link in src.links:
                dst = lookup.get(link.get("target", ""))
                if not dst:
                    continue
                sx = src.x + NODE_W
                sy = src.y + NODE_H // 2
                dx = dst.x
                dy = dst.y + NODE_H // 2
                # Bezier-style curved wire via mid control point
                mx = (sx + dx) / 2
                self.canvas.create_line(sx, sy, mx, sy, mx, dy, dx, dy,
                                        fill="#b99045", width=2, smooth=True, arrow="last",
                                        arrowshape=(10, 12, 4))
                # Label mid-wire
                lx = (sx + dx) / 2
                ly = (sy + dy) / 2 - 10
                output_label = link.get("output", "next")
                self.canvas.create_rectangle(lx - 24, ly - 7, lx + 24, ly + 7,
                                             fill="#1c1a0e", outline="#806334", width=1)
                self.canvas.create_text(lx, ly, text=output_label, fill="#d0aa58", font=font(7, "bold"))

        # Node color scheme: (body_bg, header_color, header_text)
        style = {
            "event":      ("#3b3b29", "#6d5a38", PALETTE.accent),
            "action":     ("#2e3d22", "#3c5f2a", PALETTE.accent_good_bright),
            "trigger":    ("#4a3d24", "#806334", PALETTE.accent_warn),
            "decision":   ("#3b3021", "#5b4728", "#d0aa58"),
            "focus_hook": ("#4a3026", "#743226", "#b35a3c"),
        }
        KIND_ICONS = {
            "event": "▶ EVENT",
            "action": "⚡ ACTION",
            "trigger": "◈ TRIGGER",
            "decision": "⊞ DECISION",
            "focus_hook": "◎ FOCUS HOOK",
        }
        for node in self.doc.nodes:
            selected = node is self.selected
            body_bg, header_bg, header_fg = style.get(node.kind, ("#3b3b29", "#6d5a38", PALETTE.accent))
            outline = PALETTE.accent_glow if selected else "#211d14"
            lw = 3 if selected else 1
            ids = []
            # Main body
            ids.append(self.canvas.create_rectangle(
                node.x, node.y, node.x + NODE_W, node.y + NODE_H,
                fill=body_bg, outline=outline, width=lw))
            # Header bar
            ids.append(self.canvas.create_rectangle(
                node.x + lw, node.y + lw, node.x + NODE_W - lw, node.y + 22,
                fill=header_bg, outline="", width=0))
            # Kind label in header
            ids.append(self.canvas.create_text(
                node.x + NODE_W / 2, node.y + 12,
                text=KIND_ICONS.get(node.kind, node.kind.upper()),
                fill=header_fg, font=font(7, "bold")))
            # Title
            ids.append(self.canvas.create_text(
                node.x + NODE_W / 2, node.y + 46,
                text=node.title, fill=PALETTE.text_primary, font=font(9, "bold"),
                width=NODE_W - 16))
            # Sub-detail
            sub = ""
            if node.kind == "event":
                sub = _event_id(self.doc, node)
            elif node.kind == "action":
                sub = node.data.get("action_type", "action")
            elif node.kind == "trigger":
                sub = node.data.get("trigger_type", "trigger")
            elif node.kind == "focus_hook":
                sub = node.data.get("focus_id", "pick focus")[:26]
            elif node.kind == "decision":
                sub = node.data.get("decision_id", node.uid)[:26]
            ids.append(self.canvas.create_text(
                node.x + NODE_W / 2, node.y + 74,
                text=sub, fill=PALETTE.text_secondary, font=font(7),
                width=NODE_W - 14))
            # Output port dot (right edge mid)
            port_x = node.x + NODE_W
            port_y = node.y + NODE_H // 2
            ids.append(self.canvas.create_oval(port_x - 5, port_y - 5, port_x + 5, port_y + 5,
                                               fill=header_bg, outline=header_fg, width=2))
            # Input port dot (left edge mid)
            iport_x = node.x
            ids.append(self.canvas.create_oval(iport_x - 5, port_y - 5, iport_x + 5, port_y + 5,
                                               fill=body_bg, outline="#6d5a38", width=1))
            for item in ids:
                self.node_items[item] = node.uid

    def _new_uid(self, prefix: str) -> str:
        i = 1
        existing = {n.uid for n in self.doc.nodes}
        while f"{prefix}_{i}" in existing:
            i += 1
        return f"{prefix}_{i}"

    def _add_event(self):
        uid = self._new_uid("event")
        idx = len(self.doc.nodes)
        node = ChainNode(uid, "event", "New Event", 220 + idx * 30, 160 + idx * 25, {
            "event_type": "country_event",
            "receiver": self.doc.tag,
            "event_title": "New Event",
            "event_desc": "Write the event description here.",
            "options": ["Option A"],
            "trigger_mode": "manual",
            "trigger_date": "",
            "mean_time_days": "1",
            "fire_only_once": "yes",
        })
        self.doc.nodes.append(node)
        self._select(node)
        self.dirty = True
        self._draw()

    def _add_action(self):
        uid = self._new_uid("action")
        node = ChainNode(uid, "action", "New Action", 480, 240 + len(self.doc.nodes) * 20, {
            "action_type": "transfer_state",
            "state": "85",
            "from_tag": "POL",
            "to_tag": self.doc.tag,
        })
        self.doc.nodes.append(node)
        self._select(node)
        self.dirty = True
        self._draw()

    def _add_trigger(self):
        uid = self._new_uid("trigger")
        node = ChainNode(uid, "trigger", "New Trigger", 720, 240 + len(self.doc.nodes) * 20, {
            "trigger_type": "controls_state",
            "country": self.doc.tag,
            "state": "10",
        })
        self.doc.nodes.append(node)
        self._select(node)
        self.dirty = True
        self._draw()

    def _add_decision(self):
        uid = self._new_uid("decision")
        node = ChainNode(uid, "decision", "New Decision", 220, 460 + len(self.doc.nodes) * 20, {
            "decision_id": f"{self.doc.tag.lower()}_decision_1",
            "title": "New Decision",
            "desc": "Decision description.",
        })
        self.doc.nodes.append(node)
        self._select(node)
        self.dirty = True
        self._draw()

    def _add_focus_hook(self):
        uid = self._new_uid("focus_hook")
        focus_id = self.scan.focuses[0].focus_id if self.scan.focuses else "focus_id_here"
        node = ChainNode(uid, "focus_hook", "Focus Completion Hook", 80, 160, {
            "focus_id": focus_id,
            "fire_on_complete": True,
        })
        self.doc.nodes.append(node)
        self._select(node)
        self.dirty = True
        self._draw()

    def _begin_connect(self):
        if not self.selected:
            self._status("Select a source node first, then press CONNECT.", error=True)
            return
        self.pending_connect = self.selected
        kind = self.selected.kind
        hints = {
            "event":      "Click a target node. You'll choose which option (option_1/2/3) fires it.",
            "action":     "Click a target node — actions fire sequentially, so connect chains of actions.",
            "trigger":    "Click the action/event to fire when the trigger condition passes.",
            "decision":   "Click a Trigger for 'available' (when shown) or an Action/Event for 'complete' (on take).",
            "focus_hook": "Click an Event node to fire when this focus completes.",
        }
        hint = hints.get(kind, "Click the target node to wire it up.")
        self._status(f"CONNECT MODE — {self.selected.title}: {hint}")

    def _finish_connect(self, target: ChainNode):
        if not self.pending_connect:
            return
        source = self.pending_connect
        output = "next"
        if source.kind == "event":
            opts = source.data.get("options", ["Option A"])
            labels = [f"option_{i+1}" for i in range(MAX_EVENT_OPTIONS)]
            hint = "\n".join(
                f"• option_{i+1} → '{(opts[i] if i < len(opts) and opts[i] else f'Option {i+1}')}' fires this"
                for i in range(MAX_EVENT_OPTIONS)
            )
            output = simpledialog.askstring(
                "Which event option fires this?",
                f"Available outputs: {', '.join(labels)}\n\n{hint}\n\nType one:",
                initialvalue=labels[0] if labels else "option_1"
            ) or "option_1"
        elif source.kind == "decision":
            output = simpledialog.askstring(
                "Decision connection type",
                "Type the output name:\n\n"
                "• 'available' — connect to a Trigger node (shows decision when trigger passes)\n"
                "• 'complete'  — connect to an Action/Event/Trigger (fires when player takes decision)\n"
                "• 'visible'   — connect to a Trigger node (hides decision when trigger fails)\n"
                "• 'cancel'    — fires if the decision is cancelled",
                initialvalue="complete"
            ) or "complete"
        source.links.append({"output": output.strip(), "target": target.uid})
        self.pending_connect = None
        self.dirty = True
        self._draw()
        self._status(f"Connected {source.title} → {target.title} via '{output}'.")

    def _select(self, node: ChainNode):
        self.selected = node
        self._draw()
        self._render_inspector()

    def _clear_inspector(self):
        for child in self.inspect_body.winfo_children():
            child.destroy()

    def _show_empty_inspector(self):
        self._clear_inspector()
        tk.Label(self.inspect_body, text="Click a node to edit it.\nUse the toolbar to add events, actions, triggers, decisions, and focus hooks.",
                 bg=PALETTE.bg_panel, fg=PALETTE.text_dim, font=font(10), justify="left").pack(anchor="nw", padx=8, pady=18)
        HelpBox(
            self.inspect_body,
            "Start a chain",
            "Typical chains start with a Focus Hook or Decision, then fire an Event, then route each event option into Triggers or Actions.",
            bg=PALETTE.bg_panel,
            wraplength=340,
            compact=True,
        ).pack(fill="x", padx=8, pady=(0, 10))

    def _field(self, label: str, value: str, callback: Callable[[str], None], multiline: bool = False):
        row = tk.Frame(self.inspect_body, bg=PALETTE.bg_panel)
        row.pack(fill="x", padx=8, pady=5)
        tk.Label(row, text=label.upper(), bg=PALETTE.bg_panel, fg=PALETTE.text_secondary,
                 font=font(8, "bold"), anchor="w").pack(fill="x", pady=(0, 3))
        if multiline:
            text = tk.Text(row, height=5, bg=PALETTE.bg_panel_alt, fg=PALETTE.text_primary,
                           insertbackground=PALETTE.accent, relief="flat", highlightthickness=1,
                           highlightbackground=PALETTE.border, highlightcolor=PALETTE.accent,
                           font=font(9), wrap="word")
            text.insert("1.0", value)
            text.pack(fill="x")
            add_tooltip(text, f"Edit {label}. Keep raw HOI4 code balanced if this field contains script.")
            text.bind("<KeyRelease>", lambda _e=None: callback(text.get("1.0", "end-1c")))
            return text
        var = tk.StringVar(value=value)
        ent = dark_entry(row, textvariable=var)
        ent.pack(fill="x", ipady=3)
        add_tooltip(ent, f"Edit {label}. This value is saved into the chain document and generated HOI4 files.")
        var.trace_add("write", lambda *_: callback(var.get()))
        return ent

    def _combo(self, label: str, value: str, values: list[str], callback: Callable[[str], None]):
        row = tk.Frame(self.inspect_body, bg=PALETTE.bg_panel)
        row.pack(fill="x", padx=8, pady=5)
        tk.Label(row, text=label.upper(), bg=PALETTE.bg_panel, fg=PALETTE.text_secondary,
                 font=font(8, "bold"), anchor="w").pack(fill="x", pady=(0, 3))
        var = tk.StringVar(value=value)
        box = ttk.Combobox(row, textvariable=var, values=values, style="StateForge.TCombobox")
        box.pack(fill="x")
        add_tooltip(box, f"Choose {label}. The selected option controls which fields and HOI4 script are generated.")
        var.trace_add("write", lambda *_: callback(var.get()))
        return box

    def _start_date_preset(self, label: str, callback: Callable[[str], None]):
        if not self.start_date_values:
            return None
        row = tk.Frame(self.inspect_body, bg=PALETTE.bg_panel)
        row.pack(fill="x", padx=8, pady=(0, 5))
        tk.Label(row, text=label.upper(), bg=PALETTE.bg_panel, fg=PALETTE.text_dim,
                 font=font(7, "bold"), anchor="w").pack(fill="x", pady=(0, 2))
        var = tk.StringVar(value="")
        box = ttk.Combobox(row, textvariable=var, values=self.start_date_values,
                           style="StateForge.TCombobox", state="readonly")
        box.pack(fill="x")
        box.bind("<<ComboboxSelected>>", lambda _e=None: callback(var.get()))
        return box

    def _focus_picker(self, node: ChainNode):
        """Typeable country-only focus selector for Focus Hook nodes.

        The previous combobox was technically editable, but with hundreds of
        vanilla focus IDs it behaved like a locked junk drawer. This widget
        gives an actual search field and a filtered list. The backing scan is
        already country-filtered and mod-preferred, so this list should only
        contain the selected country's TAG_* focuses.
        """
        row = tk.Frame(self.inspect_body, bg=PALETTE.bg_panel)
        row.pack(fill="x", padx=8, pady=5)
        tk.Label(row, text="FOCUS HOOK SEARCH", bg=PALETTE.bg_panel, fg=PALETTE.text_secondary,
                 font=font(8, "bold"), anchor="w").pack(fill="x", pady=(0, 3))

        focus_refs = list(self.scan.focuses)
        focus_ids = [f.focus_id for f in focus_refs]
        current = (node.data.get("focus_id", "") or "").strip()
        if current and current not in focus_ids:
            focus_ids.insert(0, current)

        source_label = "No focus list found yet; type a focus ID manually."
        if focus_refs:
            source = focus_refs[0].source.upper()
            source_label = (
                f"Showing {len(focus_refs)} {source} focus ID(s) for {self.doc.tag}. "
                "Mod focuses hide vanilla focuses; vanilla appears only if no mod focus tree exists."
            )
        tk.Label(row, text=source_label, bg=PALETTE.bg_panel, fg=PALETTE.text_dim,
                 font=font(8), anchor="w", justify="left", wraplength=390).pack(fill="x", pady=(0, 5))

        search_var = tk.StringVar(value=current)
        ent = dark_entry(row, textvariable=search_var)
        ent.pack(fill="x", ipady=3)

        wrap = tk.Frame(row, bg=PALETTE.border)
        wrap.pack(fill="both", expand=False, pady=(6, 0))
        listbox = tk.Listbox(
            wrap, height=8, bg=PALETTE.bg_panel_alt, fg=PALETTE.text_primary,
            selectbackground=PALETTE.accent_dim, selectforeground=PALETTE.text_primary,
            activestyle="none", relief="flat", highlightthickness=0, font=font(9, mono=True),
            exportselection=False,
        )
        listbox.pack(fill="both", expand=True, padx=1, pady=1)

        shown: list[str] = []

        def refresh_list(*_args):
            nonlocal shown
            term = search_var.get().strip().lower()
            if term:
                shown = [fid for fid in focus_ids if term in fid.lower()]
            else:
                shown = list(focus_ids)
            listbox.delete(0, "end")
            for fid in shown[:250]:
                listbox.insert("end", fid)
            if current in shown:
                try:
                    idx = shown.index(current)
                    listbox.selection_clear(0, "end")
                    listbox.selection_set(idx)
                    listbox.see(idx)
                except tk.TclError:
                    pass

        def choose_selected(_event=None):
            sel = listbox.curselection()
            if not sel:
                return
            value = shown[sel[0]]
            node.data["focus_id"] = value
            search_var.set(value)
            self.dirty = True
            self._draw()

        def use_typed():
            value = search_var.get().strip()
            if not value:
                messagebox.showwarning("Focus Hook", "Type or select a focus ID first.")
                return
            node.data["focus_id"] = value
            self.dirty = True
            self._draw()
            self._status(f"Focus Hook set to {value}.")

        search_var.trace_add("write", refresh_list)
        listbox.bind("<<ListboxSelect>>", choose_selected)
        listbox.bind("<Double-Button-1>", choose_selected)
        refresh_list()

        FancyButton(row, text="USE TYPED / SELECTED FOCUS ID", command=use_typed,
                    bg=PALETTE.bg_panel_alt, fg=PALETTE.text_primary, hover_bg=PALETTE.border_bright,
                    border_color=PALETTE.border_bright, height_px=32, font_size=8, min_width_px=220
                    ).pack(fill="x", pady=(8, 0))
        return ent

    def _set_node_attr(self, node: ChainNode, key: str, value: str):
        if key == "title":
            node.title = value
        elif key == "event_picture":
            sprite = normalise_gfx_name(value, SAFE_EVENT_PICTURE)
            node.data[key] = sprite
            texture = _resolve_sprite_texture(self.game_root, self.mod_root, sprite)
            if texture:
                node.data["event_picture_path"] = str(texture)
            else:
                node.data.pop("event_picture_path", None)
        else:
            node.data[key] = value
        self.dirty = True
        if key in {"title", "action_type", "trigger_type", "focus_id", "decision_id"}:
            self._draw()
        if key in {"action_type", "trigger_type"}:
            # Defer inspector rebuild so the active combo widget isn't destroyed mid-trace
            self.after(1, self._render_inspector)

    def _render_inspector(self):
        self._clear_inspector()
        node = self.selected
        if not node:
            self._show_empty_inspector()
            return
        tk.Label(self.inspect_body, text=f"{node.kind.upper()} NODE", bg=PALETTE.bg_panel, fg=PALETTE.text_primary,
                 font=font(12, "bold")).pack(anchor="w", padx=8, pady=(2, 8))
        self._field("Node title", node.title, lambda v: self._set_node_attr(node, "title", v))
        if node.kind == "event":
            self._combo("Event popup type", node.data.get("event_type", "country_event"), EVENT_TYPES, lambda v: self._set_node_attr(node, "event_type", v if v in EVENT_TYPES else "country_event"))
            self._combo("Receiver country", node.data.get("receiver", self.doc.tag), self._known_tags(), lambda v: self._set_node_attr(node, "receiver", v.upper()))
            self._field("Event name", node.data.get("event_title", node.title), lambda v: self._set_node_attr(node, "event_title", v))
            self._field("Event description", node.data.get("event_desc", ""), lambda v: self._set_node_attr(node, "event_desc", v), multiline=True)
            self._field("Picture GFX (event sprites only)", node.data.get("event_picture", SAFE_EVENT_PICTURE), lambda v: self._set_node_attr(node, "event_picture", normalise_gfx_name(v, SAFE_EVENT_PICTURE)))
            self._field("Timeout days (optional)", node.data.get("event_timeout_days", ""), lambda v: self._set_node_attr(node, "event_timeout_days", v))
            self._combo("Trigger mode", node.data.get("trigger_mode", "manual"), EVENT_TRIGGER_MODES, lambda v: self._set_node_attr(node, "trigger_mode", v if v in EVENT_TRIGGER_MODES else "manual"))
            if node.data.get("trigger_mode", "manual") == "date":
                self._field("Trigger after date (YYYY.M.D)", node.data.get("trigger_date", "1939.1.1"), lambda v: self._set_node_attr(node, "trigger_date", v))
                self._start_date_preset("Use project start date", lambda v, n=node: self._set_node_attr(n, "trigger_date", v))
                self._field("Mean time to happen days", node.data.get("mean_time_days", "1"), lambda v: self._set_node_attr(node, "mean_time_days", v))
                self._combo("Fire only once", _yes_no(node.data.get("fire_only_once", "yes"), "yes"), YES_NO, lambda v: self._set_node_attr(node, "fire_only_once", _yes_no(v, "yes")))
            pic_row = tk.Frame(self.inspect_body, bg=PALETTE.bg_panel)
            pic_row.pack(fill="x", padx=8, pady=(0, 8))
            FancyButton(pic_row, text="CHOOSE EXISTING EVENT GFX", command=lambda n=node: self._choose_existing_event_picture(n),
                        bg=PALETTE.bg_panel_alt, fg=PALETTE.text_primary, hover_bg=PALETTE.border_bright,
                        border_color=PALETTE.border_bright, height_px=30, font_size=8,
                        min_width_px=210).pack(fill="x", pady=(0, 4))
            FancyButton(pic_row, text="IMPORT EVENT PHOTO", command=lambda n=node: self._import_event_photo(n),
                        bg=PALETTE.bg_panel_alt, fg=PALETTE.text_primary, hover_bg=PALETTE.border_bright,
                        border_color=PALETTE.border_bright, height_px=30, font_size=8,
                        min_width_px=170).pack(fill="x", pady=(0, 4))
            FancyButton(pic_row, text="RENDER POPUP", command=lambda n=node: self._render_event_popup(n),
                        bg="#26391f", fg=PALETTE.accent_good_bright, hover_bg="#314b29",
                        border_color=PALETTE.accent_good, height_px=30, font_size=8,
                        min_width_px=140).pack(fill="x")
            opts = node.data.get("options", ["Option A"])
            while len(opts) < MAX_EVENT_OPTIONS:
                opts.append("")
            for i in range(MAX_EVENT_OPTIONS):
                self._field(f"Option {i+1}", opts[i], lambda v, idx=i: self._set_option(node, idx, v))
            tk.Label(self.inspect_body, text=f"Generated ID: {_event_id(self.doc, node)}", bg=PALETTE.bg_panel,
                     fg=PALETTE.text_dim, font=font(8)).pack(anchor="w", padx=8, pady=4)
        elif node.kind == "action":
            self._combo("Action type", node.data.get("action_type", "transfer_state"), ACTION_TYPES, lambda v: self._set_node_attr(node, "action_type", v))
            self._action_fields(node)
        elif node.kind == "trigger":
            self._combo("Trigger type", node.data.get("trigger_type", "controls_state"), TRIGGER_TYPES, lambda v: self._set_node_attr(node, "trigger_type", v))
            self._trigger_fields(node)
        elif node.kind == "decision":
            self._field("Decision ID", node.data.get("decision_id", node.uid), lambda v: self._set_node_attr(node, "decision_id", _safe_id(v, node.uid)))
            self._field("Decision name", node.data.get("title", node.title), lambda v: self._set_node_attr(node, "title", v))
            self._field("Decision description", node.data.get("desc", ""), lambda v: self._set_node_attr(node, "desc", v), multiline=True)
            self._field("Political power cost (optional)", node.data.get("cost", ""), lambda v: self._set_node_attr(node, "cost", v))
            self._field("Remove after days (optional)", node.data.get("days_remove", ""), lambda v: self._set_node_attr(node, "days_remove", v))
            self._combo("Fire only once", _yes_no(node.data.get("fire_only_once", "no"), "no"), YES_NO, lambda v: self._set_node_attr(node, "fire_only_once", _yes_no(v, "no")))
            self._field("AI will do factor", node.data.get("ai_factor", "0"), lambda v: self._set_node_attr(node, "ai_factor", v))
            HelpBox(
                self.inspect_body,
                "Decision wires",
                "Use visible -> Trigger to hide the decision, available -> Trigger to allow it, complete -> Action/Event/Trigger for the click effect, and cancel -> Action/Event/Trigger for cancellation cleanup.",
                bg=PALETTE.bg_panel,
                wraplength=340,
                compact=True,
            ).pack(fill="x", padx=8, pady=6)
        elif node.kind == "focus_hook":
            self._focus_picker(node)
            HelpBox(
                self.inspect_body,
                "Focus hook",
                "When saved, StateForge creates a mod copy of the focus file if needed and adds a country_event call inside completion_reward.",
                bg=PALETTE.bg_panel,
                wraplength=340,
                compact=True,
            ).pack(fill="x", padx=8, pady=6)
        self._links_panel(node)
        FancyButton(self.inspect_body, text="DELETE NODE", command=self._delete_selected, bg="#4a2119",
                    fg=PALETTE.accent_danger_bright, hover_bg="#5d2a1f", border_color=PALETTE.accent_danger,
                    height_px=36, font_size=9, min_width_px=140).pack(fill="x", padx=8, pady=(12, 6))

    def _set_option(self, node: ChainNode, idx: int, value: str):
        opts = node.data.get("options", ["Option A"])
        while len(opts) <= idx:
            opts.append("")
        opts[idx] = value
        node.data["options"] = opts[:MAX_EVENT_OPTIONS]
        self.dirty = True

    def _known_tags(self) -> list[str]:
        tags = sorted({self.choice.tag} | {s.owner.upper() for s in self.summaries if _tag_ok(s.owner.upper())})
        return tags

    def _state_values(self) -> list[str]:
        vals = []
        for s in sorted(self.summaries, key=lambda x: x.state_id):
            vals.append(f"{s.state_id} - {s.name}")
        return vals

    def _action_fields(self, node: ChainNode):
        t = node.data.get("action_type", "transfer_state")
        if t == "transfer_state":
            # Show currently selected state(s)
            state_ids = node.data.get("states", [])
            single = node.data.get("state", "")
            if state_ids:
                label_text = ", ".join(str(s) for s in state_ids[:6])
                if len(state_ids) > 6:
                    label_text += f" (+{len(state_ids)-6} more)"
            elif single:
                label_text = str(single)
            else:
                label_text = "None selected — click Pick States"
            sr = tk.Frame(self.inspect_body, bg=PALETTE.bg_panel)
            sr.pack(fill="x", padx=8, pady=5)
            tk.Label(sr, text="STATES TO TRANSFER", bg=PALETTE.bg_panel, fg=PALETTE.text_secondary,
                     font=font(8, "bold"), anchor="w").pack(fill="x", pady=(0, 3))
            tk.Label(sr, text=label_text, bg=PALETTE.bg_field, fg=PALETTE.accent_good_bright,
                     font=font(9, mono=True), anchor="w", padx=6, pady=4).pack(fill="x")
            FancyButton(sr, text="PICK STATES...", command=lambda: self._open_state_picker(node),
                        bg="#26391f", fg=PALETTE.accent_good_bright, hover_bg="#314b29",
                        border_color=PALETTE.accent_good, height_px=32, font_size=9, min_width_px=160
                        ).pack(fill="x", pady=(5, 0))
            self._combo("Transfer to (owner/controller)", node.data.get("to_tag", self.doc.tag), self._known_tags(), lambda v: self._set_node_attr(node, "to_tag", v.upper()))
        elif t == "peace_and_transfer_states":
            self._combo("White peace country A", node.data.get("country_a", self.doc.tag), self._known_tags(), lambda v: self._set_node_attr(node, "country_a", v.upper()))
            self._combo("White peace country B", node.data.get("country_b", "POL"), self._known_tags(), lambda v: self._set_node_attr(node, "country_b", v.upper()))
            state_ids = node.data.get("states", [])
            single = node.data.get("state", "")
            if state_ids:
                label_text = ", ".join(str(s) for s in state_ids[:6])
                if len(state_ids) > 6:
                    label_text += f" (+{len(state_ids)-6} more)"
            elif single:
                label_text = str(single)
            else:
                label_text = "None selected — click Pick States"
            sr = tk.Frame(self.inspect_body, bg=PALETTE.bg_panel)
            sr.pack(fill="x", padx=8, pady=5)
            tk.Label(sr, text="STATES TO TRANSFER AFTER PEACE", bg=PALETTE.bg_panel, fg=PALETTE.text_secondary,
                     font=font(8, "bold"), anchor="w").pack(fill="x", pady=(0, 3))
            tk.Label(sr, text=label_text, bg=PALETTE.bg_field, fg=PALETTE.accent_good_bright,
                     font=font(9, mono=True), anchor="w", padx=6, pady=4).pack(fill="x")
            FancyButton(sr, text="PICK STATES...", command=lambda: self._open_state_picker(node),
                        bg="#26391f", fg=PALETTE.accent_good_bright, hover_bg="#314b29",
                        border_color=PALETTE.accent_good, height_px=32, font_size=9, min_width_px=160
                        ).pack(fill="x", pady=(5, 0))
            self._combo("Transfer to (owner/controller)", node.data.get("to_tag", self.doc.tag), self._known_tags(), lambda v: self._set_node_attr(node, "to_tag", v.upper()))
        elif t == "conditional_white_peace":
            self._combo("Country that must control province", node.data.get("controller", self.doc.tag), self._known_tags(), lambda v: self._set_node_attr(node, "controller", v.upper()))
            self._field("Province ID", node.data.get("province", "0"), lambda v: self._set_node_attr(node, "province", v))
            self._combo("White peace country A", node.data.get("country_a", self.doc.tag), self._known_tags(), lambda v: self._set_node_attr(node, "country_a", v.upper()))
            self._combo("White peace country B", node.data.get("country_b", "POL"), self._known_tags(), lambda v: self._set_node_attr(node, "country_b", v.upper()))
        elif t == "declare_war":
            self._combo("Attacker", node.data.get("attacker", self.doc.tag), self._known_tags(), lambda v: self._set_node_attr(node, "attacker", v.upper()))
            self._combo("Defender", node.data.get("defender", "POL"), self._known_tags(), lambda v: self._set_node_attr(node, "defender", v.upper()))
            self._combo("War goal type", node.data.get("war_goal", "annex_everything"), WAR_GOAL_TYPES, lambda v: self._set_node_attr(node, "war_goal", v))
        elif t == "white_peace":
            self._combo("Country A", node.data.get("country_a", self.doc.tag), self._known_tags(), lambda v: self._set_node_attr(node, "country_a", v.upper()))
            self._combo("Country B", node.data.get("country_b", "POL"), self._known_tags(), lambda v: self._set_node_attr(node, "country_b", v.upper()))
        elif t == "add_political_power":
            self._combo("Target", node.data.get("target", self.doc.tag), self._known_tags(), lambda v: self._set_node_attr(node, "target", v.upper()))
            self._field("Amount (negative to remove)", node.data.get("amount", "50"), lambda v: self._set_node_attr(node, "amount", v))
        elif t == "add_manpower":
            self._combo("Target", node.data.get("target", self.doc.tag), self._known_tags(), lambda v: self._set_node_attr(node, "target", v.upper()))
            self._field("Amount (in units, not thousands)", node.data.get("amount", "5000"), lambda v: self._set_node_attr(node, "amount", v))
        elif t in {"add_ideas", "remove_ideas"}:
            self._combo("Target", node.data.get("target", self.doc.tag), self._known_tags(), lambda v: self._set_node_attr(node, "target", v.upper()))
            self._field("Idea/spirit ID", node.data.get("idea", "idea_id_here"), lambda v: self._set_node_attr(node, "idea", v))
        elif t in {"set_country_flag", "clear_country_flag"}:
            self._combo("Target country", node.data.get("target", self.doc.tag), self._known_tags(), lambda v: self._set_node_attr(node, "target", v.upper()))
            self._field("Flag name (scripted ID)", node.data.get("flag", f"{self.doc.tag}_chain_flag"), lambda v: self._set_node_attr(node, "flag", v))
        elif t in {"set_global_flag", "clear_global_flag"}:
            self._field("Global flag name", node.data.get("flag", f"{self.doc.tag}_global_chain_flag"), lambda v: self._set_node_attr(node, "flag", v))
        elif t == "country_event":
            self._combo("Target country", node.data.get("target", self.doc.tag), self._known_tags(), lambda v: self._set_node_attr(node, "target", v.upper()))
            self._field("Event ID (e.g. namespace.1)", node.data.get("event_id", f"{self.doc.namespace}.1"), lambda v: self._set_node_attr(node, "event_id", v))
            self._field("Days delay", node.data.get("days", "1"), lambda v: self._set_node_attr(node, "days", v))
        elif t == "news_event":
            self._field("News event ID", node.data.get("event_id", "news.1"), lambda v: self._set_node_attr(node, "event_id", v))
            self._field("Days delay", node.data.get("days", "1"), lambda v: self._set_node_attr(node, "days", v))
        elif t == "every_country_event":
            self._field("Country event ID", node.data.get("event_id", f"{self.doc.namespace}.1"), lambda v: self._set_node_attr(node, "event_id", v))
            self._field("Days delay", node.data.get("days", "1"), lambda v: self._set_node_attr(node, "days", v))
            self._field("Every-country limit trigger", node.data.get("limit", "always = yes"), lambda v: self._set_node_attr(node, "limit", v), multiline=True)
        elif t == "add_stability":
            self._combo("Target", node.data.get("target", self.doc.tag), self._known_tags(), lambda v: self._set_node_attr(node, "target", v.upper()))
            self._field("Amount (0.05 = +5%, negative to remove)", node.data.get("amount", "0.05"), lambda v: self._set_node_attr(node, "amount", v))
        elif t == "add_war_support":
            self._combo("Target", node.data.get("target", self.doc.tag), self._known_tags(), lambda v: self._set_node_attr(node, "target", v.upper()))
            self._field("Amount (0.05 = +5%, negative to remove)", node.data.get("amount", "0.05"), lambda v: self._set_node_attr(node, "amount", v))
        elif t == "create_wargoal":
            self._combo("Attacker", node.data.get("attacker", self.doc.tag), self._known_tags(), lambda v: self._set_node_attr(node, "attacker", v.upper()))
            self._combo("Defender", node.data.get("defender", "POL"), self._known_tags(), lambda v: self._set_node_attr(node, "defender", v.upper()))
            self._combo("War goal type", node.data.get("war_goal", "annex_everything"), WAR_GOAL_TYPES, lambda v: self._set_node_attr(node, "war_goal", v))
        elif t in {"puppet", "annex_country"}:
            self._combo("Master / annexer", node.data.get("master", self.doc.tag), self._known_tags(), lambda v: self._set_node_attr(node, "master", v.upper()))
            self._combo("Subject / target", node.data.get("subject", "POL"), self._known_tags(), lambda v: self._set_node_attr(node, "subject", v.upper()))
        elif t == "create_faction":
            self._combo("Faction leader", node.data.get("target", self.doc.tag), self._known_tags(), lambda v: self._set_node_attr(node, "target", v.upper()))
            self._field("Faction name (shown in-game)", node.data.get("faction_name", f"{self.doc.tag}_faction"), lambda v: self._set_node_attr(node, "faction_name", v))
        elif t == "add_to_faction":
            self._combo("Faction leader country", node.data.get("leader", self.doc.tag), self._known_tags(), lambda v: self._set_node_attr(node, "leader", v.upper()))
            self._combo("Country to add", node.data.get("member", "POL"), self._known_tags(), lambda v: self._set_node_attr(node, "member", v.upper()))
        elif t == "leave_faction":
            self._combo("Country leaving", node.data.get("target", self.doc.tag), self._known_tags(), lambda v: self._set_node_attr(node, "target", v.upper()))
        elif t == "set_ruling_party":
            self._combo("Target country", node.data.get("target", self.doc.tag), self._known_tags(), lambda v: self._set_node_attr(node, "target", v.upper()))
            self._combo("New ruling ideology", node.data.get("ideology", "fascism"), IDEOLOGY_TYPES, lambda v: self._set_node_attr(node, "ideology", v))
        elif t == "add_popularity":
            self._combo("Target country", node.data.get("target", self.doc.tag), self._known_tags(), lambda v: self._set_node_attr(node, "target", v.upper()))
            self._combo("Ideology", node.data.get("ideology", "fascism"), IDEOLOGY_TYPES, lambda v: self._set_node_attr(node, "ideology", v))
            self._field("Amount (0.1 = +10%)", node.data.get("amount", "0.1"), lambda v: self._set_node_attr(node, "amount", v))
        elif t == "add_state_claim":
            self._combo("Claiming country", node.data.get("target", self.doc.tag), self._known_tags(), lambda v: self._set_node_attr(node, "target", v.upper()))
            self._combo("State to claim", node.data.get("state", "85"), self._state_values(), lambda v: self._set_node_attr(node, "state", v))
        elif t == "release_puppet":
            self._combo("Master country", node.data.get("master", self.doc.tag), self._known_tags(), lambda v: self._set_node_attr(node, "master", v.upper()))
            self._combo("Country to make a puppet (uses HOI4 'puppet = TAG')", node.data.get("subject", "POL"), self._known_tags(), lambda v: self._set_node_attr(node, "subject", v.upper()))
        elif t == "add_equipment_to_stockpile":
            self._combo("Target country", node.data.get("target", self.doc.tag), self._known_tags(), lambda v: self._set_node_attr(node, "target", v.upper()))
            self._field("Equipment type (e.g. infantry_equipment_1)", node.data.get("equipment", "infantry_equipment_1"), lambda v: self._set_node_attr(node, "equipment", v))
            self._field("Amount", node.data.get("amount", "500"), lambda v: self._set_node_attr(node, "amount", v))
        elif t == "add_tech_bonus":
            self._combo("Target country", node.data.get("target", self.doc.tag), self._known_tags(), lambda v: self._set_node_attr(node, "target", v.upper()))
            self._field("Technology category (e.g. infantry_weapons)", node.data.get("category", "infantry_weapons"), lambda v: self._set_node_attr(node, "category", v))
            self._field("Bonus (0.5 = 50% faster research)", node.data.get("bonus", "0.5"), lambda v: self._set_node_attr(node, "bonus", v))
        else:  # custom_effect_text
            self._field("Custom HOI4 effect (raw Clausewitz)", node.data.get("custom", "# custom effect"), lambda v: self._set_node_attr(node, "custom", v), multiline=True)
        # Contextual help
        help_text = CONNECTION_HELP.get(t)
        if help_text:
            HelpBox(
                self.inspect_body,
                "Action help",
                help_text,
                bg=PALETTE.bg_panel,
                wraplength=340,
                compact=True,
            ).pack(fill="x", padx=8, pady=(4, 0))
        # Additional effects (raw HOI4 effect slots)
        if t != "custom_effect_text":
            tk.Frame(self.inspect_body, bg=PALETTE.border, height=1).pack(fill="x", padx=8, pady=(10, 4))
            tk.Label(self.inspect_body, text=f"ADDITIONAL EFFECTS (optional, raw HOI4 — up to {MAX_ACTION_EXTRA_EFFECTS})",
                     bg=PALETTE.bg_panel, fg=PALETTE.text_secondary, font=font(8, "bold"), anchor="w"
                     ).pack(fill="x", padx=8, pady=(0, 2))
            tk.Label(self.inspect_body, text="Stack extra effects on this action — e.g. add_political_power = 50",
                     bg=PALETTE.bg_panel, fg=PALETTE.text_dim, font=font(8), anchor="w", wraplength=390
                     ).pack(fill="x", padx=8, pady=(0, 4))
            for i in range(1, MAX_ACTION_EXTRA_EFFECTS + 1):
                ek = f"extra_effect_{i}"
                self._field(f"Extra effect {i}", node.data.get(ek, ""),
                            lambda v, k=ek: self._set_node_attr(node, k, v), multiline=True)

    def _open_state_picker(self, node: ChainNode):
        """Open a multi-select state picker dialog for transfer_state action nodes."""
        dlg = tk.Toplevel(self)
        apply_window_chrome(dlg, "SELECT STATES TO TRANSFER")
        dlg.geometry("660x560")
        dlg.minsize(480, 400)
        dlg.grab_set()
        bring_to_front(dlg)

        tk.Frame(dlg, bg=PALETTE.accent, height=3).pack(fill="x")
        top = tk.Frame(dlg, bg=PALETTE.bg_void, padx=16, pady=12)
        top.pack(fill="x")
        tk.Label(top, text="SELECT STATES TO TRANSFER", bg=PALETTE.bg_void, fg=PALETTE.text_primary,
                 font=font(13, "bold")).pack(anchor="w")
        tk.Label(top, text="Hold Ctrl to select multiple states. All selected states will be transferred to the target country.",
                 bg=PALETTE.bg_void, fg=PALETTE.text_secondary, font=font(9), anchor="w", wraplength=620
                 ).pack(fill="x", pady=(2, 8))

        search_var = tk.StringVar()
        sr = tk.Frame(top, bg=PALETTE.bg_void)
        sr.pack(fill="x")
        tk.Label(sr, text="SEARCH", bg=PALETTE.bg_void, fg=PALETTE.text_secondary,
                 font=font(8, "bold")).pack(side="left")
        ent = dark_entry(sr, textvariable=search_var)
        ent.pack(side="left", fill="x", expand=True, padx=(8, 0), ipady=3)
        ent.focus_set()

        all_sv = self._state_values()
        shown: list[str] = []

        wrap = tk.Frame(dlg, bg=PALETTE.border)
        wrap.pack(fill="both", expand=True, padx=12, pady=4)
        wrap.grid_rowconfigure(0, weight=1)
        wrap.grid_columnconfigure(0, weight=1)
        lb = tk.Listbox(wrap, selectmode="extended", bg=PALETTE.bg_panel_alt, fg=PALETTE.text_primary,
                        selectbackground=PALETTE.accent_dim, selectforeground=PALETTE.text_primary,
                        activestyle="none", relief="flat", highlightthickness=0,
                        font=font(9, mono=True), exportselection=False)
        sb = ttk.Scrollbar(wrap, orient="vertical", command=lb.yview,
                           style="StateForge.Vertical.TScrollbar")
        lb.configure(yscrollcommand=sb.set)
        lb.grid(row=0, column=0, sticky="nsew", padx=(1, 0), pady=1)
        sb.grid(row=0, column=1, sticky="ns", padx=(0, 1), pady=1)

        def refresh_list(*_):
            nonlocal shown
            q = search_var.get().strip().lower()
            shown = [s for s in all_sv if not q or q in s.lower()]
            lb.delete(0, "end")
            for sv in shown[:800]:
                lb.insert("end", sv)

        search_var.trace_add("write", refresh_list)
        refresh_list()

        # Pre-select currently chosen states
        current_ids = {str(s) for s in node.data.get("states", [])}
        if not current_ids:
            single = node.data.get("state", "")
            if single:
                current_ids = {_state_name_to_id(single)}
        for idx, sv in enumerate(shown):
            if _state_name_to_id(sv) in current_ids:
                lb.selection_set(idx)

        btn_row = tk.Frame(dlg, bg=PALETTE.bg_panel, padx=12, pady=8)
        btn_row.pack(fill="x")
        sel_lbl = tk.Label(btn_row, text="0 states selected", bg=PALETTE.bg_panel,
                           fg=PALETTE.text_dim, font=font(9))
        sel_lbl.pack(side="left")

        def update_count(*_):
            n = len(lb.curselection())
            sel_lbl.config(text=f"{n} state{'s' if n != 1 else ''} selected")
        lb.bind("<<ListboxSelect>>", update_count)
        update_count()

        def confirm():
            sel = lb.curselection()
            if not sel:
                messagebox.showwarning("No Selection", "Select at least one state.", parent=dlg)
                return
            ids = [_state_name_to_id(shown[i]) for i in sel]
            node.data["states"] = ids
            node.data["state"] = ids[0] if ids else "0"
            self.dirty = True
            self._draw()
            self._render_inspector()
            dlg.destroy()

        FancyButton(btn_row, text="CANCEL", command=dlg.destroy,
                    bg=PALETTE.bg_panel_alt, fg=PALETTE.text_primary, hover_bg=PALETTE.border_bright,
                    border_color=PALETTE.border_bright, height_px=36, font_size=9, min_width_px=100
                    ).pack(side="right", padx=(8, 0))
        FancyButton(btn_row, text="CONFIRM SELECTION", command=confirm,
                    bg="#26391f", fg=PALETTE.accent_good_bright, hover_bg="#314b29",
                    border_color=PALETTE.accent_good, height_px=36, font_size=9, min_width_px=190
                    ).pack(side="right")

    def _jump_to_node(self, target: ChainNode):
        """Select a node and scroll the canvas to center on it."""
        self._select(target)
        cx = target.x + NODE_W // 2
        cy = target.y + NODE_H // 2
        self.canvas.xview_moveto(max(0.0, min(1.0, (cx - 350) / CANVAS_W)))
        self.canvas.yview_moveto(max(0.0, min(1.0, (cy - 250) / CANVAS_H)))

    def _trigger_fields(self, node: ChainNode):
        t = node.data.get("trigger_type", "controls_state")
        if t in {"controls_state", "owns_state"}:
            self._combo("Country", node.data.get("country", self.doc.tag), self._known_tags(), lambda v: self._set_node_attr(node, "country", v.upper()))
            self._combo("State", node.data.get("state", "10"), self._state_values(), lambda v: self._set_node_attr(node, "state", v))
        elif t == "has_full_control_of_state":
            self._combo("Country", node.data.get("country", self.doc.tag), self._known_tags(), lambda v: self._set_node_attr(node, "country", v.upper()))
            self._combo("State", node.data.get("state", "10"), self._state_values(), lambda v: self._set_node_attr(node, "state", v))
        elif t == "controls_province":
            self._combo("Country", node.data.get("country", self.doc.tag), self._known_tags(), lambda v: self._set_node_attr(node, "country", v.upper()))
            self._field("Province ID", node.data.get("province", "0"), lambda v: self._set_node_attr(node, "province", v))
        elif t == "at_war":
            self._combo("Country A", node.data.get("country_a", self.doc.tag), self._known_tags(), lambda v: self._set_node_attr(node, "country_a", v.upper()))
            self._combo("Country B", node.data.get("country_b", "POL"), self._known_tags(), lambda v: self._set_node_attr(node, "country_b", v.upper()))
        elif t == "not_at_war":
            self._combo("Country", node.data.get("country", self.doc.tag), self._known_tags(), lambda v: self._set_node_attr(node, "country", v.upper()))
        elif t == "has_country_flag":
            self._combo("Country", node.data.get("country", self.doc.tag), self._known_tags(), lambda v: self._set_node_attr(node, "country", v.upper()))
            self._field("Flag", node.data.get("flag", f"{self.doc.tag}_chain_flag"), lambda v: self._set_node_attr(node, "flag", v))
        elif t == "has_global_flag":
            self._field("Global flag", node.data.get("flag", f"{self.doc.tag}_global_chain_flag"), lambda v: self._set_node_attr(node, "flag", v))
        elif t == "date_after":
            self._field("Date (YYYY.M.D)", node.data.get("date", "1939.1.1"), lambda v: self._set_node_attr(node, "date", v))
            self._start_date_preset("Use project start date", lambda v, n=node: self._set_node_attr(n, "date", v))
        elif t == "has_war":
            self._combo("Country", node.data.get("country", self.doc.tag), self._known_tags(), lambda v: self._set_node_attr(node, "country", v.upper()))
        elif t == "has_government":
            self._combo("Country", node.data.get("country", self.doc.tag), self._known_tags(), lambda v: self._set_node_attr(node, "country", v.upper()))
            self._combo("Ideology", node.data.get("ideology", "fascism"), ["fascism", "communism", "democratic", "neutrality"], lambda v: self._set_node_attr(node, "ideology", v))
        elif t == "has_idea":
            self._combo("Country", node.data.get("country", self.doc.tag), self._known_tags(), lambda v: self._set_node_attr(node, "country", v.upper()))
            self._field("Idea ID", node.data.get("idea", "idea_id_here"), lambda v: self._set_node_attr(node, "idea", v))
        elif t == "has_tech":
            self._combo("Country", node.data.get("country", self.doc.tag), self._known_tags(), lambda v: self._set_node_attr(node, "country", v.upper()))
            self._field("Technology ID", node.data.get("tech", "tech_id_here"), lambda v: self._set_node_attr(node, "tech", v))
        elif t in {"has_political_power", "has_stability", "has_war_support"}:
            self._combo("Country", node.data.get("country", self.doc.tag), self._known_tags(), lambda v: self._set_node_attr(node, "country", v.upper()))
            default = "100" if t == "has_political_power" else "0.5"
            self._field("Minimum value", node.data.get("amount", default), lambda v: self._set_node_attr(node, "amount", v))
        elif t in {"is_faction_leader", "has_capitulated"}:
            self._combo("Country", node.data.get("country", self.doc.tag), self._known_tags(), lambda v: self._set_node_attr(node, "country", v.upper()))
        elif t == "is_in_faction_with":
            self._combo("Country A", node.data.get("country_a", self.doc.tag), self._known_tags(), lambda v: self._set_node_attr(node, "country_a", v.upper()))
            self._combo("Country B", node.data.get("country_b", "POL"), self._known_tags(), lambda v: self._set_node_attr(node, "country_b", v.upper()))
        elif t == "num_divisions":
            self._combo("Country", node.data.get("country", self.doc.tag), self._known_tags(), lambda v: self._set_node_attr(node, "country", v.upper()))
            self._field("Minimum divisions", node.data.get("amount", "10"), lambda v: self._set_node_attr(node, "amount", v))
        elif t == "strength_ratio":
            self._combo("Country A", node.data.get("country_a", self.doc.tag), self._known_tags(), lambda v: self._set_node_attr(node, "country_a", v.upper()))
            self._combo("Country B", node.data.get("country_b", "POL"), self._known_tags(), lambda v: self._set_node_attr(node, "country_b", v.upper()))
            self._field("Minimum ratio (A vs B)", node.data.get("ratio", "1.5"), lambda v: self._set_node_attr(node, "ratio", v))
        else:
            self._field("Custom HOI4 trigger text", node.data.get("custom", "always = yes"), lambda v: self._set_node_attr(node, "custom", v), multiline=True)
        # Show contextual help for the chosen trigger type
        help_text = CONNECTION_HELP.get(t)
        if help_text:
            HelpBox(
                self.inspect_body,
                "Trigger help",
                help_text,
                bg=PALETTE.bg_panel,
                wraplength=340,
                compact=True,
            ).pack(fill="x", padx=8, pady=(4, 0))

    def _links_panel(self, node: ChainNode):
        panel = tk.Frame(self.inspect_body, bg=PALETTE.bg_panel_alt, padx=8, pady=8)
        panel.pack(fill="x", padx=8, pady=8)
        tk.Label(panel, text="OUTGOING CONNECTIONS", bg=PALETTE.bg_panel_alt, fg=PALETTE.text_secondary,
                 font=font(8, "bold")).pack(anchor="w")
        # Connection guide per node type
        guides = {
            "event":      "Each option connects to an Action, Trigger, or Event node.",
            "action":     "Actions can connect with output next to stack more actions in order.",
            "trigger":    "Connect to Action/Event nodes to fire when the condition passes.",
            "decision":   "Use visible and available for triggers, complete for the click effect, and cancel for cleanup.",
            "focus_hook": "Connect to an Event node — fires when the hooked focus completes.",
        }
        guide = guides.get(node.kind, "")
        if guide:
            tk.Label(panel, text=guide, bg=PALETTE.bg_panel_alt, fg=PALETTE.text_dim,
                     font=font(8), wraplength=360, justify="left").pack(fill="x", pady=(2, 6))
        if not node.links:
            tk.Label(panel, text="No outgoing wires yet. Select this node then press CONNECT.", bg=PALETTE.bg_panel_alt, fg=PALETTE.text_dim,
                     font=font(8)).pack(anchor="w", pady=(4, 0))
        else:
            lookup = {n.uid: n for n in self.doc.nodes}
            for link in node.links:
                target_node = lookup.get(link.get("target", ""))
                target_name = target_node.title if target_node else link.get("target", "?")
                target_kind = f" [{target_node.kind}]" if target_node else ""
                row = tk.Frame(panel, bg=PALETTE.border)
                row.pack(fill="x", pady=(3, 0))
                inner = tk.Frame(row, bg=PALETTE.bg_panel)
                inner.pack(fill="x", padx=1, pady=1)
                tk.Label(inner, text=f"▶ {link.get('output', 'next')}", bg=PALETTE.bg_panel,
                         fg="#d0aa58", font=font(8, "bold"), width=12, anchor="w").pack(side="left", padx=(6, 0))
                if target_node:
                    FancyButton(inner, text="JUMP", command=lambda tn=target_node: self._jump_to_node(tn),
                                bg=PALETTE.bg_field, fg=PALETTE.accent, hover_bg=PALETTE.border_bright,
                                border_color=PALETTE.accent_dim, height_px=22, font_size=7, min_width_px=48
                                ).pack(side="right", padx=(2, 4))
                tk.Label(inner, text=f"→ {target_name}{target_kind}", bg=PALETTE.bg_panel,
                         fg=PALETTE.text_primary, font=font(8), anchor="w").pack(side="left", fill="x", expand=True, padx=(4, 6))
        FancyButton(panel, text="CLEAR CONNECTIONS", command=lambda: self._clear_links(node),
                    bg=PALETTE.bg_panel_alt, fg=PALETTE.text_primary, hover_bg=PALETTE.border_bright,
                    border_color=PALETTE.border_bright, height_px=30, font_size=8, min_width_px=160).pack(anchor="w", pady=(8, 0))

    def _clear_links(self, node: ChainNode):
        node.links.clear()
        self.dirty = True
        self._draw()
        self._render_inspector()

    def _delete_selected(self):
        node = self.selected
        if not node:
            return
        if not messagebox.askyesno("Delete Node", f"Delete {node.title}?"):
            return
        self.doc.nodes = [n for n in self.doc.nodes if n is not node]
        for n in self.doc.nodes:
            n.links = [l for l in n.links if l.get("target") != node.uid]
        self.selected = None
        self.dirty = True
        self._draw()
        self._show_empty_inspector()

    def _is_valid_event_picture_gfx(self, picture: str) -> bool:
        picture = normalise_gfx_name(picture)
        if not picture:
            return False
        if picture.startswith("GFX_stateforge_") and "event_picture" in picture:
            return True
        try:
            sprites = scan_gfx_sprites(self.game_root, self.mod_root)
        except Exception:
            return picture == SAFE_EVENT_PICTURE
        if not sprites:
            return picture == SAFE_EVENT_PICTURE
        sprite = sprites.get(picture)
        return bool(sprite and is_event_picture_name(picture, sprite))

    def _validate(self) -> list[str]:
        issues = []
        if not self.doc.nodes:
            issues.append("No nodes exist yet.")
        if not any(n.kind == "event" for n in self.doc.nodes):
            issues.append("No event node exists. Add at least one event before saving a chain.")
        for node in self.doc.nodes:
            if node.kind == "focus_hook":
                fid = node.data.get("focus_id", "").strip()
                if not fid:
                    issues.append("A focus hook has no focus selected.")
                elif fid in HOI4_PLACEHOLDER_VALUES or fid.lower().endswith("_here"):
                    issues.append(f"Focus hook has a placeholder focus ID '{fid}' — select a real focus ID.")
            if node.kind == "event":
                event_type = node.data.get("event_type", "country_event")
                if event_type not in EVENT_TYPES:
                    issues.append(f"Event node '{node.title}' has unknown event type '{event_type}'.")
                if not node.data.get("event_title", "").strip():
                    issues.append("An event has no title.")
                for ph in detect_placeholder_values(node.data.get("event_title", "") + " " + node.data.get("event_desc", "")):
                    issues.append(f"Event node '{node.title}' contains unfilled placeholder '{ph}'.")
                picture = node.data.get("event_picture", "").strip()
                if picture and not re.fullmatch(r"GFX_[A-Za-z0-9_.-]+", picture):
                    issues.append(f"Event node '{node.title}' has invalid picture GFX '{picture}'. Use a GFX_ sprite name or import an event photo.")
                elif picture and not self._is_valid_event_picture_gfx(picture):
                    issues.append(f"Event node '{node.title}' uses non-event GFX '{picture}'. Choose an event picture GFX or import an event photo.")
                timeout = str(node.data.get("event_timeout_days", "")).strip()
                if timeout:
                    try:
                        timeout_value = int(timeout)
                    except ValueError:
                        issues.append(f"Event node '{node.title}' has invalid timeout days '{timeout}'. Use a positive whole number.")
                    else:
                        if timeout_value < 1 or timeout_value > 3650:
                            issues.append(f"Event node '{node.title}' timeout must be between 1 and 3650 days.")
                trigger_mode = node.data.get("trigger_mode", "manual")
                if trigger_mode not in EVENT_TRIGGER_MODES:
                    issues.append(f"Event node '{node.title}' has unknown trigger mode '{trigger_mode}'.")
                if trigger_mode == "date":
                    trigger_date = str(node.data.get("trigger_date", "")).strip()
                    if not trigger_date or not validate_date(trigger_date):
                        issues.append(f"Event node '{node.title}' needs a valid trigger date like 1939.1.1.")
                    for key, label in [("mean_time_days", "mean time to happen days")]:
                        raw = str(node.data.get(key, "1")).strip()
                        try:
                            value = int(raw)
                        except ValueError:
                            issues.append(f"Event node '{node.title}' has invalid {label} '{raw}'. Use a whole number.")
                        else:
                            if value < 1 or value > 3650:
                                issues.append(f"Event node '{node.title}' {label} must be between 1 and 3650.")
            if node.kind == "action":
                idea = node.data.get("idea", "")
                if idea and idea in HOI4_PLACEHOLDER_VALUES:
                    issues.append(f"Action node '{node.title}' has an unfilled idea placeholder '{idea}' — enter a real idea ID.")
                action_type = node.data.get("action_type", "")
                if action_type not in ACTION_TYPES:
                    issues.append(f"Action node '{node.title}' has unknown action type '{action_type}'.")
                if action_type in {"conditional_white_peace", "every_country_event"}:
                    for ph in detect_placeholder_values(" ".join(str(v) for v in node.data.values())):
                        issues.append(f"Action node '{node.title}' contains unfilled placeholder '{ph}'.")
            if node.kind == "trigger":
                trigger_type = node.data.get("trigger_type", "")
                if trigger_type not in TRIGGER_TYPES:
                    issues.append(f"Trigger node '{node.title}' has unknown trigger type '{trigger_type}'.")
                if trigger_type == "date_after":
                    raw = str(node.data.get("date", "")).strip()
                    if not raw or not validate_date(raw):
                        issues.append(f"Trigger node '{node.title}' needs a valid date like 1939.1.1.")
                if trigger_type == "controls_province":
                    raw = str(node.data.get("province", "")).strip()
                    if not raw.isdigit():
                        issues.append(f"Trigger node '{node.title}' province ID must be a whole number.")
            if node.kind == "decision":
                lookup = {n.uid: n for n in self.doc.nodes}
                for output in ("visible", "available"):
                    for link in [l for l in node.links if l.get("output") == output]:
                        target = lookup.get(link.get("target", ""))
                        if target and target.kind != "trigger":
                            issues.append(f"Decision node '{node.title}' output '{output}' must connect to a Trigger node.")
                for key, label in [("cost", "cost"), ("days_remove", "remove-after days")]:
                    raw = str(node.data.get(key, "")).strip()
                    if raw and not raw.isdigit():
                        issues.append(f"Decision node '{node.title}' has invalid {label} '{raw}'. Use a whole number.")
        return issues

    def _save(self):
        issues = self._validate()
        if issues:
            messagebox.showwarning("Fix Before Saving", "\n".join(f"• {i}" for i in issues))
            self._status("Cannot save yet: " + "; ".join(issues), error=True)
            return
        def work(progress):
            progress("Writing event and localisation files...", 0.2)
            written = write_chain_files(self.doc, self.mod_root)
            progress("Applying focus completion hooks...", 0.65)
            written.extend(apply_focus_hooks(self.doc, self.game_root, self.mod_root))
            progress("Done.", 1.0)
            return written
        holder = LoadingScreen.run_blocking(self, "Writing chain", work, hint="StateForge writes only into the mod folder and backs up existing mod files first.")
        if holder.cancelled:
            self._status("Save cancelled before completion.", error=True)
            return
        if holder.error:
            log_exception("Saving event/decision chain", holder.error, holder.traceback_text)
            self._status(f"Save failed: {type(holder.error).__name__}: {holder.error}", error=True)
            messagebox.showerror("Save Failed", f"{type(holder.error).__name__}: {holder.error}\n\nSee stateforge_error.log.")
            return
        paths = holder.result or []
        self.dirty = False
        self._status("Saved chain files:\n" + "\n".join(str(p) for p in paths))
        messagebox.showinfo("Saved", "Wrote:\n" + "\n".join(str(p) for p in paths))

    def _open_live_code(self):
        """Open a live editable Clausewitz code viewer for the current chain."""
        win = tk.Toplevel(self)
        win.configure(bg=PALETTE.bg_void)
        win.geometry("960x740")
        win.minsize(640, 480)
        try:
            apply_window_chrome(win, f"CLAUSEWITZ CODE EDITOR // {self.choice.tag}")
        except Exception:
            pass

        tk.Frame(win, bg=PALETTE.accent, height=3).pack(fill="x")

        top = tk.Frame(win, bg=PALETTE.bg_void, padx=16, pady=10)
        top.pack(fill="x")
        lbl_row = tk.Frame(top, bg=PALETTE.bg_void)
        lbl_row.pack(fill="x")
        tk.Label(lbl_row, text="CLAUSEWITZ SCRIPT EDITOR", bg=PALETTE.bg_void, fg=PALETTE.text_primary,
                 font=font(13, "bold")).pack(side="left")
        conflict_lbl = tk.Label(lbl_row, text="", bg=PALETTE.bg_void, fg=PALETTE.accent_warn,
                                font=font(9, "bold"))
        conflict_lbl.pack(side="right")

        btn_row = tk.Frame(win, bg=PALETTE.bg_panel, padx=10, pady=6)
        btn_row.pack(fill="x")
        tab_var = tk.StringVar(value="events")
        auto_code: list[str] = [""]
        manual_edited: list[bool] = [False]

        import re as _re

        def _line_col(full: str, idx: int) -> str:
            before = full[:idx]
            line = before.count("\n") + 1
            col = len(before) - (before.rfind("\n") + 1)
            return f"{line}.{col}"

        def apply_highlights():
            for tag in ("comment", "key", "string", "number", "brace", "tag_val"):
                text.tag_remove(tag, "1.0", "end")
            content = text.get("1.0", "end")
            for m in _re.finditer(r"#.*", content):
                s, e = _line_col(content, m.start()), _line_col(content, m.end())
                text.tag_add("comment", s, e)
            for m in _re.finditer(r"\b([A-Za-z_][A-Za-z0-9_]*)\s*=", content):
                s, e = _line_col(content, m.start(1)), _line_col(content, m.end(1))
                text.tag_add("key", s, e)
            for m in _re.finditer(r'"[^"]*"', content):
                s, e = _line_col(content, m.start()), _line_col(content, m.end())
                text.tag_add("string", s, e)
            for m in _re.finditer(r"\b\d+\.?\d*\b", content):
                s, e = _line_col(content, m.start()), _line_col(content, m.end())
                text.tag_add("number", s, e)
            for m in _re.finditer(r"[{}]", content):
                s, e = _line_col(content, m.start()), _line_col(content, m.end())
                text.tag_add("brace", s, e)
            for m in _re.finditer(r"\b([A-Z]{2,4})\b", content):
                s, e = _line_col(content, m.start()), _line_col(content, m.end())
                text.tag_add("tag_val", s, e)

        def on_text_change(_e=None):
            if not manual_edited[0]:
                if text.get("1.0", "end-1c") != auto_code[0]:
                    manual_edited[0] = True
                    conflict_lbl.config(text="⚠ MANUAL EDITS — nodes and code may conflict")
            apply_highlights()

        def show_tab(tab):
            tab_var.set(tab)
            manual_edited[0] = False
            conflict_lbl.config(text="")
            refresh()

        for tab_name, tab_key in [("Events", "events"), ("Decisions", "decisions"), ("Category", "category")]:
            FancyButton(btn_row, text=tab_name, command=lambda k=tab_key: show_tab(k),
                        bg=PALETTE.bg_panel_alt, fg=PALETTE.text_primary, hover_bg=PALETTE.border_bright,
                        border_color=PALETTE.border_bright, height_px=30, font_size=9, min_width_px=100
                        ).pack(side="left", padx=(0, 6))
        FancyButton(btn_row, text="↻ REFRESH", command=lambda: show_tab(tab_var.get()),
                    bg="#26391f", fg=PALETTE.accent_good_bright, hover_bg="#314b29",
                    border_color=PALETTE.accent_good, height_px=30, font_size=9, min_width_px=100
                    ).pack(side="left", padx=(8, 0))
        FancyButton(btn_row, text="WRITE / SAVE FILE", command=lambda: _write_raw(),
                    bg=PALETTE.bg_panel_alt, fg=PALETTE.text_primary, hover_bg=PALETTE.border_bright,
                    border_color=PALETTE.border_bright, height_px=30, font_size=9, min_width_px=148
                    ).pack(side="right")
        FancyButton(btn_row, text="⟵ APPLY FROM CODE", command=lambda: _apply_from_code(),
                    bg="#2f2618", fg=PALETTE.accent_warn, hover_bg="#4a3d24",
                    border_color=PALETTE.accent_warn, height_px=30, font_size=9, min_width_px=168
                    ).pack(side="right", padx=(0, 6))

        wrap = tk.Frame(win, bg=PALETTE.border)
        wrap.pack(fill="both", expand=True, padx=10, pady=(4, 10))
        wrap.grid_rowconfigure(0, weight=1)
        wrap.grid_columnconfigure(0, weight=1)
        text = tk.Text(wrap, bg="#211d14", fg="#efe6c9", insertbackground=PALETTE.accent,
                       relief="flat", borderwidth=0, highlightthickness=0,
                       font=font(10, mono=True), wrap="none", undo=True)
        vscroll = ttk.Scrollbar(wrap, orient="vertical", command=text.yview,
                                style="StateForge.Vertical.TScrollbar")
        hscroll = ttk.Scrollbar(wrap, orient="horizontal", command=text.xview,
                                style="StateForge.Horizontal.TScrollbar")
        text.configure(yscrollcommand=vscroll.set, xscrollcommand=hscroll.set)
        text.grid(row=0, column=0, sticky="nsew", padx=1, pady=1)
        vscroll.grid(row=0, column=1, sticky="ns")
        hscroll.grid(row=1, column=0, sticky="ew")

        text.tag_configure("comment", foreground="#7fa05a")
        text.tag_configure("key",     foreground="#d8c7a7")
        text.tag_configure("string",  foreground="#aeb878")
        text.tag_configure("number",  foreground="#d0aa58")
        text.tag_configure("brace",   foreground="#d0aa58")
        text.tag_configure("tag_val", foreground="#b35a3c")

        text.bind("<KeyRelease>", on_text_change)
        text.bind("<ButtonRelease-1>", lambda _e: apply_highlights())

        def refresh():
            try:
                tab = tab_var.get()
                if tab == "events":
                    code = build_events_text(self.doc)
                elif tab == "decisions":
                    code = build_decisions_text(self.doc)
                else:
                    code = build_decision_category_text(self.doc)
                auto_code[0] = code
                text.delete("1.0", "end")
                text.insert("1.0", code)
                apply_highlights()
            except Exception as exc:
                text.delete("1.0", "end")
                text.insert("1.0", f"# Error generating code:\n# {type(exc).__name__}: {exc}")

        def _apply_from_code():
            tab = tab_var.get()
            warn = (
                "⚠  APPLY FROM CODE will parse the typed script and add new nodes.\n\n"
                "• Events tab → imports country_event blocks as new Event nodes.\n"
                "• Decisions tab → imports decision blocks as new Decision nodes.\n\n"
                "Existing nodes are NOT cleared. Manual code and visual nodes\n"
                "may CONFLICT if you also use the main WRITE/SAVE button.\n\n"
                "Continue?"
            )
            if not messagebox.askyesno("Apply From Code", warn, parent=win):
                return
            code = text.get("1.0", "end-1c")
            if tab == "events":
                new_nodes = []
                x_base = 320 + len(self.doc.nodes) * 40
                for event_type in EVENT_TYPES:
                    for block in _extract_blocks(code, event_type):
                        eid = _first(r"\bid\s*=\s*(\S+)", block, "")
                        title_key = _first(r"\btitle\s*=\s*(\S+)", block, "")
                        receiver = _first(r"\btag\s*=\s*(\S+)", block, self.doc.tag)
                        uid = self._new_uid("event")
                        n = ChainNode(uid, "event", title_key or eid or "Imported Event",
                                      x_base, 200 + len(new_nodes) * 140, {
                                          "event_type": event_type,
                                          "receiver": receiver.upper(),
                                          "event_title": title_key or eid,
                                          "event_desc": "",
                                          "options": [],
                                      })
                        new_nodes.append(n)
                if not new_nodes:
                    messagebox.showinfo("No Events Found",
                                        "No country_event or news_event blocks were found in the code.", parent=win)
                    return
                self.doc.nodes.extend(new_nodes)
                self.dirty = True
                self._draw()
                manual_edited[0] = False
                conflict_lbl.config(text="")
                self._status(f"Imported {len(new_nodes)} event node(s) from code — check and adjust.")
                messagebox.showinfo("Import Done",
                                    f"Imported {len(new_nodes)} event node(s).\n"
                                    "Adjust receiver/options/links in the inspector.", parent=win)
            elif tab == "decisions":
                new_nodes = []
                x_base = 320 + len(self.doc.nodes) * 40
                for m in _re.finditer(r"(\w+)\s*=\s*\{", code):
                    brace = code.find("{", m.start())
                    cat_block, _ = _matching_brace_block(code, brace)
                    if not ("complete_effect" in cat_block or "available" in cat_block):
                        continue
                    for dm in _re.finditer(r"(\w+)\s*=\s*\{", cat_block):
                        b2 = cat_block.find("{", dm.start())
                        dblock, _ = _matching_brace_block(cat_block, b2)
                        if "complete_effect" in dblock or "available" in dblock:
                            did = dm.group(1)
                            uid = self._new_uid("decision")
                            dn = ChainNode(uid, "decision", did,
                                           x_base, 400 + len(new_nodes) * 130, {
                                               "decision_id": did,
                                               "title": did,
                                               "desc": "",
                                           })
                            new_nodes.append(dn)
                if not new_nodes:
                    messagebox.showinfo("No Decisions Found",
                                        "No decision blocks were found in the code.", parent=win)
                    return
                self.doc.nodes.extend(new_nodes)
                self.dirty = True
                self._draw()
                manual_edited[0] = False
                conflict_lbl.config(text="")
                self._status(f"Imported {len(new_nodes)} decision node(s) from code.")
                messagebox.showinfo("Import Done",
                                    f"Imported {len(new_nodes)} decision node(s).\n"
                                    "Wire up triggers/actions in the inspector.", parent=win)
            else:
                messagebox.showinfo("Category Tab",
                                    "The category file is auto-generated and cannot be imported as nodes.",
                                    parent=win)

        def _write_raw():
            tab = tab_var.get()
            code = text.get("1.0", "end-1c")
            if not code.strip():
                messagebox.showwarning("Empty", "Nothing to write — editor is empty.", parent=win)
                return
            warn = (
                "WRITE / SAVE FILE writes the current editor text DIRECTLY to the mod folder,\n"
                "after running brace/placeholder/known-command validation.\n\n"
                "A timestamped backup of any existing file is created first.\n\n"
                "⚠  If you later click WRITE/SAVE on the main editor, the auto-generated\n"
                "code will OVERWRITE this manual save!\n\n"
                "Continue?"
            )
            if not messagebox.askyesno("Write Raw Code", warn, parent=win):
                return
            try:
                if tab == "events":
                    path = self.mod_root / EVENTS_REL / f"{self.doc.tag.lower()}_events.txt"
                    issues = [i for i in EventValidator(self.doc.namespace).validate(code, str(path)) if i.is_error]
                elif tab == "decisions":
                    path = self.mod_root / DECISIONS_REL / f"{self.doc.tag.lower()}_decisions.txt"
                    issues = [i for i in DecisionValidator().validate(code, str(path)) if i.is_error]
                else:
                    path = self.mod_root / DECISION_CATEGORIES_REL / f"{self.doc.tag.lower()}_decisions.txt"
                    issues = [] if ensure_balanced(code) and not detect_placeholder_values(code) else [ValueError("Category code has mismatched braces or placeholders.")]
                if issues:
                    messagebox.showerror("Validation Failed", "\n".join(str(i) for i in issues[:8]), parent=win)
                    return
                _backup_file(path, self.mod_root)
                _write_text(path, code)
                manual_edited[0] = False
                conflict_lbl.config(text="")
                messagebox.showinfo("Saved", f"Wrote:\n{path}", parent=win)
            except Exception as exc:
                messagebox.showerror("Save Failed", f"{type(exc).__name__}: {exc}", parent=win)

        refresh()
        bring_to_front(win)

    def _disable_vanilla_dialog(self):
        warning = (
            "This creates EMPTY MOD OVERRIDES for likely vanilla/DLC files that mention this country.\n\n"
            "It does NOT edit your HOI4 game folder.\n\n"
            "This can still disable a lot of content in your mod, so use it like a chainsaw with a seatbelt. Continue?"
        )
        if not messagebox.askyesno("Disable Vanilla/DLC Content", warning):
            return
        include_events = messagebox.askyesno("Also Disable Event Files?", "Disable likely vanilla/DLC event files too?\n\nNo = decisions only, safer.\nYes = decisions + events, stronger but riskier.")
        def work(progress):
            progress("Creating safe mod override stubs...", 0.2)
            paths = write_disable_overrides(self.game_root, self.mod_root, self.doc.tag, include_events=include_events)
            progress("Done.", 1.0)
            return paths
        holder = LoadingScreen.run_blocking(self, "Disabling vanilla content", work, hint="StateForge creates override files in your mod only. Press Cancel to stop before the next file.")
        if holder.cancelled:
            self._status("Disable operation cancelled.", error=True)
            return
        if holder.error:
            log_exception("Disabling vanilla/DLC content", holder.error, holder.traceback_text)
            messagebox.showerror("Disable Failed", f"{type(holder.error).__name__}: {holder.error}")
            return
        paths = holder.result or []
        self._status(f"Created {len(paths)} vanilla/DLC override stub(s).")
        messagebox.showinfo("Overrides Created", f"Created {len(paths)} override file(s) in the mod folder.")


def open_event_decision_launcher(parent, game_folder: str, mod_folder: str, summaries: list[StateSummary], preselect_tag: str | None = None):
    return EventDecisionLauncher(parent, game_folder, mod_folder, summaries, preselect_tag=preselect_tag)
