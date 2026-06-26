"""StateForge focus tree editor.

This is a first-pass visual focus-tree tool that writes valid, simple HOI4
national focus trees into the MOD folder only. It does not try to perfectly
round-trip every possible vanilla focus-tree trick yet, but it gives a usable
builder for custom trees:

- Pick a country that owns at least one state.
- Create/open a custom mod focus tree.
- Add focuses visually on a HOI4-style grey canvas.
- Drag focuses to position them.
- Edit title, description, icon, duration, prerequisites, unlock conditions, and stacked effects.
- Save writes common/national_focus plus localisation.
"""

from __future__ import annotations

import re
import shutil
import datetime
import threading
import tkinter as tk
from tkinter import ttk, messagebox, filedialog, simpledialog

try:
    from PIL import Image, ImageTk
except Exception:  # Pillow should be installed, but the editor can still run text-only if it is missing.
    Image = None
    ImageTk = None
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable

from map_data import StateSummary
from country_info import load_country_info
from loading_screen import LoadingScreen
from clausewitz_text import (
    find_nested_block, find_block, insert_into_block, ensure_balanced,
    is_backup_file, safe_backup_file, quarantine_live_backups,
    FocusValidator, detect_placeholder_values,
    HOI4_INVALID_EFFECTS, HOI4_PLACEHOLDER_VALUES, validate_date,
)
from mod_guard import guard_path
from start_date_manager import load_start_date_choices
from ui_theme import (
    PALETTE, font, FancyButton, SectionHeader, apply_window_chrome, bring_to_front,
    style_stateforge_ttk, dark_entry, dark_listbox, log_exception, asset_path, HelpBox, add_tooltip,
)
from gfx_index import (
    scan_gfx_sprites,
    scan_focus_icon_assets as _scan_valid_focus_icon_assets,
    scan_idea_icon_assets as _scan_valid_idea_icon_assets,
    load_gfx_photo,
    normalise_focus_icon as _shared_normalise_focus_icon,
    normalise_gfx_name as _shared_normalise_gfx_name,
)


NATIONAL_FOCUS_REL = "common/national_focus"
LOCALISATION_REL = "localisation/english/stateforge_focus_trees_l_english.yml"
SAFE_FOCUS_ICON = "GFX_goal_generic_construct_civilian"
SAFE_IDEA_ICON = "GFX_idea_generic_political_advisor_europe_1"
FOCUS_W = 136
FOCUS_H = 116
FOCUS_ICON_W = 96
FOCUS_ICON_H = 74
GRID_X = 170
GRID_Y = 132
CANVAS_PAD = 900
TREE_ORIGIN_X = 360
TREE_ORIGIN_Y = 260
TREE_PANEL_PAD_X = 420
TREE_PANEL_PAD_Y = 330
HOI4_TREE_BG = "#12130d"
HOI4_TREE_PANEL = "#1a1a12"
HOI4_TREE_PANEL_ALT = "#222116"
HOI4_SLOT_FILL = "#18180f"
HOI4_SLOT_OUTLINE = "#373421"
HOI4_SLOT_MAJOR = "#5d5132"
HOI4_NODE_SHADOW = "#080807"
HOI4_NODE_FRAME = "#7d7049"
HOI4_NODE_FRAME_DARK = "#2f2b1c"
HOI4_NODE_LOCKED = "#242317"
HOI4_NODE_READY = "#343a25"
HOI4_NODE_SELECTED = "#6e5a2d"
HOI4_NODE_BAD = "#813c2f"
MAX_FOCUS_EFFECTS = 6
MAX_FOCUS_AVAILABLE_CONDITIONS = 5


FOCUS_AVAILABLE_TYPES = [
    "has_war",
    "has_war_with",
    "not_at_war",
    "date_after",
    "has_country_flag",
    "has_global_flag",
    "controls_state",
    "owns_state",
    "custom_trigger_text",
]

FOCUS_AVAILABLE_HELP = {
    "has_war": "Focus can be taken only while the country is at war.",
    "has_war_with": "Focus can be taken only while at war with the selected tag.",
    "not_at_war": "Focus can be taken only while the country is at peace.",
    "date_after": "Focus unlocks after the campaign date passes YYYY.M.D.",
    "has_country_flag": "Focus unlocks after this country flag exists.",
    "has_global_flag": "Focus unlocks after this global flag exists.",
    "controls_state": "Focus requires this country to control a state ID.",
    "owns_state": "Focus requires this country to own a state ID.",
    "custom_trigger_text": "Write raw HOI4 trigger lines inside available = { }.",
}


@dataclass
class FocusCondition:
    condition_type: str
    value: str


@dataclass
class FocusEffect:
    command: str
    value: str


@dataclass
class FocusNode:
    focus_id: str
    title: str
    description: str
    x: int = 0
    y: int = 0
    cost: int = 10
    icon: str = "GFX_goal_generic_construct_civilian"
    prerequisite: str = ""
    available: list[FocusCondition] = field(default_factory=list)
    effects: list[FocusEffect] = field(default_factory=list)


@dataclass
class CountryChoice:
    tag: str
    display_name: str
    state_count: int
    has_mod_tree: bool = False
    has_game_tree: bool = False


@dataclass
class FocusTreeDocument:
    tag: str
    tree_id: str
    file_path: Path
    nodes: list[FocusNode] = field(default_factory=list)
    source_note: str = ""


@dataclass
class NationalSpiritEffect:
    modifier: str
    value: str


@dataclass
class LeaderPreview:
    name: str = "Unknown leader"
    portrait_gfx: str = ""
    portrait_path: Path | None = None



EFFECT_CATALOG: list[tuple[str, str, str]] = [
    # -- Resources / Power --
    ("Political Power",          "add_political_power",           "50"),
    ("Command Power",            "add_command_power",             "25"),
    ("Stability",                "add_stability",                 "0.05"),
    ("War Support",              "add_war_support",               "0.05"),
    ("Manpower",                 "add_manpower",                  "5000"),
    ("Army XP",                  "army_experience",               "10"),
    ("Navy XP",                  "navy_experience",               "10"),
    ("Air XP",                   "air_experience",                "10"),
    # -- Research --
    ("Research Slot",            "add_research_slot",             "1"),
    ("Tech Bonus",               "add_tech_bonus",                "{ name = sf_bonus bonus = 0.5 uses = 1 category = infantry_weapons }"),
    # -- Buildings --
    ("Civilian Factory (State)", "add_extra_state_shared_building_slots", "1"),
    ("Military Factory",         "add_building_construction",     "{ type = arms_factory level = 1 instant_build = yes }"),
    ("Naval Base",               "add_building_construction",     "{ type = naval_base level = 1 province = 0 instant_build = yes }"),
    ("Infrastructure",           "add_building_construction",     "{ type = infrastructure level = 1 instant_build = yes }"),
    ("Airbase",                  "add_building_construction",     "{ type = air_base level = 1 instant_build = yes }"),
    # -- Ideas / Spirits --
    ("Add Idea",                 "add_ideas",                     "idea_name_here"),
    ("Remove Idea",              "remove_ideas",                  "idea_name_here"),
    ("Timed Idea (days)",        "add_timed_idea",                "{ idea = idea_name_here days = 180 }"),
    # -- Events --
    ("Country Event",            "country_event",                 "{ id = event_id_here days = 1 }"),
    ("News Event",               "news_event",                    "{ id = news_event_id_here days = 1 }"),
    # -- War / Diplomacy --
    ("Create Wargoal",           "create_wargoal",                "{ type = annex_everything target = COUNTRY_TAG }"),
    ("Declare War",              "declare_war_on",                "{ target = COUNTRY_TAG type = annex_everything }"),
    ("White Peace",              "white_peace",                   "COUNTRY_TAG"),
    ("Annex Country",            "annex_country",                 "{ target = COUNTRY_TAG transfer_troops = yes }"),
    ("Puppet Country",           "puppet",                        "COUNTRY_TAG"),
    ("Release Puppet",           "release",                       "COUNTRY_TAG"),
    ("Add State Claim",          "add_state_claim",               "STATE_ID"),
    ("Transfer State",           "transfer_state",                "{ state = STATE_ID to = COUNTRY_TAG }"),
    # -- Faction --
    ("Create Faction",           "create_faction",                "\"Faction Name\""),
    ("Add to Faction",           "add_to_faction",                "COUNTRY_TAG"),
    ("Leave Faction",            "leave_faction",                 "COUNTRY_TAG"),
    # -- Politics --
    ("Set Ruling Party",         "set_ruling_party",              "fascism"),
    ("Add Popularity",           "add_popularity",                "{ ideology = fascism popularity = 0.1 }"),
    ("Set Country Flag",         "set_country_flag",              "flag_name_here"),
    ("Clear Country Flag",       "clr_country_flag",              "flag_name_here"),
    # -- Military --
    ("Add Equipment",            "add_equipment_to_stockpile",    "{ type = infantry_equipment_1 amount = 1000 }"),
    ("Division Template",        "load_oob",                      "\"OOB_file_here\""),
    # -- Leaders --
    ("Add Leader Trait",         "add_country_leader_trait",      "trait_name_here"),
    # -- Rules & Misc --
    ("Set Rule",                 "set_rule",                      "{ can_create_factions = yes }"),
    ("Unlock Decision",          "unlock_decision_tooltip",       "decision_id_here"),
    ("Custom Effect",            "custom_effect_tooltip",         "\"Custom tooltip text here\""),
]

# Human-readable help text for each effect, shown in the inspector panel
EFFECT_HELP: dict[str, str] = {
    "add_political_power":           "Adds PP to the focus country. Negative values remove it.",
    "add_command_power":             "Adds Command Power to field marshals and generals.",
    "add_stability":                 "Changes national stability (0.05 = +5%, range 0–1).",
    "add_war_support":               "Changes war support (0.05 = +5%, range 0–1).",
    "add_manpower":                  "Adds manpower to the national pool (in units, not thousands).",
    "army_experience":               "Grants army doctrine research experience.",
    "navy_experience":               "Grants naval doctrine research experience.",
    "air_experience":                "Grants air doctrine research experience.",
    "add_research_slot":             "Adds a permanent research slot to the country.",
    "add_tech_bonus":                "Grants a one-time research speed bonus for a tech category.",
    "add_extra_state_shared_building_slots": "Adds shared building slots to a state.",
    "add_building_construction":     "Instantly constructs a building (set province = 0 for state capital).",
    "add_ideas":                     "Adds a national spirit or idea by ID. Must exist in ideas/ files.",
    "remove_ideas":                  "Removes a national spirit or idea by ID.",
    "add_timed_idea":                "Adds a temporary national spirit that expires after N days.",
    "country_event":                 "Fires a country event after an optional delay in days.",
    "news_event":                    "Fires a news event visible to all major countries.",
    "create_wargoal":                "Creates a war justification against a target (visible in diplomacy).",
    "declare_war_on":                "Immediately declares war using a war goal type.",
    "white_peace":                   "Signs a white peace — ends the war with no territorial changes.",
    "annex_country":                 "Annexes a country, absorbing all its land.",
    "puppet":                        "Makes a country your puppet. Use COUNTRY_TAG as the value.",
    "release":                       "Releases a country as independent (or use set_autonomy for puppet).",
    "add_state_claim":               "Gives the country a territorial claim on a state ID.",
    "transfer_state":                "Transfers state ownership from one country to another.",
    "create_faction":                "Creates a new faction led by the focus country.",
    "add_to_faction":                "Adds a country to the focus country's faction.",
    "leave_faction":                 "Forces a country to leave their current faction.",
    "set_ruling_party":              "Immediately changes the country's ruling ideology.",
    "add_popularity":                "Adjusts ideology popularity (0.1 = +10% for one ideology).",
    "set_country_flag":              "Sets a hidden scripted flag for use in triggers.",
    "clr_country_flag":              "Clears a previously set scripted flag.",
    "add_equipment_to_stockpile":    "Adds equipment directly to a country's stockpile.",
    "load_oob":                      "Loads an order of battle file (spawns divisions). File in history/units/.",
    "add_country_leader_trait":      "Adds a trait to the current country leader.",
    "set_rule":                      "Changes a country rule (e.g. can_create_factions, can_declare_war_goal).",
    "unlock_decision_tooltip":       "Shows a tooltip in the focus tree that a decision will be unlocked.",
    "custom_effect_tooltip":         "Adds a tooltip to the focus tree without any actual scripted effect.",
}

FALLBACK_ICONS = [
    "GFX_goal_generic_construct_civilian",
    "GFX_goal_generic_construct_military",
    "GFX_goal_generic_army_doctrines",
    "GFX_goal_generic_air_doctrine",
    "GFX_goal_generic_navy_doctrine",
    "GFX_goal_generic_political_pressure",
    "GFX_goal_generic_diplomacy",
    "GFX_goal_generic_major_war",
    "GFX_goal_generic_wolf_pack",
    "GFX_goal_generic_production",
    "GFX_goal_generic_scientific_exchange",
    "GFX_goal_generic_intelligence_exchange",
    "GFX_goal_generic_national_unity",
    "GFX_goal_generic_position_armies",
    "GFX_goal_generic_territory_or_war",
    "GFX_goal_generic_allies_build_infantry",
]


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


def _tag_ok(tag: str) -> bool:
    return bool(re.fullmatch(r"[A-Z0-9_]{2,4}", tag.strip().upper()))


def _normalise_focus_icon(icon: str) -> str:
    """HOI4 focus entries should use the base sprite name, not the _shine sprite.

    Interface .gfx files often define both ``GFX_goal_x`` and
    ``GFX_goal_x_shine``. If the editor writes the shine sprite as the focus
    icon, HOI4 then looks for ``*_shine_shine`` and throws missing shine
    warnings. Strip the suffix everywhere we accept/write icons.
    """
    return _shared_normalise_focus_icon(icon)


def _normalise_gfx_name(value: str, fallback: str) -> str:
    return _shared_normalise_gfx_name(value, fallback)


def _country_name_from_history(root: Path, tag: str) -> str | None:
    folder = root / "history/countries"
    if not folder.exists():
        return None
    try:
        files = sorted(p for p in folder.glob(f"{tag}*.txt") if not is_backup_file(p))
    except OSError:
        return None
    if not files:
        return None
    stem = files[0].stem
    if " - " in stem:
        return stem.split(" - ", 1)[1].replace("_", " ")
    return stem.replace(tag, "", 1).replace("_", " ").strip() or tag


def _country_name_from_loc(root: Path, tag: str) -> str | None:
    folder = root / "localisation/english"
    if not folder.exists():
        return None
    try:
        files = list(folder.glob("*.yml")) + list(folder.glob("*.yaml"))
    except OSError:
        return None
    patterns = [
        re.compile(rf"^\s*{re.escape(tag)}:\d+\s*\"([^\"]+)\"", re.MULTILINE),
        re.compile(rf"^\s*{re.escape(tag)}_(democratic|fascism|communism|neutrality):\d+\s*\"([^\"]+)\"", re.MULTILINE),
    ]
    for path in files:
        text = _read_text(path)
        for pattern in patterns:
            match = pattern.search(text)
            if match:
                return match.group(match.lastindex or 1)
    return None


def display_country_name(game_root: Path, mod_root: Path, tag: str) -> str:
    for root in (mod_root, game_root):
        name = _country_name_from_loc(root, tag)
        if name:
            return name
    for root in (mod_root, game_root):
        name = _country_name_from_history(root, tag)
        if name:
            return name
    return tag


COUNTRY_FOCUS_FILE_HINTS: dict[str, list[str]] = {
    # Vanilla HOI4 commonly stores France in france.txt. This prevents the
    # editor from treating ABDA/shared branch files as the French tree.
    "FRA": ["france.txt", "french_focus.txt"],
    "GER": ["germany.txt", "german_focus.txt"],
    "ENG": ["england.txt", "britain.txt", "uk.txt"],
    "SOV": ["soviet.txt", "soviet_union.txt", "russia.txt"],
    "USA": ["usa.txt", "united_states.txt"],
    "ITA": ["italy.txt"],
    "JAP": ["japan.txt"],
}


def _is_shared_branch_file(path: Path) -> bool:
    name = path.name.lower()
    return any(token in name for token in ("shared", "branch", "abdacom", "generic"))


def _preferred_focus_target(mod_root: Path, tag: str, game_files: list[Path]) -> Path:
    """Where a new/copy tree should be written in the mod folder.

    If the game already has a recognised file such as france.txt, copy/edit
    that same filename in the mod. Only fall back to the StateForge filename
    for countries with no existing tree at all.
    """
    tag = tag.upper()
    focus_dir = mod_root / NATIONAL_FOCUS_REL
    hints = COUNTRY_FOCUS_FILE_HINTS.get(tag, [])
    for wanted in hints:
        for game_file in game_files:
            if game_file.name.lower() == wanted.lower():
                return focus_dir / game_file.name
    if game_files:
        return focus_dir / game_files[0].name
    if hints:
        return focus_dir / hints[0]
    return focus_dir / f"{tag}_stateforge_focus_tree.txt"


def _focus_tree_blocks_with_spans(text: str) -> list[tuple[str, int, int]]:
    """Return actual focus_tree blocks only.

    The old scanner looked for ``tag = FRA`` anywhere in any focus file. That
    accidentally matched shared-branch helper files, so France could open a
    shared branch instead of its real country tree. This scanner only accepts
    real ``focus_tree = { ... }`` blocks.
    """
    blocks: list[tuple[str, int, int]] = []
    pattern = re.compile(r"\bfocus_tree\s*=\s*\{")
    pos = 0
    while True:
        match = pattern.search(text, pos)
        if not match:
            break
        brace = text.find("{", match.start())
        block, end = _matching_brace_block(text, brace)
        if block:
            blocks.append((block, match.start(), end))
        pos = max(end + 1, match.end())
    return blocks


def _focus_tree_block_claims_tag(block: str, tag: str) -> bool:
    """True when a focus_tree block is actually assigned to this country tag."""
    tag = tag.upper()
    country_blocks = _extract_blocks(block, "country")
    if not country_blocks:
        return False
    return any(re.search(rf"\btag\s*=\s*{re.escape(tag)}\b", country_block, re.IGNORECASE)
               for country_block in country_blocks)


def _focus_file_rank(path: Path, tag: str, text: str) -> tuple[int, str]:
    """Lower rank wins. Prefer obvious country tree filenames/ids over generic files."""
    tag = tag.upper()
    tag_l = tag.lower()
    name_l = path.name.lower()
    tree_ids = [
        _first(r"\bid\s*=\s*([A-Za-z0-9_\.\-]+)", block, "")
        for block, _start, _end in _focus_tree_blocks_with_spans(text)
    ]
    score = 80

    # Exact known country filenames win first. For FRA this means france.txt
    # beats any ABDA/shared branch that merely mentions tag = FRA.
    for idx, wanted in enumerate(COUNTRY_FOCUS_FILE_HINTS.get(tag, [])):
        if name_l == wanted.lower():
            score = min(score, -200 + idx)

    if name_l.startswith(f"{tag_l}_") or name_l == f"{tag_l}.txt":
        score = min(score, -100)
    if f"{tag_l}_focus" in name_l or f"{tag_l}_stateforge" in name_l:
        score = min(score, -90)
    if tag == "FRA" and "france" in name_l:
        score = min(score, -80)
    if any((tid or "").lower() in {f"{tag_l}_focus", f"{tag_l}_stateforge_focus_tree", "french_focus"} for tid in tree_ids):
        score = min(score, -70)
    if _is_shared_branch_file(path):
        score += 500
    return score, name_l


def _find_focus_files(root: Path, tag: str) -> list[Path]:
    """Find real country focus-tree files for a tag.

    This deliberately ignores loose matches in shared-branch files. A shared
    branch can mention FRA, but it is not France's tree and should not be the
    file StateForge opens/saves when the user clicks France.
    """
    folder = root / NATIONAL_FOCUS_REL
    if not folder.exists():
        return []
    tag = tag.upper()
    ranked: list[tuple[tuple[int, str], Path]] = []
    try:
        for path in sorted(folder.glob("*.txt")):
            if is_backup_file(path):
                continue
            text = _read_text(path)
            if not text or "focus_tree" not in text:
                continue
            matching_blocks = [
                block for block, _start, _end in _focus_tree_blocks_with_spans(text)
                if _focus_tree_block_claims_tag(block, tag)
            ]
            if not matching_blocks:
                continue
            name_l = path.name.lower()
            exact_hint = any(name_l == wanted.lower() for wanted in COUNTRY_FOCUS_FILE_HINTS.get(tag, []))
            country_named = name_l.startswith(f"{tag.lower()}_") or name_l == f"{tag.lower()}.txt"
            if _is_shared_branch_file(path) and not exact_hint and not country_named:
                # Shared branches are valid HOI4 files, but they should not be
                # opened as the selected country's primary focus tree.
                continue
            ranked.append((_focus_file_rank(path, tag, text), path))
    except OSError:
        return []
    return [path for _rank, path in sorted(ranked, key=lambda item: item[0])]


def _first_state_id(value: str) -> str:
    m = re.search(r"\d+", value or "")
    return m.group(0) if m else "0"


def _duration_days_from_cost(cost: int) -> int:
    return max(0, int(cost) * 7)


def _cost_from_duration_days(days: str | int) -> int:
    try:
        value = int(str(days).strip())
    except (TypeError, ValueError):
        value = 70
    value = max(0, min(3650, value))
    if value == 0:
        return 0
    return max(1, round(value / 7))


def _parse_available_conditions(block: str) -> list[FocusCondition]:
    available = (_extract_blocks(block, "available") or [""])[0]
    if not available.strip():
        return []
    conditions: list[FocusCondition] = []
    has_not_war = bool(re.search(r"\bNOT\s*=\s*\{\s*has_war\s*=\s*yes\s*\}", available, re.IGNORECASE | re.DOTALL))
    if has_not_war:
        conditions.append(FocusCondition("not_at_war", "yes"))
    if not has_not_war and re.search(r"\bhas_war\s*=\s*yes\b", available, re.IGNORECASE):
        conditions.append(FocusCondition("has_war", "yes"))
    war_tag = _first(r"\bhas_war_with\s*=\s*([A-Z0-9_]{2,4})", available, "")
    if war_tag:
        conditions.append(FocusCondition("has_war_with", war_tag.upper()))
    date_value = _first(r"\bdate\s*(?:>|>=|=)\s*([0-9]{1,4}\.[0-9]{1,2}\.[0-9]{1,2})", available, "")
    if date_value:
        conditions.append(FocusCondition("date_after", date_value))
    country_flag = _first(r"\bhas_country_flag\s*=\s*([A-Za-z0-9_.\-]+)", available, "")
    if country_flag:
        conditions.append(FocusCondition("has_country_flag", country_flag))
    global_flag = _first(r"\bhas_global_flag\s*=\s*([A-Za-z0-9_.\-]+)", available, "")
    if global_flag:
        conditions.append(FocusCondition("has_global_flag", global_flag))
    controls_state = _first(r"\bcontrols_state\s*=\s*(\d+)", available, "")
    if controls_state:
        conditions.append(FocusCondition("controls_state", controls_state))
    owns_state = _first(r"\bowns_state\s*=\s*(\d+)", available, "")
    if owns_state:
        conditions.append(FocusCondition("owns_state", owns_state))
    if not conditions and available.strip():
        conditions.append(FocusCondition("custom_trigger_text", available.strip()))
    return conditions[:MAX_FOCUS_AVAILABLE_CONDITIONS]


def _focus_available_lines(node: FocusNode) -> list[str]:
    lines: list[str] = []
    for condition in node.available[:MAX_FOCUS_AVAILABLE_CONDITIONS]:
        kind = (condition.condition_type or "").strip()
        value = (condition.value or "").strip()
        if not kind or not value:
            continue
        if kind == "has_war":
            lines.append("\t\t\thas_war = yes")
        elif kind == "has_war_with":
            lines.append(f"\t\t\thas_war_with = {value.upper()}")
        elif kind == "not_at_war":
            lines.append("\t\t\tNOT = { has_war = yes }")
        elif kind == "date_after":
            lines.append(f"\t\t\tdate > {value}")
        elif kind == "has_country_flag":
            lines.append(f"\t\t\thas_country_flag = {value}")
        elif kind == "has_global_flag":
            lines.append(f"\t\t\thas_global_flag = {value}")
        elif kind == "controls_state":
            lines.append(f"\t\t\tcontrols_state = {_first_state_id(value)}")
        elif kind == "owns_state":
            lines.append(f"\t\t\towns_state = {_first_state_id(value)}")
        else:
            for raw_line in value.splitlines():
                if raw_line.strip():
                    lines.append(f"\t\t\t{raw_line.strip()}")
    return lines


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
    match = re.search(pattern, text, re.IGNORECASE | re.MULTILINE)
    if not match:
        return default
    return match.group(1).strip().strip('"')


def _loc_entries_for_tree(game_root: Path, mod_root: Path) -> dict[str, str]:
    key = _root_key(game_root, mod_root)
    if key in _LOC_CACHE:
        return _LOC_CACHE[key]

    entries: dict[str, str] = {}
    for root in (game_root, mod_root):
        loc_dir = root / "localisation/english"
        if not loc_dir.exists():
            continue
        try:
            files = list(loc_dir.glob("*.yml")) + list(loc_dir.glob("*.yaml"))
        except OSError:
            continue
        for path in files:
            text = _read_text(path)
            for key_name, value in re.findall(r"^\s*([A-Za-z0-9_\.\-]+):\d+\s*\"([^\"]*)\"", text, flags=re.MULTILINE):
                entries[key_name] = value
    _LOC_CACHE[key] = entries
    return entries


def parse_focus_file(path: Path, tag: str, game_root: Path, mod_root: Path) -> FocusTreeDocument:
    text = _read_text(path)
    loc = _loc_entries_for_tree(game_root, mod_root)
    tree_id = _first(r"\bid\s*=\s*([A-Za-z0-9_\.\-]+)", text, f"{tag}_focus")
    nodes: list[FocusNode] = []
    for block in _extract_blocks(text, "focus"):
        focus_id = _first(r"\bid\s*=\s*([A-Za-z0-9_\.\-]+)", block, "")
        if not focus_id:
            continue
        icon = _normalise_focus_icon(_first(r"\bicon\s*=\s*([A-Za-z0-9_\.\-]+)", block, "GFX_goal_generic_construct_civilian"))
        x = int(float(_first(r"\bx\s*=\s*([-+]?\d+(?:\.\d+)?)", block, "0") or "0"))
        y = int(float(_first(r"\by\s*=\s*([-+]?\d+(?:\.\d+)?)", block, "0") or "0"))
        cost = int(float(_first(r"\bcost\s*=\s*([-+]?\d+(?:\.\d+)?)", block, "10") or "10"))
        prereq_block = _extract_blocks(block, "prerequisite")
        prereq = ""
        if prereq_block:
            prereq = _first(r"\bfocus\s*=\s*([A-Za-z0-9_\.\-]+)", prereq_block[0], "")
        available = _parse_available_conditions(block)
        effects: list[FocusEffect] = []
        rewards = _extract_blocks(block, "completion_reward")
        if rewards:
            for line in rewards[0].splitlines():
                clean = line.strip()
                if not clean or clean.startswith("#") or "=" not in clean:
                    continue
                command, value = clean.split("=", 1)
                command = command.strip()
                value = value.strip()
                if command and len(effects) < 3:
                    effects.append(FocusEffect(command, value))
        nodes.append(FocusNode(
            focus_id=focus_id,
            title=loc.get(focus_id, focus_id),
            description=loc.get(f"{focus_id}_desc", ""),
            x=x, y=y, cost=cost, icon=icon, prerequisite=prereq, available=available, effects=effects,
        ))
    return FocusTreeDocument(tag=tag, tree_id=tree_id, file_path=path, nodes=nodes, source_note="Loaded existing focus tree file")


def build_focus_text(doc: FocusTreeDocument) -> str:
    lines = [
        f"# Generated by StateForge. Safe to edit, but re-saving in StateForge may rewrite layout formatting.",
        "focus_tree = {",
        f"\tid = {doc.tree_id}",
        "\tcountry = {",
        "\t\tfactor = 0",
        "\t\tmodifier = {",
        "\t\t\tadd = 10",
        f"\t\t\ttag = {doc.tag}",
        "\t\t}",
        "\t}",
        "\tdefault = no",
        "",
    ]
    for node in sorted(doc.nodes, key=lambda n: (n.y, n.x, n.focus_id)):
        lines.extend([
            "\tfocus = {",
            f"\t\tid = {node.focus_id}",
            f"\t\ticon = {_normalise_focus_icon(node.icon)}",
            f"\t\tx = {int(node.x)}",
            f"\t\ty = {int(node.y)}",
            f"\t\tcost = {int(node.cost)}",
        ])
        if node.prerequisite.strip():
            lines.extend([
                "\t\tprerequisite = {",
                f"\t\t\tfocus = {node.prerequisite.strip()}",
                "\t\t}",
            ])
        available_lines = _focus_available_lines(node)
        if available_lines:
            lines.append("\t\tavailable = {")
            lines.extend(available_lines)
            lines.append("\t\t}")
        # Only emit completion_reward when there is at least one valid
        # effect line. An empty `completion_reward = { }` block is not
        # invalid syntax to the parser, but HOI4 logs an "empty block"
        # warning for it and it is never something a real focus needs --
        # vanilla focuses with no reward simply omit the key entirely.
        reward_lines: list[str] = []
        for effect in node.effects[:MAX_FOCUS_EFFECTS]:
            cmd = effect.command.strip()
            val = effect.value.strip()
            if not cmd or not val:
                continue
            if cmd.endswith("="):
                reward_lines.append(f"\t\t\t{cmd} {val}")
            else:
                reward_lines.append(f"\t\t\t{cmd} = {val}")
        if reward_lines:
            lines.append("\t\tcompletion_reward = {")
            lines.extend(reward_lines)
            lines.append("\t\t}")
        lines.extend(["\t}", ""])
    lines.append("}")
    lines.append("")
    return "\n".join(lines)


def _escape_loc(value: str) -> str:
    return (value or "").replace('"', "'").replace("\n", "\\n")


def upsert_focus_localisation(path: Path, nodes: list[FocusNode]) -> Path:
    text = _read_text(path)
    if not text.strip():
        text = "l_english:\n"
    if "l_english:" not in text:
        text = "l_english:\n" + text
    active_keys = _stateforge_focus_localisation_keys(path, nodes)
    for node in nodes:
        entries = {
            node.focus_id: node.title or node.focus_id,
            f"{node.focus_id}_desc": node.description or "",
        }
        for key, value in entries.items():
            loc_line = f' {key}:0 "{_escape_loc(value)}"'
            pattern = re.compile(rf"^\s*{re.escape(key)}:\d+\s*\"[^\"]*\"\s*$", re.MULTILINE)
            if pattern.search(text):
                text = pattern.sub(loc_line, text)
            else:
                if not text.endswith("\n"):
                    text += "\n"
                text += loc_line + "\n"
    if active_keys:
        kept: list[str] = []
        for line in text.splitlines():
            m = re.match(r"\s*([A-Za-z0-9_.\-]+):(?:\d+)?\s*\"", line)
            if m and m.group(1) not in active_keys:
                continue
            kept.append(line)
        text = "\n".join(kept).rstrip() + "\n"
    return _write_text(path, text, bom=True)


def _stateforge_focus_localisation_keys(path: Path, nodes: list[FocusNode]) -> set[str]:
    keys = {node.focus_id for node in nodes if node.focus_id}
    try:
        mod_root = path.parents[2]
    except IndexError:
        mod_root = Path()
    focus_dir = mod_root / NATIONAL_FOCUS_REL
    if focus_dir.exists():
        try:
            files = sorted(p for p in focus_dir.glob("*.txt") if not is_backup_file(p))
        except OSError:
            files = []
        for focus_path in files:
            text = _read_text(focus_path)
            if not text.lstrip().startswith("# Generated by StateForge"):
                continue
            for block in _extract_blocks(text, "focus"):
                focus_id = _first(r"\bid\s*=\s*([A-Za-z0-9_.\-]+)", block, "")
                if focus_id:
                    keys.add(focus_id)
    return keys | {f"{key}_desc" for key in keys}


_ICON_SCAN_CACHE: dict[tuple[str, str], tuple[list[str], dict[str, Path]]] = {}
_SPRITE_NAME_CACHE: dict[tuple[str, str], set[str]] = {}
_LOC_CACHE: dict[tuple[str, str], dict[str, str]] = {}


def _root_key(game_root: Path, mod_root: Path) -> tuple[str, str]:
    return (str(game_root.resolve()) if game_root.exists() else str(game_root),
            str(mod_root.resolve()) if mod_root.exists() else str(mod_root))


def _normalise_texture_path(root: Path, raw: str) -> Path:
    value = (raw or "").strip().strip('"')
    value = value.replace("\\", "/")
    value = value.lstrip("/")
    return root / value


def _scan_gfx_sprite_names(game_root: Path, mod_root: Path) -> set[str]:
    key = _root_key(game_root, mod_root)
    if key in _SPRITE_NAME_CACHE:
        return _SPRITE_NAME_CACHE[key]
    names = set(scan_gfx_sprites(game_root, mod_root).keys())
    _SPRITE_NAME_CACHE[key] = names
    return names


def _focus_icon_has_shine(icon: str, game_root: Path, mod_root: Path) -> bool:
    icon = _normalise_focus_icon(icon)
    return f"{icon}_shine" in _scan_gfx_sprite_names(game_root, mod_root)


def _safe_focus_icon(icon: str, game_root: Path, mod_root: Path) -> str:
    icon = _normalise_focus_icon(icon)
    if _focus_icon_has_shine(icon, game_root, mod_root):
        return icon
    return SAFE_FOCUS_ICON


def _scan_gfx_icon_assets(
    game_root: Path,
    mod_root: Path,
    progress: Callable[[str, float | None], None] | None = None,
) -> tuple[list[str], dict[str, Path]]:
    """Return only focus-safe icons: base focus sprites with matching _shine sprites."""
    key = _root_key(game_root, mod_root)
    if key in _ICON_SCAN_CACHE:
        if progress:
            progress("Using cached GFX icon index...", 0.88)
        return _ICON_SCAN_CACHE[key]
    result = _scan_valid_focus_icon_assets(game_root, mod_root, progress=progress)
    _ICON_SCAN_CACHE[key] = result
    if progress:
        progress(f"Indexed {len(result[0])} focus icon references.", 0.9)
    return result


def scan_focus_icons(game_root: Path, mod_root: Path) -> list[str]:
    icons, _paths = _scan_gfx_icon_assets(game_root, mod_root)
    return icons


def scan_focus_icon_assets(
    game_root: Path,
    mod_root: Path,
    progress: Callable[[str, float | None], None] | None = None,
) -> tuple[list[str], dict[str, Path]]:
    return _scan_gfx_icon_assets(game_root, mod_root, progress=progress)


def scan_idea_icon_assets(
    game_root: Path,
    mod_root: Path,
    progress: Callable[[str, float | None], None] | None = None,
) -> tuple[list[str], dict[str, Path]]:
    return _scan_valid_idea_icon_assets(game_root, mod_root, progress=progress)


def _load_icon_photo(icon_name: str, icon_paths: dict[str, Path], size: tuple[int, int]) -> "ImageTk.PhotoImage | None":
    """Best-effort render for HOI4 icon textures.

    Pillow can read many PNG/TGA/DDS files. Some compressed DDS variants may
    fail on some installs; when that happens the editor falls back to text so
    opening the tree never breaks just because one icon cannot be decoded.
    """
    if Image is None or ImageTk is None:
        return None
    name = _normalise_focus_icon(icon_name)
    path = icon_paths.get(name)
    if not path or not path.exists():
        return None
    try:
        with Image.open(path) as im:
            im = im.convert("RGBA")
            im.thumbnail(size, Image.LANCZOS)
            canvas = Image.new("RGBA", size, (0, 0, 0, 0))
            x = (size[0] - im.width) // 2
            y = (size[1] - im.height) // 2
            canvas.alpha_composite(im, (x, y))
            return ImageTk.PhotoImage(canvas)
    except Exception:
        return load_gfx_photo(icon_name, icon_paths, size)


# ---------------------------------------------------------------------------
# Country dashboard helpers
# ---------------------------------------------------------------------------

IDEA_MODIFIER_CATALOG: list[tuple[str, str, str]] = [
    ("Political Power Gain", "political_power_gain", "0.1"),
    ("Stability", "stability_factor", "0.05"),
    ("War Support", "war_support_factor", "0.05"),
    ("Consumer Goods Factor", "consumer_goods_factor", "-0.02"),
    ("Factory Output", "industrial_capacity_factory", "0.05"),
    ("Dockyard Output", "industrial_capacity_dockyard", "0.05"),
    ("Construction Speed", "production_speed_buildings_factor", "0.05"),
    ("Research Speed", "research_speed_factor", "0.03"),
    ("Recruitable Population", "conscription_factor", "0.02"),
    ("Army Organization", "army_org_factor", "0.05"),
    ("Division Attack", "army_attack_factor", "0.05"),
    ("Division Defense", "army_defence_factor", "0.05"),
    ("Air Attack", "air_attack_factor", "0.05"),
    ("Naval Organization", "navy_org_factor", "0.05"),
    ("Command Power Gain", "command_power_gain", "0.05"),
]

_SPIRIT_IDEAS_REL = "common/ideas/zz_stateforge_country_spirits.txt"
_SPIRIT_LOC_REL = "localisation/english/stateforge_country_spirits_l_english.yml"
_FLAG_SIZES = {
    "": (82, 52),
    "medium": (41, 26),
    "small": (10, 7),
}
_COUNTRY_FOCUS_INDEX_CACHE: dict[tuple[str, str, str], dict[str, list[Path]]] = {}
_FLAG_PHOTO_CACHE: dict[tuple[str, int, int], object] = {}
_GENERIC_GFX_CACHE: dict[tuple[str, str], dict[str, Path]] = {}


def _replace_class_block(text: str, class_name: str, replacement: str, next_class: str) -> str:
    start = text.index(f"class {class_name}")
    end = text.index(f"class {next_class}", start)
    return text[:start] + replacement.rstrip() + "\n\n" + text[end:]


def _country_history_file(root: Path, tag: str) -> Path | None:
    folder = root / "history/countries"
    if not folder.exists():
        return None
    tag = tag.upper()
    try:
        files = sorted(p for p in folder.glob(f"{tag}*.txt") if not is_backup_file(p))
    except OSError:
        return None
    return files[0] if files else None


def _active_country_history_file(game_root: Path, mod_root: Path, tag: str) -> Path | None:
    return _country_history_file(mod_root, tag) or _country_history_file(game_root, tag)


def _ensure_mod_country_history(game_root: Path, mod_root: Path, tag: str) -> Path:
    existing = _country_history_file(mod_root, tag)
    if existing:
        return existing
    source = _country_history_file(game_root, tag)
    if source:
        target = mod_root / "history/countries" / source.name
        guard_path(target)  # hard-lock: copy vanilla history INTO the mod only
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
        return target
    target = mod_root / "history/countries" / f"{tag} - {tag}.txt"
    guard_path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(f"# Generated by StateForge\ncapital = 1\n", encoding="utf-8")
    return target


def _backup_file(path: Path, mod_root: Path | None = None) -> Path | None:
    # mod_root is passed explicitly by callers that have it. When None,
    # safe_backup_file uses _find_mod_root_from_path (walks upward) rather
    # than the old parents[2] guess, which was wrong for 2-level-deep paths.
    return safe_backup_file(path, mod_root, label="focus")


def _idea_tokens_from_text(text: str) -> list[str]:
    ideas: list[str] = []
    for match in re.finditer(r"\badd_ideas\s*=\s*\{([^}]*)\}", text, flags=re.IGNORECASE | re.DOTALL):
        for token in re.findall(r"[A-Za-z0-9_\.\-]+", match.group(1)):
            if token not in ideas:
                ideas.append(token)
    for match in re.finditer(r"\badd_ideas\s*=\s*([A-Za-z0-9_\.\-]+)", text, flags=re.IGNORECASE):
        token = match.group(1)
        if token not in ideas:
            ideas.append(token)
    for match in re.finditer(r"\badd_timed_idea\s*=\s*\{([^}]*)\}", text, flags=re.IGNORECASE | re.DOTALL):
        token = _first(r"\bidea\s*=\s*([A-Za-z0-9_\.\-]+)", match.group(1), "")
        if token and token not in ideas:
            ideas.append(token)
    return ideas


def _starting_ideas(game_root: Path, mod_root: Path, tag: str) -> list[str]:
    path = _active_country_history_file(game_root, mod_root, tag)
    if not path:
        return []
    return _idea_tokens_from_text(_read_text(path))


def _idea_name(idea_id: str, loc: dict[str, str]) -> str:
    return loc.get(idea_id, idea_id.replace("_", " ").title())


def _flag_file(game_root: Path, mod_root: Path, tag: str) -> Path | None:
    tag = tag.upper()
    rels = [
        f"gfx/flags/{tag}.tga", f"gfx/flags/{tag}.png", f"gfx/flags/{tag}.dds",
        f"gfx/flags/medium/{tag}.tga", f"gfx/flags/medium/{tag}.png", f"gfx/flags/medium/{tag}.dds",
        f"gfx/flags/small/{tag}.tga", f"gfx/flags/small/{tag}.png", f"gfx/flags/small/{tag}.dds",
    ]
    for root in (mod_root, game_root):
        for rel in rels:
            p = root / rel
            if p.exists():
                return p
    return None


def _load_image_photo(path: Path | None, size: tuple[int, int]) -> object | None:
    if Image is None or ImageTk is None or not path or not path.exists():
        return None
    key = (str(path), size[0], size[1])
    if key in _FLAG_PHOTO_CACHE:
        return _FLAG_PHOTO_CACHE[key]
    try:
        with Image.open(path) as im:
            im = im.convert("RGBA")
            im.thumbnail(size, Image.LANCZOS)
            canvas = Image.new("RGBA", size, (0, 0, 0, 0))
            x = (size[0] - im.width) // 2
            y = (size[1] - im.height) // 2
            canvas.alpha_composite(im, (x, y))
            photo = ImageTk.PhotoImage(canvas)
            _FLAG_PHOTO_CACHE[key] = photo
            return photo
    except Exception:
        return None


def _scan_all_gfx_assets(game_root: Path, mod_root: Path) -> dict[str, Path]:
    key = _root_key(game_root, mod_root)
    if key in _GENERIC_GFX_CACHE:
        return _GENERIC_GFX_CACHE[key]
    assets: dict[str, Path] = {}
    sprite_pattern = re.compile(r"\bspriteType\s*=\s*\{")
    name_pattern = re.compile(r"\bname\s*=\s*\"(GFX_[A-Za-z0-9_\.\-]+)\"")
    tex_pattern = re.compile(r"\btexturefile\s*=\s*\"([^\"]+)\"", re.IGNORECASE)
    for root in (game_root, mod_root):
        interface = root / "interface"
        if not interface.exists():
            continue
        try:
            files = sorted(interface.glob("*.gfx"))
        except OSError:
            continue
        for path in files:
            text = _read_text(path)
            pos = 0
            while True:
                m = sprite_pattern.search(text, pos)
                if not m:
                    break
                brace = text.find("{", m.start())
                block, end = _matching_brace_block(text, brace)
                pos = max(end + 1, m.end())
                name_m = name_pattern.search(block or "")
                tex_m = tex_pattern.search(block or "")
                if not name_m or not tex_m:
                    continue
                tex = _normalise_texture_path(root, tex_m.group(1))
                if tex.exists():
                    assets.setdefault(_normalise_focus_icon(name_m.group(1)), tex)
    _GENERIC_GFX_CACHE[key] = assets
    return assets


def _leader_preview(game_root: Path, mod_root: Path, tag: str) -> LeaderPreview:
    tag = tag.upper()
    names: list[str] = []
    gfx_names: list[str] = []
    roots = (mod_root, game_root)
    for root in roots:
        char_dir = root / "common/characters"
        if not char_dir.exists():
            continue
        try:
            files = (
                sorted(p for p in char_dir.glob(f"{tag}*.txt") if not is_backup_file(p))
                + sorted(p for p in char_dir.glob("*.txt") if not is_backup_file(p))
            )
        except OSError:
            continue
        seen: set[Path] = set()
        for path in files:
            if path in seen:
                continue
            seen.add(path)
            text = _read_text(path)
            if not text or (tag not in text and not path.name.upper().startswith(tag)):
                continue
            name = _first(r"\bname\s*=\s*\"([^\"]+)\"", text, "")
            if name and name not in names:
                names.append(name)
            for pattern in (r"\blarge\s*=\s*(GFX_[A-Za-z0-9_\.\-]+)",
                            r"\bportrait\s*=\s*(GFX_[A-Za-z0-9_\.\-]+)",
                            r"\bgfx\s*=\s*(GFX_[A-Za-z0-9_\.\-]+)"):
                gfx = _first(pattern, text, "")
                if gfx and gfx not in gfx_names:
                    gfx_names.append(gfx)
            if names and gfx_names:
                break
        if names or gfx_names:
            break
    # Direct portrait-file fallback before scanning all .gfx files.
    direct_candidates: list[Path] = []
    for root in roots:
        for sub in (f"gfx/leaders/{tag}", "gfx/leaders", "gfx/portraits"):
            folder = root / sub
            if folder.exists():
                try:
                    direct_candidates.extend([p for p in folder.rglob("*") if p.suffix.lower() in {".dds", ".tga", ".png", ".jpg", ".jpeg"} and tag.lower() in p.name.lower()])
                except OSError:
                    pass
    if direct_candidates:
        return LeaderPreview(names[0] if names else "Unknown leader", gfx_names[0] if gfx_names else "", direct_candidates[0])
    if gfx_names:
        assets = _scan_all_gfx_assets(game_root, mod_root)
        path = assets.get(_normalise_focus_icon(gfx_names[0]))
        return LeaderPreview(names[0] if names else "Unknown leader", gfx_names[0], path)
    return LeaderPreview(names[0] if names else "Unknown leader", "", None)


def _create_focus_index(root: Path, tags: set[str], progress: Callable[[str, float | None], None] | None = None) -> dict[str, list[Path]]:
    key = (str(root.resolve()) if root.exists() else str(root), ",".join(sorted(tags)), "focus-index-v2")
    if key in _COUNTRY_FOCUS_INDEX_CACHE:
        return _COUNTRY_FOCUS_INDEX_CACHE[key]
    result: dict[str, list[Path]] = {tag: [] for tag in tags}
    folder = root / NATIONAL_FOCUS_REL
    if not folder.exists():
        _COUNTRY_FOCUS_INDEX_CACHE[key] = result
        return result
    try:
        files = sorted(folder.glob("*.txt"))
    except OSError:
        _COUNTRY_FOCUS_INDEX_CACHE[key] = result
        return result
    total = max(1, len(files))
    for idx, path in enumerate(files, start=1):
        if progress and (idx == 1 or idx % 12 == 0 or idx == total):
            progress(f"Indexing focus files... {idx}/{total} ({path.name})", min(0.78, idx / total * 0.78))
        text = _read_text(path)
        if not text or "focus_tree" not in text:
            continue
        blocks = [block for block, _s, _e in _focus_tree_blocks_with_spans(text)]
        if not blocks:
            continue
        for tag in tags:
            if any(_focus_tree_block_claims_tag(block, tag) for block in blocks):
                name_l = path.name.lower()
                exact_hint = any(name_l == wanted.lower() for wanted in COUNTRY_FOCUS_FILE_HINTS.get(tag, []))
                country_named = name_l.startswith(f"{tag.lower()}_") or name_l == f"{tag.lower()}.txt" or (tag == "FRA" and "france" in name_l)
                if _is_shared_branch_file(path) and not exact_hint and not country_named:
                    continue
                result.setdefault(tag, []).append(path)
    for tag, paths in list(result.items()):
        result[tag] = sorted(paths, key=lambda p: _focus_file_rank(p, tag, _read_text(p)))
    _COUNTRY_FOCUS_INDEX_CACHE[key] = result
    return result


def _write_country_spirit(
    game_root: Path,
    mod_root: Path,
    tag: str,
    idea_id: str,
    name: str,
    description: str,
    icon: str,
    effects: list[NationalSpiritEffect],
    permanent: bool,
    days: int,
) -> tuple[Path, Path, Path]:
    tag = tag.upper()
    idea_id = re.sub(r"[^A-Za-z0-9_\.\-]", "_", idea_id.strip()) or f"{tag}_stateforge_spirit"
    icon = _normalise_gfx_name(icon, SAFE_IDEA_ICON)
    if not icon.startswith("GFX_idea_"):
        icon = SAFE_IDEA_ICON
    clean_effects = [e for e in effects[:5] if e.modifier.strip() and e.value.strip()]
    ideas_path = mod_root / _SPIRIT_IDEAS_REL
    loc_path = mod_root / _SPIRIT_LOC_REL
    history_path = _ensure_mod_country_history(game_root, mod_root, tag)

    existing = _read_text(ideas_path)
    block_lines = [
        f"\t\t{idea_id} = {{",
        f"\t\t\tpicture = {icon}",
        "\t\t\tallowed = { always = yes }",
        "\t\t\tmodifier = {",
    ]
    for effect in clean_effects:
        block_lines.append(f"\t\t\t\t{effect.modifier.strip()} = {effect.value.strip()}")
    block_lines.extend(["\t\t\t}", "\t\t}"])
    idea_block = "\n".join(block_lines)

    # Replacing an EXISTING idea with this id: still done with a direct
    # regex substitution since we're swapping out a whole self-contained
    # block we can already locate exactly by name.
    pattern = re.compile(rf"^\s*{re.escape(idea_id)}\s*=\s*\{{.*?^\s*\t\t\}}\s*$", re.MULTILINE | re.DOTALL)
    if pattern.search(existing):
        existing = pattern.sub(idea_block, existing, count=1)
    else:
        # Adding a NEW idea. This must land specifically inside
        # `ideas = { country = { ... } }`, not just before whatever
        # closing brace happens to be physically last in the file (the
        # old behavior, which silently dropped new spirits into
        # `political_advisor` or any other later block once a mod had
        # more than a bare `ideas { country { } }` skeleton).
        if not existing.strip():
            existing = "ideas = {\n\tcountry = {\n\t}\n}\n"

        country_span = find_nested_block(existing, ["ideas", "country"])
        if country_span is not None:
            existing = insert_into_block(existing, country_span, idea_block, indent="\t\t")
        else:
            # File exists but has no `ideas { country { } }` skeleton yet
            # (e.g. a mod's ideas.txt that only defines other categories).
            # Add the country block as a new top-level entry inside `ideas`.
            ideas_span = find_block(existing, "ideas")
            country_block = "\tcountry = {\n" + idea_block + "\n\t}"
            if ideas_span is not None:
                existing = insert_into_block(existing, ideas_span, country_block, indent="\t")
            else:
                existing = existing.rstrip("\n") + "\n\nideas = {\n" + country_block + "\n}\n"

    if not ensure_balanced(existing):
        raise ValueError(
            f"Refusing to save {ideas_path.name}: the edit would leave mismatched "
            f"braces. The file was left untouched -- please check it manually."
        )
    _backup_file(ideas_path, mod_root)
    _write_text(ideas_path, existing)

    loc_text = _read_text(loc_path)
    if not loc_text.strip():
        loc_text = "l_english:\n"
    if "l_english:" not in loc_text:
        loc_text = "l_english:\n" + loc_text
    for key, value in {idea_id: name, f"{idea_id}_desc": description}.items():
        line = f' {key}:0 "{_escape_loc(value)}"'
        loc_pat = re.compile(rf"^\s*{re.escape(key)}:\d+\s*\"[^\"]*\"\s*$", re.MULTILINE)
        if loc_pat.search(loc_text):
            loc_text = loc_pat.sub(line, loc_text)
        else:
            if not loc_text.endswith("\n"):
                loc_text += "\n"
            loc_text += line + "\n"
    _backup_file(loc_path, mod_root)
    _write_text(loc_path, loc_text, bom=True)

    hist_text = _read_text(history_path)
    if idea_id not in _idea_tokens_from_text(hist_text):
        _backup_file(history_path, mod_root)
        if not hist_text.endswith("\n"):
            hist_text += "\n"
        if permanent:
            hist_text += f"\n# StateForge national spirit\nadd_ideas = {idea_id}\n"
        else:
            hist_text += f"\n# StateForge timed national spirit\nadd_timed_idea = {{ idea = {idea_id} days = {max(1, int(days))} }}\n"
        _write_text(history_path, hist_text)

    return ideas_path, loc_path, history_path


def _read_stateforge_spirit_definition(mod_root: Path, idea_id: str) -> tuple[str, list[NationalSpiritEffect]]:
    text = _read_text(mod_root / _SPIRIT_IDEAS_REL)
    if not text:
        return SAFE_IDEA_ICON, []
    match = re.search(rf"^\s*{re.escape(idea_id)}\s*=\s*\{{", text, flags=re.MULTILINE)
    if not match:
        return SAFE_IDEA_ICON, []
    brace = text.find("{", match.start())
    block, _end = _matching_brace_block(text, brace)
    icon = _first(r"\bpicture\s*=\s*([A-Za-z0-9_\.\-]+)", block, SAFE_IDEA_ICON)
    effects: list[NationalSpiritEffect] = []
    mod_span = find_block(block, "modifier")
    if mod_span is not None:
        inner = block[mod_span.inner_start:mod_span.inner_end]
        for key, value in re.findall(r"^\s*([A-Za-z0-9_\.\-]+)\s*=\s*([^\s#]+)", inner, flags=re.MULTILINE):
            effects.append(NationalSpiritEffect(key, value))
    return icon, effects[:5]


def _remove_country_starting_idea(game_root: Path, mod_root: Path, tag: str, idea_id: str) -> Path:
    path = _ensure_mod_country_history(game_root, mod_root, tag.upper())
    text = _read_text(path)
    original = text
    # Remove simple one-line add_ideas entries.
    text = re.sub(
        rf"^\s*add_ideas\s*=\s*{re.escape(idea_id)}\s*(?:#.*)?$\n?",
        "",
        text,
        flags=re.MULTILINE,
    )
    # Remove simple one-line timed idea blocks generated by StateForge.
    text = re.sub(
        rf"^\s*add_timed_idea\s*=\s*\{{\s*idea\s*=\s*{re.escape(idea_id)}\s+days\s*=\s*\d+\s*\}}\s*(?:#.*)?$\n?",
        "",
        text,
        flags=re.MULTILINE,
    )
    # Remove the token from compact add_ideas = { idea_a idea_b } blocks.
    def _strip_from_block(match):
        tokens = [tok for tok in re.findall(r"[A-Za-z0-9_\.\-]+", match.group(1)) if tok != idea_id]
        if not tokens:
            return ""
        return "add_ideas = { " + " ".join(tokens) + " }"
    text = re.sub(r"\badd_ideas\s*=\s*\{([^}]*)\}", _strip_from_block, text, flags=re.DOTALL)
    if text != original:
        if not ensure_balanced(text):
            raise ValueError(f"Removing {idea_id} would leave mismatched braces; file was not changed.")
        _backup_file(path, mod_root)
        _write_text(path, text)
    return path


def _import_country_flag_image(mod_root: Path, tag: str, source_path: Path) -> list[Path]:
    if Image is None:
        raise RuntimeError("Pillow is required to import flags. Run INSTALL_REQUIREMENTS.bat first.")
    if source_path.suffix.lower() not in {".png", ".jpg", ".jpeg", ".bmp", ".tga"}:
        raise ValueError("Flags must be imported from PNG, JPG, BMP, or TGA images.")
    tag = tag.upper()
    written: list[Path] = []
    with Image.open(source_path) as im:
        im = im.convert("RGBA")
        cropped = _center_crop_to_aspect(im, _FLAG_SIZES[""][0] / _FLAG_SIZES[""][1])
        for subfolder, size in _FLAG_SIZES.items():
            out = mod_root / "gfx" / "flags" / subfolder / f"{tag}.tga" if subfolder else mod_root / "gfx" / "flags" / f"{tag}.tga"
            guard_path(out)  # hard-lock: never write a flag into the game folder
            out.parent.mkdir(parents=True, exist_ok=True)
            if out.exists():
                _backup_file(out, mod_root)
            flag = cropped.resize(size, Image.LANCZOS)
            flag.save(out, format="TGA")
            written.append(out)
    _FLAG_PHOTO_CACHE.clear()
    return written


_LEADER_PORTRAIT_SIZE = (156, 210)
_LEADER_PORTRAIT_GFX_TEMPLATE = "GFX_portrait_{tag}_stateforge_leader"


def _center_crop_to_aspect(im, aspect: float):
    """Crop the image around the center so it fits the HOI4 leader portrait ratio."""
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


def _write_leader_sprite_gfx(mod_root: Path, tag: str, gfx_name: str, texture_rel: str) -> Path:
    path = mod_root / "interface" / f"stateforge_{tag.lower()}_leader_portraits.gfx"
    text = (
        "spriteTypes = {\n"
        "\tspriteType = {\n"
        f"\t\tname = \"{gfx_name}\"\n"
        f"\t\ttexturefile = \"{texture_rel}\"\n"
        "\t}\n"
        "}\n"
    )
    _backup_file(path, mod_root)
    return _write_text(path, text)


def _character_file_candidates(root: Path, tag: str) -> list[Path]:
    folder = root / "common/characters"
    if not folder.exists():
        return []
    try:
        direct = sorted(p for p in folder.glob(f"{tag}*.txt") if not is_backup_file(p))
        loose = sorted(p for p in folder.glob("*.txt") if not is_backup_file(p) and tag.upper() in _read_text(p).upper())
    except OSError:
        return []
    result: list[Path] = []
    seen: set[Path] = set()
    for path in direct + loose:
        if path not in seen:
            seen.add(path)
            result.append(path)
    return result


def _find_first_character_id(text: str, tag: str) -> str | None:
    blocks = _extract_blocks(text, "characters")
    if not blocks:
        return None
    block = blocks[0]
    tag = tag.upper()
    # Prefer a character whose ID starts with the country tag.
    matches = re.findall(r"^\s*([A-Za-z0-9_\.\-]+)\s*=\s*\{", block, flags=re.MULTILINE)
    for char_id in matches:
        if char_id.upper().startswith(tag):
            return char_id
    return matches[0] if matches else None


def _ensure_mod_character_file(game_root: Path, mod_root: Path, tag: str) -> tuple[Path, str, bool]:
    """Return (mod_character_file, character_id, created_new_character)."""
    tag = tag.upper()
    for path in _character_file_candidates(mod_root, tag):
        char_id = _find_first_character_id(_read_text(path), tag)
        if char_id:
            return path, char_id, False
    game_candidates = _character_file_candidates(game_root, tag)
    if game_candidates:
        source = game_candidates[0]
        target = mod_root / "common/characters" / source.name
        guard_path(target)  # hard-lock: copy vanilla characters INTO the mod only
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.exists():
            shutil.copy2(source, target)
        char_id = _find_first_character_id(_read_text(target), tag) or f"{tag}_stateforge_leader"
        return target, char_id, False
    path = mod_root / "common/characters" / f"{tag}_stateforge_characters.txt"
    guard_path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    char_id = f"{tag}_stateforge_leader"
    if not path.exists():
        path.write_text(
            "characters = {\n"
            f"\t{char_id} = {{\n"
            f"\t\tname = \"{tag} Leader\"\n"
            "\t\tcountry_leader = {\n"
            "\t\t\tideology = neutrality\n"
            "\t\t\texpire = \"1965.1.1\"\n"
            "\t\t}\n"
            "\t}\n"
            "}\n",
            encoding="utf-8",
        )
    return path, char_id, True


def _patch_character_portrait(text: str, char_id: str, gfx_name: str, leader_name: str | None = None) -> str:
    pattern = re.compile(rf"\b{re.escape(char_id)}\s*=\s*\{{")
    match = pattern.search(text)
    if not match:
        block = (
            f"\t{char_id} = {{\n"
            f"\t\tname = \"{_escape_loc(leader_name or char_id)}\"\n"
            "\t\tportraits = {\n"
            "\t\t\tcivilian = {\n"
            f"\t\t\t\tlarge = \"{gfx_name}\"\n"
            "\t\t\t}\n"
            "\t\t}\n"
            "\t\tcountry_leader = {\n"
            "\t\t\tideology = neutrality\n"
            "\t\t\texpire = \"1965.1.1\"\n"
            "\t\t}\n"
            "\t}\n"
        )
        if "characters" not in text:
            return "characters = {\n" + block + "}\n"
        characters_span = find_block(text, "characters")
        if characters_span is None:
            return "characters = {\n" + block + "}\n"
        new_text = insert_into_block(text, characters_span, block.rstrip("\n"), indent="\t")
        if not ensure_balanced(new_text):
            # Fall back to a conservative top-level append rather than risk
            # writing a corrupted file.
            return text.rstrip("\n") + "\n" + "characters = {\n" + block + "}\n"
        return new_text

    brace = text.find("{", match.start())
    char_block, end = _matching_brace_block(text, brace)
    full_start = match.start()
    full_end = end + 1
    if not char_block:
        return text

    portrait_block = (
        "\t\tportraits = {\n"
        "\t\t\tcivilian = {\n"
        f"\t\t\t\tlarge = \"{gfx_name}\"\n"
        "\t\t\t}\n"
        "\t\t}"
    )
    # Replace an existing portraits block inside this character if one exists.
    portrait_matches = list(re.finditer(r"\bportraits\s*=\s*\{", char_block))
    if portrait_matches:
        pm = portrait_matches[0]
        inner_brace = char_block.find("{", pm.start())
        _old, inner_end = _matching_brace_block(char_block, inner_brace)
        char_block = char_block[:pm.start()] + portrait_block + char_block[inner_end + 1:]
    else:
        name_match = re.search(r"\bname\s*=\s*\"[^\"]*\"", char_block)
        if name_match:
            insert_at = name_match.end()
            char_block = char_block[:insert_at] + "\n" + portrait_block + char_block[insert_at:]
        else:
            char_block = "\n" + portrait_block + "\n" + char_block
    if leader_name:
        name_line = f"name = \"{_escape_loc(leader_name)}\""
        char_block = re.sub(r"\bname\s*=\s*\"[^\"]*\"", name_line, char_block, count=1)
    replacement = f"{char_id} = {{{char_block}}}"
    return text[:full_start] + replacement + text[full_end:]


def _import_leader_portrait_image(
    game_root: Path,
    mod_root: Path,
    tag: str,
    source_image: Path,
    leader_name: str | None = None,
) -> tuple[Path, Path, Path, Path]:
    if Image is None:
        raise RuntimeError("Pillow is required to import leader portraits. Run INSTALL_REQUIREMENTS.bat first.")
    tag = tag.upper()
    gfx_name = _LEADER_PORTRAIT_GFX_TEMPLATE.format(tag=tag)
    out_dir = mod_root / "gfx/leaders" / tag
    out_dir.mkdir(parents=True, exist_ok=True)
    tga_path = out_dir / f"{tag}_stateforge_leader.tga"
    png_path = out_dir / f"{tag}_stateforge_leader_preview.png"
    guard_path(tga_path)  # hard-lock: never write a portrait into the game folder
    guard_path(png_path)
    with Image.open(source_image) as im:
        im = im.convert("RGBA")
        im = _center_crop_to_aspect(im, _LEADER_PORTRAIT_SIZE[0] / _LEADER_PORTRAIT_SIZE[1])
        im = im.resize(_LEADER_PORTRAIT_SIZE, Image.LANCZOS)
        # HOI4-friendly texture plus a PNG preview for StateForge.
        im.save(tga_path)
        im.save(png_path)
    texture_rel = f"gfx/leaders/{tag}/{tag}_stateforge_leader.tga"
    gfx_path = _write_leader_sprite_gfx(mod_root, tag, gfx_name, texture_rel)
    char_path, char_id, created = _ensure_mod_character_file(game_root, mod_root, tag)
    text = _read_text(char_path)
    _backup_file(char_path, mod_root)
    _write_text(char_path, _patch_character_portrait(text, char_id, gfx_name, leader_name))
    if created:
        history_path = _ensure_mod_country_history(game_root, mod_root, tag)
        hist = _read_text(history_path)
        if f"recruit_character = {char_id}" not in hist:
            _backup_file(history_path, mod_root)
            if not hist.endswith("\n"):
                hist += "\n"
            hist += f"\n# StateForge imported leader portrait character\nrecruit_character = {char_id}\n"
            _write_text(history_path, hist)
    _GENERIC_GFX_CACHE.clear()
    _FLAG_PHOTO_CACHE.clear()
    return tga_path, png_path, gfx_path, char_path




def validate_focus_tree_text(text: str, tag: str) -> list[str]:
    """Validate generated focus-tree text before/after writing.

    Delegates to clausewitz_text.FocusValidator which encodes the full
    set of HOI4 national_focus coding rules. Returns a list of plain-string
    messages (errors and warnings combined) for backward-compatible callers.
    Use FocusValidator directly when you need to distinguish severity levels.
    """
    validator = FocusValidator(tag=tag)
    issues = validator.validate(text, label="")
    return [str(i) for i in issues]


def _quarantine_stale_focus_backups(mod_root: Path):
    return quarantine_live_backups(mod_root)

class FocusTreeLauncher(tk.Toplevel):
    def __init__(self, parent, game_folder: str, mod_folder: str, summaries: list[StateSummary], choices: list[CountryChoice] | None = None):
        super().__init__(parent)
        self.parent = parent
        self.game_root = Path(game_folder)
        self.mod_root = Path(mod_folder)
        self.summaries = summaries
        self.choices = choices if choices is not None else self._build_choices()
        self.selected_choice: CountryChoice | None = None
        self.flag_photos: list[object] = []
        self.detail_photos: list[object] = []
        self.loc_cache = _loc_entries_for_tree(self.game_root, self.mod_root)
        apply_window_chrome(self, "STATEFORGE // COUNTRY & FOCUS MANAGER")
        style_stateforge_ttk(self)
        self.geometry("1120x720")
        self.minsize(920, 620)
        self._build_ui()
        bring_to_front(self)
        if self.choices:
            self.after(50, lambda: self._select_country(self.choices[0]))

    def _build_choices(self) -> list[CountryChoice]:
        return _build_launcher_choices_for_roots(self.game_root, self.mod_root, self.summaries)

    def _build_ui(self):
        accent = tk.Frame(self, bg=PALETTE.accent, height=3)
        accent.pack(fill="x")
        top = tk.Frame(self, bg=PALETTE.bg_void, padx=24, pady=16)
        top.pack(fill="x")
        tk.Label(top, text="COUNTRY & FOCUS MANAGER", bg=PALETTE.bg_void, fg=PALETTE.text_primary,
                 font=font(20, "bold")).pack(anchor="w")
        tk.Label(top, text="Pick a country to inspect its setup, starting spirits, owned states, and focus tree.",
                 bg=PALETTE.bg_void, fg=PALETTE.text_secondary, font=font(10)).pack(anchor="w", pady=(4, 0))
        HelpBox(
            top,
            "Focus workflow",
            "Choose a country, inspect its setup, then edit the focus tree. Mod focus trees override vanilla for that country, and saves stay inside the mod folder.",
            bg=PALETTE.bg_void,
            wraplength=780,
            compact=True,
        ).pack(fill="x", pady=(10, 0))

        body = tk.PanedWindow(self, orient="horizontal", sashwidth=4, bg=PALETTE.border, bd=0)
        body.pack(fill="both", expand=True, padx=18, pady=(0, 18))

        left_panel = tk.Frame(body, bg=PALETTE.bg_panel, padx=12, pady=12)
        detail_panel = tk.Frame(body, bg=PALETTE.bg_void, padx=14, pady=12)
        body.add(left_panel, minsize=300, width=370)
        body.add(detail_panel, minsize=520, width=720)

        tk.Label(left_panel, text="COUNTRIES", bg=PALETTE.bg_panel, fg=PALETTE.text_secondary,
                 font=font(8, "bold")).pack(anchor="w")
        self.search_var = tk.StringVar()
        search_entry = dark_entry(left_panel, textvariable=self.search_var)
        search_entry.pack(fill="x", ipady=3, pady=(6, 10))
        add_tooltip(search_entry, "Filter countries by tag or display name.")
        self.search_var.trace_add("write", lambda *_: self._populate_list())

        list_wrap = tk.Frame(left_panel, bg=PALETTE.border)
        list_wrap.pack(fill="both", expand=True)
        list_wrap.grid_rowconfigure(0, weight=1)
        list_wrap.grid_columnconfigure(0, weight=1)
        self.canvas = tk.Canvas(list_wrap, bg=PALETTE.bg_panel, highlightthickness=0)
        scroll = ttk.Scrollbar(list_wrap, orient="vertical", command=self.canvas.yview,
                               style="StateForge.Vertical.TScrollbar")
        self.canvas.configure(yscrollcommand=scroll.set)
        self.canvas.grid(row=0, column=0, sticky="nsew", padx=(1, 0), pady=1)
        scroll.grid(row=0, column=1, sticky="ns", padx=(0, 1), pady=1)
        self.inner = tk.Frame(self.canvas, bg=PALETTE.bg_panel)
        self.inner_id = self.canvas.create_window((0, 0), window=self.inner, anchor="nw")
        self.inner.bind("<Configure>", lambda _e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>", lambda e: self.canvas.itemconfigure(self.inner_id, width=e.width))

        SectionHeader(detail_panel, "Country overview", bg=PALETTE.bg_void).pack(fill="x", pady=(0, 8))
        HelpBox(
            detail_panel,
            "Country overview",
            "Use this page to confirm the country setup before editing focus trees, spirits, flags, portraits, or linked events.",
            bg=PALETTE.bg_void,
            wraplength=620,
            compact=True,
        ).pack(fill="x", pady=(0, 8))
        detail_wrap = tk.Frame(detail_panel, bg=PALETTE.border)
        detail_wrap.pack(fill="both", expand=True)
        detail_wrap.grid_rowconfigure(0, weight=1)
        detail_wrap.grid_columnconfigure(0, weight=1)
        self.detail_canvas = tk.Canvas(detail_wrap, bg=PALETTE.bg_panel, highlightthickness=0)
        dscroll = ttk.Scrollbar(detail_wrap, orient="vertical", command=self.detail_canvas.yview,
                                style="StateForge.Vertical.TScrollbar")
        self.detail_canvas.configure(yscrollcommand=dscroll.set)
        self.detail_canvas.grid(row=0, column=0, sticky="nsew", padx=(1, 0), pady=1)
        dscroll.grid(row=0, column=1, sticky="ns", padx=(0, 1), pady=1)
        self.detail_body = tk.Frame(self.detail_canvas, bg=PALETTE.bg_panel, padx=14, pady=14)
        self.detail_id = self.detail_canvas.create_window((0, 0), window=self.detail_body, anchor="nw")
        self.detail_body.bind("<Configure>", lambda _e: self.detail_canvas.configure(scrollregion=self.detail_canvas.bbox("all")))
        self.detail_canvas.bind("<Configure>", lambda e: self.detail_canvas.itemconfigure(self.detail_id, width=e.width))
        self._populate_list()
        self._empty_detail()

    def _populate_list(self):
        for child in self.inner.winfo_children():
            child.destroy()
        self.flag_photos.clear()
        q = self.search_var.get().strip().lower()
        shown = 0
        for choice in self.choices:
            hay = f"{choice.tag} {choice.display_name}".lower()
            if q and q not in hay:
                continue
            shown += 1
            selected = self.selected_choice and self.selected_choice.tag == choice.tag
            bg = "#2f3022" if selected else PALETTE.bg_panel_alt
            row = tk.Frame(self.inner, bg=bg, padx=9, pady=8)
            row.pack(fill="x", padx=8, pady=4)
            flag = _load_image_photo(_flag_file(self.game_root, self.mod_root, choice.tag), (42, 28))
            self.flag_photos.append(flag)
            flag_box = tk.Canvas(row, width=46, height=32, bg="#211d14", highlightthickness=1,
                                 highlightbackground=PALETTE.border)
            flag_box.pack(side="left", padx=(0, 10))
            if flag:
                flag_box.create_image(23, 16, image=flag)
            else:
                flag_box.create_text(23, 16, text=choice.tag, fill=PALETTE.text_dim, font=font(7, "bold"))
            text_box = tk.Frame(row, bg=bg)
            text_box.pack(side="left", fill="x", expand=True)
            tk.Label(text_box, text=f"{choice.tag} — {choice.display_name}", bg=bg,
                     fg=PALETTE.text_primary, font=font(10, "bold"), anchor="w").pack(fill="x")
            status = "mod tree" if choice.has_mod_tree else ("game tree" if choice.has_game_tree else "no tree")
            tk.Label(text_box, text=f"{choice.state_count} states · {status}", bg=bg,
                     fg=PALETTE.text_secondary, font=font(8), anchor="w").pack(fill="x")
            for widget in (row, flag_box, text_box):
                widget.bind("<Button-1>", lambda _e, c=choice: self._select_country(c))
            for child in text_box.winfo_children():
                child.bind("<Button-1>", lambda _e, c=choice: self._select_country(c))
        if shown == 0:
            tk.Label(self.inner, text="No matching countries. Make sure states have valid owners first.",
                     bg=PALETTE.bg_panel, fg=PALETTE.text_dim, font=font(10)).pack(anchor="w", padx=12, pady=18)

    def _empty_detail(self):
        for child in self.detail_body.winfo_children():
            child.destroy()
        tk.Label(self.detail_body, text="Select a country on the left.", bg=PALETTE.bg_panel,
                 fg=PALETTE.text_dim, font=font(11)).pack(anchor="w", pady=20)
        HelpBox(
            self.detail_body,
            "Start here",
            "Countries appear when they own at least one loaded state. If a tag is missing, check the owner field in the world map editor.",
            bg=PALETTE.bg_panel,
            wraplength=520,
            compact=True,
        ).pack(fill="x", pady=(0, 10))

    def _select_country(self, choice: CountryChoice):
        try:
            self.selected_choice = choice
            self._populate_list()
            self._render_country_detail(choice)
        except Exception as exc:  # noqa: BLE001
            # StateForge normally runs with no console window at all (see
            # the pythonw relaunch in stateforge.py and the --windowed
            # PyInstaller build), so an exception raised inside a Tk
            # click callback has nowhere to print to -- by default tkinter
            # just writes the traceback to stderr and otherwise carries on,
            # which with no stderr attached looks exactly like the click
            # did nothing at all. Catch it here, log it, and show it.
            log_exception(f"Selecting country {choice.tag} in focus/country manager", exc)
            messagebox.showerror(
                "Could Not Load Country",
                f"Selecting {choice.tag} failed:\n\n{type(exc).__name__}: {exc}\n\n"
                f"See stateforge_error.log for the full traceback.",
            )

    def _render_country_detail(self, choice: CountryChoice):
        for child in self.detail_body.winfo_children():
            child.destroy()
        self.detail_photos.clear()
        tag = choice.tag
        summaries = sorted([s for s in self.summaries if (s.owner or "").upper() == tag], key=lambda s: s.state_id)
        info = load_country_info(str(self.game_root), str(self.mod_root), tag, self.summaries)
        leader = _leader_preview(self.game_root, self.mod_root, tag)
        ideas = _starting_ideas(self.game_root, self.mod_root, tag)

        hero = tk.Frame(self.detail_body, bg=PALETTE.bg_panel_alt, padx=12, pady=12)
        hero.pack(fill="x", pady=(0, 10))
        flag = _load_image_photo(_flag_file(self.game_root, self.mod_root, tag), (96, 64))
        self.detail_photos.append(flag)
        flag_canvas = tk.Canvas(hero, width=104, height=70, bg="#211d14", highlightthickness=1,
                                highlightbackground=PALETTE.border)
        flag_canvas.pack(side="left", padx=(0, 14))
        if flag:
            flag_canvas.create_image(52, 35, image=flag)
        else:
            flag_canvas.create_text(52, 35, text=tag, fill=PALETTE.text_dim, font=font(13, "bold"))
        name_box = tk.Frame(hero, bg=PALETTE.bg_panel_alt)
        name_box.pack(side="left", fill="x", expand=True)
        tk.Label(name_box, text=f"{tag} — {choice.display_name}", bg=PALETTE.bg_panel_alt,
                 fg=PALETTE.text_primary, font=font(16, "bold"), anchor="w").pack(fill="x")
        tk.Label(name_box, text=f"Ideology: {info.ideology}   Source: {info.source_path or 'unknown'}",
                 bg=PALETTE.bg_panel_alt, fg=PALETTE.text_secondary, font=font(9), anchor="w",
                 wraplength=520).pack(fill="x", pady=(4, 0))

        actions = tk.Frame(self.detail_body, bg=PALETTE.bg_panel)
        actions.pack(fill="x", pady=(0, 10))
        FancyButton(actions, text="EDIT FOCUS TREE", command=lambda c=choice: self._open_editor_for(c),
                    bg=PALETTE.btn_green, fg=PALETTE.btn_green_text, hover_bg=PALETTE.btn_green_hover,
                    border_color=PALETTE.btn_green_border, height_px=36, font_size=9,
                    min_width_px=160).pack(side="left", padx=(0, 8))
        FancyButton(actions, text="＋ ADD NATIONAL SPIRIT", command=lambda c=choice: self._open_spirit_dialog(c),
                    bg="#26391f", fg=PALETTE.accent_good_bright, hover_bg="#314b29",
                    border_color=PALETTE.accent_good, height_px=36, font_size=9,
                    min_width_px=190).pack(side="left", padx=(0, 8))
        FancyButton(actions, text="IMPORT LEADER PNG", command=lambda c=choice: self._import_leader_portrait_dialog(c),
                    bg=PALETTE.bg_panel_alt, fg=PALETTE.text_primary, hover_bg=PALETTE.border_bright,
                    border_color=PALETTE.border_bright, height_px=36, font_size=9,
                    min_width_px=170).pack(side="left", padx=(0, 8))
        FancyButton(actions, text="IMPORT / EDIT FLAG", command=lambda c=choice: self._import_flag_dialog(c),
                    bg=PALETTE.bg_panel_alt, fg=PALETTE.text_primary, hover_bg=PALETTE.border_bright,
                    border_color=PALETTE.border_bright, height_px=36, font_size=9,
                    min_width_px=170).pack(side="left", padx=(0, 8))
        FancyButton(actions, text="EVENT / DECISION LINKS", command=lambda c=choice: self._open_event_manager_for(c),
                    bg=PALETTE.bg_panel_alt, fg=PALETTE.text_primary, hover_bg=PALETTE.border_bright,
                    border_color=PALETTE.border_bright, height_px=36, font_size=9,
                    min_width_px=190).pack(side="left", padx=(0, 8))

        stats = tk.Frame(self.detail_body, bg=PALETTE.bg_panel)
        stats.pack(fill="x", pady=(0, 10))
        for label, value in [
            ("Political Power", info.political_power), ("Command Power", info.command_power),
            ("Army XP", info.army_xp), ("Navy XP", info.navy_xp), ("Air XP", info.air_xp),
            ("Owned States", len(summaries)), ("State Manpower", f"{info.total_state_manpower:,}"),
        ]:
            tile = tk.Frame(stats, bg=PALETTE.bg_panel_alt, padx=10, pady=8)
            tile.pack(side="left", fill="x", expand=True, padx=(0, 6))
            tk.Label(tile, text=str(value), bg=PALETTE.bg_panel_alt, fg=PALETTE.text_primary,
                     font=font(12, "bold")).pack(anchor="w")
            tk.Label(tile, text=label.upper(), bg=PALETTE.bg_panel_alt, fg=PALETTE.text_dim,
                     font=font(7, "bold")).pack(anchor="w")

        leader_row = tk.Frame(self.detail_body, bg=PALETTE.bg_panel_alt, padx=12, pady=12)
        leader_row.pack(fill="x", pady=(0, 10))
        portrait = _load_image_photo(leader.portrait_path, (110, 136))
        self.detail_photos.append(portrait)
        portrait_canvas = tk.Canvas(leader_row, width=118, height=142, bg="#211d14", highlightthickness=1,
                                    highlightbackground=PALETTE.border)
        portrait_canvas.pack(side="left", padx=(0, 14))
        if portrait:
            portrait_canvas.create_image(59, 71, image=portrait)
        else:
            portrait_canvas.create_text(59, 71, text="NO\nPORTRAIT", fill=PALETTE.text_dim, font=font(9, "bold"), justify="center")
        leader_box = tk.Frame(leader_row, bg=PALETTE.bg_panel_alt)
        leader_box.pack(side="left", fill="x", expand=True)
        tk.Label(leader_box, text="CURRENT LEADER", bg=PALETTE.bg_panel_alt, fg=PALETTE.text_secondary,
                 font=font(8, "bold")).pack(anchor="w")
        tk.Label(leader_box, text=leader.name, bg=PALETTE.bg_panel_alt, fg=PALETTE.text_primary,
                 font=font(12, "bold"), anchor="w").pack(fill="x", pady=(3, 0))
        tk.Label(leader_box, text=leader.portrait_gfx or "No portrait GFX found yet.", bg=PALETTE.bg_panel_alt,
                 fg=PALETTE.text_dim, font=font(8), anchor="w", wraplength=520).pack(fill="x", pady=(3, 0))

        spirits = tk.Frame(self.detail_body, bg=PALETTE.bg_panel_alt, padx=12, pady=12)
        spirits.pack(fill="x", pady=(0, 10))
        tk.Label(spirits, text="STARTING NATIONAL SPIRITS / IDEAS", bg=PALETTE.bg_panel_alt,
                 fg=PALETTE.text_secondary, font=font(8, "bold")).pack(anchor="w")
        if ideas:
            for idea in ideas[:40]:
                idea_actions = tk.Frame(spirits, bg=PALETTE.bg_panel_alt)
                idea_actions.pack(anchor="w", pady=(3, 0))
                FancyButton(idea_actions, text="EDIT", command=lambda c=choice, i=idea: self._open_spirit_dialog(c, i),
                            bg=PALETTE.bg_panel_alt, fg=PALETTE.text_primary, hover_bg=PALETTE.border_bright,
                            border_color=PALETTE.border_bright, height_px=24, font_size=7,
                            min_width_px=54).pack(side="left", padx=(0, 6))
                FancyButton(idea_actions, text="REMOVE", command=lambda c=choice, i=idea: self._remove_starting_idea(c, i),
                            bg="#4a2119", fg=PALETTE.accent_danger_bright, hover_bg="#5d2a1f",
                            border_color=PALETTE.accent_danger, height_px=24, font_size=7,
                            min_width_px=70).pack(side="left")
                tk.Label(spirits, text=f"• {_idea_name(idea, self.loc_cache)}  ({idea})", bg=PALETTE.bg_panel_alt,
                         fg=PALETTE.text_primary, font=font(9), anchor="w", justify="left").pack(fill="x", pady=(3, 0))
        else:
            tk.Label(spirits, text="No starting national spirits detected in the country history file.",
                     bg=PALETTE.bg_panel_alt, fg=PALETTE.text_dim, font=font(9), anchor="w").pack(fill="x", pady=(3, 0))

        states_panel = tk.Frame(self.detail_body, bg=PALETTE.bg_panel_alt, padx=12, pady=12)
        states_panel.pack(fill="x")
        tk.Label(states_panel, text="OWNED STATES", bg=PALETTE.bg_panel_alt,
                 fg=PALETTE.text_secondary, font=font(8, "bold")).pack(anchor="w")
        state_text = ", ".join(f"{s.state_id} {s.name}" for s in summaries[:120]) or "None found."
        if len(summaries) > 120:
            state_text += f" ... +{len(summaries)-120} more"
        tk.Label(states_panel, text=state_text, bg=PALETTE.bg_panel_alt,
                 fg=PALETTE.text_primary, font=font(9), wraplength=680, justify="left").pack(fill="x", pady=(4, 0))

    def _import_leader_portrait_dialog(self, choice: CountryChoice):
        if Image is None:
            messagebox.showerror("Pillow Missing", "Pillow is required for image import. Run INSTALL_REQUIREMENTS.bat first.")
            return
        path = filedialog.askopenfilename(
            title=f"Choose leader portrait image for {choice.tag}",
            filetypes=[("Image files", "*.png *.jpg *.jpeg *.tga *.bmp"), ("PNG files", "*.png"), ("All files", "*.*")],
        )
        if not path:
            return
        leader = _leader_preview(self.game_root, self.mod_root, choice.tag)
        default_name = "" if leader.name == "Unknown leader" else leader.name
        leader_name = simpledialog.askstring(
            "Leader Name",
            "Leader name to write into the character file if StateForge can safely update it:",
            initialvalue=default_name,
            parent=self,
        )
        if leader_name is None:
            return
        def work(progress):
            progress("Cropping and converting leader portrait...", 0.25)
            result = _import_leader_portrait_image(self.game_root, self.mod_root, choice.tag, Path(path), leader_name.strip() or None)
            progress("Updating GFX and character references...", 0.85)
            return result
        holder = LoadingScreen.run_blocking(
            self,
            f"Importing {choice.tag} Leader Portrait",
            work,
            hint="StateForge writes the converted portrait, interface sprite, and character reference into the mod folder only.",
        )
        if holder.cancelled:
            return
        if holder.error:
            log_exception("Importing leader portrait", holder.error, holder.traceback_text)
            messagebox.showerror("Portrait Import Failed", f"{type(holder.error).__name__}: {holder.error}\n\nSee stateforge_error.log for details.")
            return
        paths = holder.result or []
        self._render_country_detail(choice)
        messagebox.showinfo("Leader Portrait Imported", "Wrote / updated:\n" + "\n".join(str(p) for p in paths))

    def _import_flag_dialog(self, choice: CountryChoice):
        if Image is None:
            messagebox.showerror("Pillow Missing", "Pillow is required for flag import. Run INSTALL_REQUIREMENTS.bat first.")
            return
        path = filedialog.askopenfilename(
            title=f"Choose flag image for {choice.tag}",
            filetypes=[("Image files", "*.png *.jpg *.jpeg *.tga *.bmp"), ("PNG files", "*.png"), ("JPEG files", "*.jpg *.jpeg"), ("All files", "*.*")],
        )
        if not path:
            return
        def work(progress):
            progress("Cropping and converting flags...", 0.35)
            written = _import_country_flag_image(self.mod_root, choice.tag, Path(path))
            progress("Done.", 1.0)
            return written
        holder = LoadingScreen.run_blocking(
            self,
            f"Importing {choice.tag} Flag",
            work,
            hint="StateForge writes 82x52, 41x26, and 10x7 TGA flags into the mod folder.",
        )
        if holder.cancelled:
            return
        if holder.error:
            log_exception("Importing country flag", holder.error, holder.traceback_text)
            messagebox.showerror("Flag Import Failed", f"{type(holder.error).__name__}: {holder.error}\n\nSee stateforge_error.log for details.")
            return
        self._render_country_detail(choice)
        messagebox.showinfo("Flag Imported", "Wrote / updated:\n" + "\n".join(str(p) for p in (holder.result or [])))

    def _open_event_manager_for(self, choice: CountryChoice):
        try:
            from event_decision_editor import open_event_decision_launcher
            open_event_decision_launcher(self, str(self.game_root), str(self.mod_root), self.summaries, preselect_tag=choice.tag)
        except Exception as exc:  # noqa: BLE001
            log_exception("Opening event/decision manager from focus manager", exc)
            messagebox.showerror("Event Manager Failed", f"{type(exc).__name__}: {exc}\n\nSee stateforge_error.log for details.")

    def _remove_starting_idea(self, choice: CountryChoice, idea_id: str):
        if not messagebox.askyesno("Remove Starting Idea", f"Remove {idea_id} from {choice.tag}'s starting history?\n\nThis does not delete the idea definition."):
            return
        try:
            path = _remove_country_starting_idea(self.game_root, self.mod_root, choice.tag, idea_id)
        except Exception as exc:  # noqa: BLE001
            log_exception("Removing starting idea", exc)
            messagebox.showerror("Remove Failed", f"{type(exc).__name__}: {exc}\n\nSee stateforge_error.log for details.")
            return
        self._render_country_detail(choice)
        messagebox.showinfo("Starting Idea Removed", f"Updated:\n{path}")

    def _open_spirit_dialog(self, choice: CountryChoice, idea_id: str | None = None):
        def created(_paths):
            self._render_country_detail(choice)
        NationalSpiritDialog(self, self.game_root, self.mod_root, choice, created, initial_idea_id=idea_id)

    def _open_editor_for(self, choice: CountryChoice):
        mod_files = _find_focus_files(self.mod_root, choice.tag)
        game_files = _find_focus_files(self.game_root, choice.tag)
        target = _preferred_focus_target(self.mod_root, choice.tag, game_files)
        doc: FocusTreeDocument

        def work(progress):
            progress(f"Resolving {choice.tag} focus tree files...", 0.08)
            if mod_files:
                path = mod_files[0]
                progress(f"Parsing mod tree {path.name}...", 0.25)
                parsed = parse_focus_file(path, choice.tag, self.game_root, self.mod_root)
                parsed.file_path = path
                parsed.source_note = f"Loaded mod focus tree: {path.name}"
            else:
                if game_files:
                    # Copying a complex game tree is optional because this first-pass editor rewrites formatting.
                    return ("ask_copy", game_files, target)
                parsed = FocusTreeDocument(choice.tag, f"{choice.tag}_focus", target, [], "New StateForge custom tree")
            progress("Scanning/caching GFX icons...", 0.72)
            icons, icon_paths = scan_focus_icon_assets(self.game_root, self.mod_root, progress=progress)
            progress("Opening visual editor...", 0.98)
            return ("open", parsed, icons, icon_paths)

        holder = LoadingScreen.run_blocking(self, f"Loading {choice.tag} Focus Tree", work,
                                            hint="Large focus trees and GFX indexes can take a moment the first time. They are cached after scanning.")
        if holder.error:
            log_exception("Opening focus tree", holder.error, holder.traceback_text)
            messagebox.showerror("Focus Tree Failed", f"{type(holder.error).__name__}: {holder.error}\n\nSee stateforge_error.log for details.")
            return
        result = holder.result
        if result and result[0] == "ask_copy":
            _kind, game_files, target = result
            answer = messagebox.askyesnocancel(
                "Create Custom Mod Tree?",
                f"{choice.tag} appears to have a game focus tree, but no custom tree in this mod.\n\n"
                "Yes: create a clean blank StateForge tree.\n"
                "No: copy the detected game tree into the mod first, then open it.\n"
                "Cancel: do nothing.\n\n"
                "Note: copying a complex vanilla tree is best used as a starting point. Saving rewrites focuses in StateForge's simpler format."
            )
            if answer is None:
                return
            if answer is False:
                guard_path(target)  # hard-lock: copy the vanilla tree INTO the mod
                target.parent.mkdir(parents=True, exist_ok=True)
                try:
                    shutil.copy2(game_files[0], target)
                except OSError as exc:
                    messagebox.showerror("Copy Failed", str(exc))
                    return
                doc = parse_focus_file(target, choice.tag, self.game_root, self.mod_root)
                doc.file_path = target
                doc.source_note = f"Copied from game focus tree: {game_files[0].name}"
            else:
                blank_target = self.mod_root / NATIONAL_FOCUS_REL / f"{choice.tag}_stateforge_focus_tree.txt"
                doc = FocusTreeDocument(choice.tag, f"{choice.tag}_focus", blank_target, [], "New StateForge custom tree")
            icons, icon_paths = scan_focus_icon_assets(self.game_root, self.mod_root)
            FocusTreeEditor(self, self.game_root, self.mod_root, choice, doc, icons=icons, icon_paths=icon_paths)
            return
        if result and result[0] == "open":
            _kind, doc, icons, icon_paths = result
            FocusTreeEditor(self, self.game_root, self.mod_root, choice, doc, icons=icons, icon_paths=icon_paths)

class FocusTreeEditor(tk.Toplevel):
    def __init__(
        self,
        parent,
        game_root: Path,
        mod_root: Path,
        choice: CountryChoice,
        document: FocusTreeDocument,
        icons: list[str] | None = None,
        icon_paths: dict[str, Path] | None = None,
    ):
        super().__init__(parent)
        self.game_root = game_root
        self.mod_root = mod_root
        self.choice = choice
        self.doc = document
        self.icons = icons if icons is not None else scan_focus_icons(game_root, mod_root)
        self.icon_paths = icon_paths or {}
        self.start_date_values = [choice.history_date for choice in load_start_date_choices(game_root, mod_root)]
        self.icon_photo_cache: dict[tuple[str, int, int], object] = {}
        self.canvas_zoom = 1.0
        self.min_grid = -45
        self.max_grid = 65
        self.selected: FocusNode | None = None
        self.focus_item_to_node: dict[int, FocusNode] = {}
        self.drag_node: FocusNode | None = None
        self.drag_start = (0, 0)
        self.drag_offset = (0.0, 0.0)
        self.dirty = False
        self.canvas_bg_photo = None
        apply_window_chrome(self, f"STATEFORGE FOCUS TREE // {choice.tag}")
        style_stateforge_ttk(self)
        self.geometry("1480x900")
        self.minsize(1160, 720)
        self._build_ui()
        self._draw_tree()
        if self.doc.nodes:
            self._select_node(self.doc.nodes[0])
        else:
            self._show_empty_inspector()
        self.after_idle(self._center_tree_view)
        bring_to_front(self)

    def _build_ui(self):
        tk.Frame(self, bg=PALETTE.accent, height=3).pack(fill="x")
        toolbar = tk.Frame(self, bg=PALETTE.bg_panel, height=54)
        toolbar.pack(fill="x")
        toolbar.pack_propagate(False)
        left = tk.Frame(toolbar, bg=PALETTE.bg_panel)
        left.pack(side="left", padx=10, pady=9)
        FancyButton(left, text="＋ NEW FOCUS", command=self._new_focus, bg="#26391f",
                    fg=PALETTE.accent_good_bright, hover_bg="#314b29", border_color=PALETTE.accent_good,
                    height_px=34, font_size=9, min_width_px=136,
                    tooltip="Add a new placeholder focus at the next open grid row.").pack(side="left", padx=(0, 8))
        FancyButton(left, text="WRITE / SAVE", command=self._save_tree, bg=PALETTE.bg_field,
                    fg=PALETTE.text_primary, hover_bg=PALETTE.border_bright, border_color=PALETTE.border_bright,
                    height_px=34, font_size=9, min_width_px=132,
                    tooltip="Write common/national_focus and localisation files into the mod folder.").pack(side="left", padx=(0, 8))
        FancyButton(left, text="VALIDATE", command=self._validate_show, bg=PALETTE.bg_field,
                    fg=PALETTE.text_primary, hover_bg=PALETTE.border_bright, border_color=PALETTE.border_bright,
                    height_px=34, font_size=9, min_width_px=110).pack(side="left", padx=(0, 8))
        FancyButton(left, text="－ ZOOM", command=lambda: self._set_zoom(self.canvas_zoom * 0.82), bg=PALETTE.bg_field,
                    fg=PALETTE.text_primary, hover_bg=PALETTE.border_bright, border_color=PALETTE.border_bright,
                    height_px=34, font_size=9, min_width_px=98).pack(side="left", padx=(0, 8))
        FancyButton(left, text="＋ ZOOM", command=lambda: self._set_zoom(self.canvas_zoom * 1.18), bg=PALETTE.bg_field,
                    fg=PALETTE.text_primary, hover_bg=PALETTE.border_bright, border_color=PALETTE.border_bright,
                    height_px=34, font_size=9, min_width_px=98).pack(side="left", padx=(0, 8))
        FancyButton(left, text="RESET VIEW", command=lambda: self._set_zoom(1.0), bg=PALETTE.bg_field,
                    fg=PALETTE.text_primary, hover_bg=PALETTE.border_bright, border_color=PALETTE.border_bright,
                    height_px=34, font_size=9, min_width_px=116).pack(side="left", padx=(0, 8))
        FancyButton(left, text="</> VIEW CODE", command=self._open_live_code, bg="#2f3022", fg=PALETTE.accent,
                    hover_bg="#2f3022", border_color=PALETTE.accent_dim, height_px=34, font_size=9,
                    min_width_px=130).pack(side="left", padx=(0, 8))
        tk.Label(toolbar, text=f"{self.choice.tag} — {self.choice.display_name}", bg=PALETTE.bg_panel,
                 fg=PALETTE.text_secondary, font=font(10, "bold")).pack(side="right", padx=16)

        body = tk.PanedWindow(self, orient="horizontal", sashwidth=4, bg=PALETTE.border, bd=0)
        body.pack(fill="both", expand=True)
        map_panel = tk.Frame(body, bg=PALETTE.bg_void)
        inspector = tk.Frame(body, bg=PALETTE.bg_panel)
        body.add(map_panel, minsize=640, width=930)
        body.add(inspector, minsize=360, width=430)

        header = tk.Frame(map_panel, bg=PALETTE.bg_void)
        header.pack(fill="x", padx=10, pady=(10, 5))
        SectionHeader(header, "HOI4 national focus window", bg=PALETTE.bg_void).pack(side="left")
        tk.Label(header, text="drag focuses into the exact in-game slots · occupied slots cannot overlap", bg=PALETTE.bg_void,
                 fg=PALETTE.text_dim, font=font(8)).pack(side="left", padx=10)
        HelpBox(
            map_panel,
            "HOI4 layout grid",
            "Each focus snaps to a real HOI4 x/y slot. Occupied slots are blocked so focuses do not overlap or drift into unusable corners.",
            bg=PALETTE.bg_void,
            wraplength=720,
            compact=True,
        ).pack(fill="x", padx=10, pady=(0, 8))

        canvas_wrap = tk.Frame(map_panel, bg=PALETTE.border)
        canvas_wrap.pack(fill="both", expand=True, padx=10, pady=(0, 8))
        canvas_wrap.grid_rowconfigure(0, weight=1)
        canvas_wrap.grid_columnconfigure(0, weight=1)
        self.canvas = tk.Canvas(canvas_wrap, bg=HOI4_TREE_BG, highlightthickness=0, cursor="fleur")
        v = ttk.Scrollbar(canvas_wrap, orient="vertical", command=self.canvas.yview, style="StateForge.Vertical.TScrollbar")
        h = ttk.Scrollbar(canvas_wrap, orient="horizontal", command=self.canvas.xview, style="StateForge.Horizontal.TScrollbar")
        self.canvas.configure(yscrollcommand=v.set, xscrollcommand=h.set)
        self._update_scrollregion()
        self.canvas.grid(row=0, column=0, sticky="nsew", padx=(1, 0), pady=(1, 0))
        v.grid(row=0, column=1, sticky="ns", padx=(0, 1), pady=(1, 0))
        h.grid(row=1, column=0, sticky="ew", padx=(1, 0), pady=(0, 1))
        self.canvas.bind("<ButtonPress-1>", self._on_canvas_press)
        self.canvas.bind("<B1-Motion>", self._on_canvas_drag)
        self.canvas.bind("<ButtonRelease-1>", self._on_canvas_release)
        self.canvas.bind("<ButtonPress-3>", lambda e: self._clear_selection())
        self.canvas.bind("<Control-MouseWheel>", self._on_zoom_wheel)
        self.canvas.bind("<Control-Button-4>", lambda e: self._set_zoom(self.canvas_zoom * 1.12))
        self.canvas.bind("<Control-Button-5>", lambda e: self._set_zoom(self.canvas_zoom * 0.88))
        add_tooltip(self.canvas, "Click a focus to edit it. Drag a focus to snap it to a HOI4 grid slot. Ctrl+wheel zooms.")

        console_wrap = tk.Frame(map_panel, bg=PALETTE.border, height=54)
        console_wrap.pack(fill="x", padx=10, pady=(0, 10))
        console_wrap.pack_propagate(False)
        self.status_box = tk.Text(console_wrap, height=3, bg="#19180f", fg=PALETTE.text_secondary,
                                  insertbackground=PALETTE.accent, relief="flat", borderwidth=0,
                                  highlightthickness=0, font=font(9), wrap="word")
        self.status_box.pack(fill="both", expand=True, padx=1, pady=1)
        self.status_box.configure(state="disabled")

        SectionHeader(inspector, "Focus properties", bg=PALETTE.bg_panel).pack(fill="x", padx=10, pady=(10, 8))
        HelpBox(
            inspector,
            "Inspector",
            "The right panel controls the selected focus ID, title, text, slot position, icon, prerequisite, cost, unlock rules, and completion effects.",
            bg=PALETTE.bg_panel,
            wraplength=330,
            compact=True,
        ).pack(fill="x", padx=10, pady=(0, 8))
        wrap = tk.Frame(inspector, bg=PALETTE.border)
        wrap.pack(fill="both", expand=True, padx=10, pady=(0, 10))
        wrap.grid_rowconfigure(0, weight=1)
        wrap.grid_columnconfigure(0, weight=1)
        self.inspect_canvas = tk.Canvas(wrap, bg=PALETTE.bg_panel, highlightthickness=0)
        scroll = ttk.Scrollbar(wrap, orient="vertical", command=self.inspect_canvas.yview, style="StateForge.Vertical.TScrollbar")
        self.inspect_canvas.configure(yscrollcommand=scroll.set)
        self.inspect_canvas.grid(row=0, column=0, sticky="nsew", padx=(1, 0), pady=1)
        scroll.grid(row=0, column=1, sticky="ns", padx=(0, 1), pady=1)
        self.inspect_body = tk.Frame(self.inspect_canvas, bg=PALETTE.bg_panel)
        self.inspect_id = self.inspect_canvas.create_window((0, 0), window=self.inspect_body, anchor="nw")
        self.inspect_body.bind("<Configure>", lambda _e: self.inspect_canvas.configure(scrollregion=self.inspect_canvas.bbox("all")))
        self.inspect_canvas.bind("<Configure>", lambda e: self.inspect_canvas.itemconfigure(self.inspect_id, width=e.width))
        self._status("Ready. The canvas mirrors HOI4 focus placement: one focus per slot, snapped to x/y coordinates.")

    def _status(self, text: str, error: bool = False):
        self.status_box.configure(state="normal")
        self.status_box.delete("1.0", "end")
        self.status_box.insert("end", ("ERROR: " if error else "") + text)
        self.status_box.configure(fg=PALETTE.accent_danger_bright if error else PALETTE.text_secondary)
        self.status_box.configure(state="disabled")

    def _scale(self, value: float) -> float:
        return value * self.canvas_zoom

    def _unscale(self, value: float) -> float:
        return value / max(0.1, self.canvas_zoom)

    def _base_node_xy(self, node: FocusNode) -> tuple[float, float]:
        return TREE_ORIGIN_X + node.x * GRID_X, TREE_ORIGIN_Y + node.y * GRID_Y

    def _node_canvas_xy(self, node: FocusNode) -> tuple[float, float]:
        x, y = self._base_node_xy(node)
        return self._scale(x), self._scale(y)

    def _update_scrollregion(self):
        gx0, gx1, gy0, gy1 = self._tree_grid_bounds(extra=12)
        min_x = TREE_ORIGIN_X + gx0 * GRID_X - TREE_PANEL_PAD_X
        max_x = TREE_ORIGIN_X + gx1 * GRID_X + GRID_X + TREE_PANEL_PAD_X
        min_y = TREE_ORIGIN_Y + gy0 * GRID_Y - TREE_PANEL_PAD_Y
        max_y = TREE_ORIGIN_Y + gy1 * GRID_Y + GRID_Y + TREE_PANEL_PAD_Y
        self.canvas.configure(scrollregion=tuple(map(self._scale, (min_x, min_y, max_x, max_y))))

    def _set_zoom(self, zoom: float):
        self.canvas_zoom = max(0.22, min(2.4, float(zoom)))
        self._update_scrollregion()
        self._draw_tree()
        self._status(f"Canvas zoom set to {int(self.canvas_zoom * 100)}%. Workspace supports x/y {self.min_grid} to {self.max_grid}.")

    def _center_tree_view(self, node: FocusNode | None = None):
        node = node or self.selected or (self.doc.nodes[0] if self.doc.nodes else None)
        target_gx = node.x if node else 0
        target_gy = node.y if node else 0
        self.update_idletasks()
        region = self.canvas.cget("scrollregion")
        try:
            sx0, sy0, sx1, sy1 = [float(part) for part in str(region).split()]
        except ValueError:
            return
        view_w = max(1, self.canvas.winfo_width())
        view_h = max(1, self.canvas.winfo_height())
        target_x = self._scale(TREE_ORIGIN_X + target_gx * GRID_X) - view_w * 0.35
        target_y = self._scale(TREE_ORIGIN_Y + target_gy * GRID_Y) - view_h * 0.75
        total_x = max(1, sx1 - sx0)
        total_y = max(1, sy1 - sy0)
        self.canvas.xview_moveto(max(0.0, min(1.0, (target_x - sx0) / total_x)))
        self.canvas.yview_moveto(max(0.0, min(1.0, (target_y - sy0) / total_y)))

    def _on_zoom_wheel(self, event):
        if getattr(event, "delta", 0) > 0:
            self._set_zoom(self.canvas_zoom * 1.12)
        else:
            self._set_zoom(self.canvas_zoom * 0.88)

    def _tree_grid_bounds(self, extra: int = 6) -> tuple[int, int, int, int]:
        xs = [0] + [n.x for n in self.doc.nodes]
        ys = [0] + [n.y for n in self.doc.nodes]
        min_x = max(self.min_grid, min(xs) - extra)
        max_x = min(self.max_grid, max(xs) + extra)
        min_y = max(self.min_grid, min(ys) - max(2, extra // 2))
        max_y = min(self.max_grid, max(ys) + extra + 5)
        return min_x, max_x, min_y, max_y

    def _slot_rect_base(self, gx: int, gy: int) -> tuple[float, float, float, float]:
        node_x = TREE_ORIGIN_X + gx * GRID_X
        node_y = TREE_ORIGIN_Y + gy * GRID_Y
        gap_x = (GRID_X - FOCUS_W) / 2
        gap_y = (GRID_Y - FOCUS_H) / 2
        return node_x - gap_x, node_y - gap_y, node_x + FOCUS_W + gap_x, node_y + FOCUS_H + gap_y

    def _occupied_positions(self, except_node: FocusNode | None = None) -> set[tuple[int, int]]:
        return {(n.x, n.y) for n in self.doc.nodes if n is not except_node}

    def _duplicate_positions(self) -> set[tuple[int, int]]:
        seen: set[tuple[int, int]] = set()
        dupes: set[tuple[int, int]] = set()
        for node in self.doc.nodes:
            pos = (node.x, node.y)
            if pos in seen:
                dupes.add(pos)
            seen.add(pos)
        return dupes

    def _can_move_node_to(self, node: FocusNode, gx: int, gy: int) -> bool:
        return (gx, gy) not in self._occupied_positions(except_node=node)

    def _draw_background_texture(self, sx0: float, sy0: float, sx1: float, sy1: float):
        self.canvas.create_rectangle(sx0, sy0, sx1, sy1, fill=HOI4_TREE_PANEL, outline="", tags="grid")
        if Image is not None and ImageTk is not None:
            try:
                path = asset_path("menu_bg.png")
                if path.exists():
                    width = max(420, min(1800, int(abs(sx1 - sx0))))
                    height = max(260, min(980, int(abs(sy1 - sy0))))
                    im = Image.open(path).convert("RGBA")
                    im.thumbnail((width, height), Image.LANCZOS)
                    alpha = im.getchannel("A").point(lambda p: int(p * 0.14))
                    im.putalpha(alpha)
                    self.canvas_bg_photo = ImageTk.PhotoImage(im, master=self.canvas)
                    self.canvas.create_image(
                        (sx0 + sx1) / 2,
                        (sy0 + sy1) / 2,
                        image=self.canvas_bg_photo,
                        anchor="center",
                        tags="grid",
                    )
            except Exception:
                self.canvas_bg_photo = None

        width = max(1, sx1 - sx0)
        height = max(1, sy1 - sy0)
        for i in range(70):
            x = sx0 + ((i * 191) % int(width))
            y = sy0 + ((i * 113) % int(height))
            length = 80 + (i % 7) * 31
            color = "#222116" if i % 3 else "#2b2919"
            self.canvas.create_line(x, y, min(sx1, x + length), y + self._scale(6 + i % 11),
                                    fill=color, width=1, tags="grid")

    def _draw_focus_window_frame(self, gx0: int, gx1: int, gy0: int, gy1: int):
        min_x = TREE_ORIGIN_X + gx0 * GRID_X - TREE_PANEL_PAD_X
        max_x = TREE_ORIGIN_X + gx1 * GRID_X + GRID_X + TREE_PANEL_PAD_X
        min_y = TREE_ORIGIN_Y + gy0 * GRID_Y - TREE_PANEL_PAD_Y
        max_y = TREE_ORIGIN_Y + gy1 * GRID_Y + GRID_Y + TREE_PANEL_PAD_Y
        sx0, sy0, sx1, sy1 = map(self._scale, (min_x, min_y, max_x, max_y))

        shadow = self._scale(12)
        self.canvas.create_rectangle(sx0 + shadow, sy0 + shadow, sx1 + shadow, sy1 + shadow,
                                     fill="#070706", outline="", tags="grid")
        self._draw_background_texture(sx0, sy0, sx1, sy1)
        border_w = max(2, int(4 * self.canvas_zoom))
        self.canvas.create_rectangle(sx0, sy0, sx1, sy1, fill="", outline="#050504",
                                     width=border_w + 2, tags="grid")
        self.canvas.create_rectangle(sx0 + self._scale(5), sy0 + self._scale(5),
                                     sx1 - self._scale(5), sy1 - self._scale(5),
                                     fill="", outline=HOI4_SLOT_MAJOR, width=border_w, tags="grid")

        header_y0 = self._scale(TREE_ORIGIN_Y + gy0 * GRID_Y - 118)
        header_y1 = header_y0 + self._scale(56)
        self.canvas.create_rectangle(sx0 + self._scale(12), header_y0, sx1 - self._scale(12), header_y1,
                                     fill="#1b1910", outline="#5d5132",
                                     width=max(1, int(2 * self.canvas_zoom)), tags="grid")
        local_header_x0 = self._scale(TREE_ORIGIN_X - GRID_X * 2)
        local_header_x1 = self._scale(TREE_ORIGIN_X + GRID_X * 3 + FOCUS_W)
        self.canvas.create_text(local_header_x0, (header_y0 + header_y1) / 2,
                                text="NATIONAL FOCUS", anchor="w", fill="#e1d1aa",
                                font=font(max(10, int(16 * self.canvas_zoom)), "bold"),
                                tags="grid")
        self.canvas.create_text(local_header_x1, (header_y0 + header_y1) / 2,
                                text=f"{self.choice.tag}  |  {self.choice.display_name}", anchor="e",
                                fill="#b99045", font=font(max(7, int(10 * self.canvas_zoom)), "bold"),
                                tags="grid")

        tab_y0 = header_y1 + self._scale(8)
        tab_h = self._scale(30)
        tab_x = local_header_x0
        for label in ("POLITICAL", "INDUSTRY", "ARMY", "NAVY", "AIR"):
            tab_w = self._scale(104 if label != "POLITICAL" else 126)
            fill = "#332d1d" if label == "POLITICAL" else "#201e14"
            self.canvas.create_rectangle(tab_x, tab_y0, tab_x + tab_w, tab_y0 + tab_h,
                                         fill=fill, outline="#5d5132", width=1, tags="grid")
            self.canvas.create_text(tab_x + tab_w / 2, tab_y0 + tab_h / 2, text=label,
                                    fill="#c8b887", font=font(max(6, int(8 * self.canvas_zoom)), "bold"),
                                    tags="grid")
            tab_x += tab_w + self._scale(6)

    def _draw_slot_grid(self, gx0: int, gx1: int, gy0: int, gy1: int):
        occupied = self._occupied_positions()
        duplicates = self._duplicate_positions()
        for gy in range(gy0, gy1 + 1):
            for gx in range(gx0, gx1 + 1):
                x0, y0, x1, y1 = map(self._scale, self._slot_rect_base(gx, gy))
                major = gx == 0 or gy == 0 or gx % 5 == 0 or gy % 5 == 0
                fill = "#1b1a10" if (gx, gy) not in occupied else "#242314"
                outline = HOI4_SLOT_MAJOR if major else HOI4_SLOT_OUTLINE
                if (gx, gy) in duplicates:
                    outline = HOI4_NODE_BAD
                self.canvas.create_rectangle(x0, y0, x1, y1, fill=fill, outline=outline,
                                             width=max(1, int((2 if major else 1) * self.canvas_zoom)),
                                             tags="grid")
                if (gx, gy) not in occupied:
                    px = self._scale(TREE_ORIGIN_X + gx * GRID_X)
                    py = self._scale(TREE_ORIGIN_Y + gy * GRID_Y)
                    self._draw_question_icon(
                        px + self._scale((FOCUS_W - FOCUS_ICON_W) / 2),
                        py + self._scale(10),
                        px + self._scale((FOCUS_W + FOCUS_ICON_W) / 2),
                        py + self._scale(10 + FOCUS_ICON_H),
                        strong=False,
                    )
                if major:
                    label = f"{gx},{gy}"
                    self.canvas.create_text(x0 + self._scale(5), y0 + self._scale(4), text=label,
                                            anchor="nw", fill="#615637",
                                            font=font(max(5, int(7 * self.canvas_zoom)), mono=True),
                                            tags="grid")

        ox0, oy0, ox1, oy1 = map(self._scale, self._slot_rect_base(0, 0))
        self.canvas.create_rectangle(ox0, oy0, ox1, oy1, outline=PALETTE.accent_glow,
                                     dash=(5, 5), width=max(1, int(2 * self.canvas_zoom)), tags="grid")

    def _draw_grid(self):
        gx0, gx1, gy0, gy1 = self._tree_grid_bounds()
        self._draw_focus_window_frame(gx0, gx1, gy0, gy1)
        self._draw_slot_grid(gx0, gx1, gy0, gy1)

    def _get_focus_icon_photo(self, icon: str, size: tuple[int, int]) -> object | None:
        icon = _normalise_focus_icon(icon)
        key = (icon, size[0], size[1])
        if key in self.icon_photo_cache:
            return self.icon_photo_cache[key]
        photo = _load_icon_photo(icon, self.icon_paths, size)
        if photo is not None:
            self.icon_photo_cache[key] = photo
        return photo

    def _uses_placeholder_icon(self, node: FocusNode) -> bool:
        icon = _normalise_focus_icon(node.icon or "")
        return icon in {
            "",
            SAFE_FOCUS_ICON,
            "GFX_goal_unknown",
            "GFX_goal_generic_unknown",
            "GFX_focus_question_mark",
        }

    def _draw_question_icon(
        self,
        x0: float,
        y0: float,
        x1: float,
        y1: float,
        *,
        strong: bool,
        selected: bool = False,
    ) -> list[int]:
        fill = "#262417" if strong else "#19190f"
        outline = PALETTE.accent_glow if selected else ("#8e794c" if strong else "#2f2d1c")
        text = "#d8c7a7" if strong else "#38331f"
        items = [
            self.canvas.create_rectangle(x0, y0, x1, y1, fill=fill, outline=outline,
                                         width=max(1, int((2 if strong else 1) * self.canvas_zoom)),
                                         tags="focus_box" if strong else "grid")
        ]
        cx = (x0 + x1) / 2
        cy = (y0 + y1) / 2
        r = min(abs(x1 - x0), abs(y1 - y0)) * (0.34 if strong else 0.24)
        items.append(self.canvas.create_oval(cx - r, cy - r, cx + r, cy + r,
                                             fill="#1a1a11" if strong else "",
                                             outline="#5d5132" if strong else "#292719",
                                             width=max(1, int(self.canvas_zoom)), tags="focus_box" if strong else "grid"))
        if strong:
            for dx, dy in ((0, -1), (1, 0), (0, 1), (-1, 0), (0.7, -0.7), (-0.7, -0.7), (0.7, 0.7), (-0.7, 0.7)):
                items.append(self.canvas.create_line(cx, cy, cx + dx * r * 1.25, cy + dy * r * 1.25,
                                                     fill="#6d5a38", width=max(1, int(self.canvas_zoom)),
                                                     tags="focus_box"))
        items.append(self.canvas.create_text(cx, cy - self._scale(1), text="?",
                                             fill=text,
                                             font=font(max(12, int((30 if strong else 18) * self.canvas_zoom)), "bold"),
                                             tags="focus_box" if strong else "grid"))
        return items

    def _draw_prerequisite_link(self, src: FocusNode, dst: FocusNode):
        px, py = self._node_canvas_xy(src)
        x, y = self._node_canvas_xy(dst)
        sx = px + self._scale(FOCUS_W / 2)
        sy = py + self._scale(FOCUS_H - 2)
        dx = x + self._scale(FOCUS_W / 2)
        dy = y + self._scale(2)
        mid_y = (sy + dy) / 2
        width_shadow = max(3, int(5 * self.canvas_zoom))
        width_gold = max(1, int(2 * self.canvas_zoom))
        self.canvas.create_line(sx, sy, sx, mid_y, dx, mid_y, dx, dy,
                                fill="#070706", width=width_shadow, smooth=True,
                                tags="focus_link")
        self.canvas.create_line(sx, sy, sx, mid_y, dx, mid_y, dx, dy,
                                fill="#b99045", width=width_gold, smooth=True,
                                arrow="last",
                                arrowshape=(int(12 * self.canvas_zoom), int(14 * self.canvas_zoom), int(5 * self.canvas_zoom)),
                                tags="focus_link")

    def _draw_focus_node(self, node: FocusNode, duplicates: set[tuple[int, int]]):
        node.icon = _normalise_focus_icon(node.icon)
        x, y = self._node_canvas_xy(node)
        selected = node is self.selected
        is_duplicate = (node.x, node.y) in duplicates
        has_effects = bool(node.effects and any(e.command.strip() for e in node.effects))
        w = self._scale(FOCUS_W)
        h = self._scale(FOCUS_H)
        icon_w = self._scale(FOCUS_ICON_W)
        icon_h = self._scale(FOCUS_ICON_H)

        if is_duplicate:
            frame = HOI4_NODE_BAD
            body = "#3b1f18"
        elif selected:
            frame = PALETTE.accent_glow
            body = HOI4_NODE_SELECTED
        elif has_effects:
            frame = HOI4_NODE_FRAME
            body = HOI4_NODE_READY
        else:
            frame = HOI4_NODE_FRAME_DARK
            body = HOI4_NODE_LOCKED

        ids: list[int] = []
        shadow = self._scale(5)
        ids.append(self.canvas.create_rectangle(x + shadow, y + shadow, x + w + shadow, y + h + shadow,
                                                fill=HOI4_NODE_SHADOW, outline="", tags="focus_box"))
        ids.append(self.canvas.create_rectangle(x, y, x + w, y + h, fill=body, outline="#080807",
                                                width=max(2, int(4 * self.canvas_zoom)), tags="focus_box"))
        ids.append(self.canvas.create_rectangle(x + self._scale(3), y + self._scale(3),
                                                x + w - self._scale(3), y + h - self._scale(3),
                                                fill="", outline=frame,
                                                width=max(1, int((3 if selected else 2) * self.canvas_zoom)),
                                                tags="focus_box"))

        icon_x0 = x + (w - icon_w) / 2
        icon_y0 = y + self._scale(9)
        icon_x1 = icon_x0 + icon_w
        icon_y1 = icon_y0 + icon_h
        if self._uses_placeholder_icon(node):
            ids.extend(self._draw_question_icon(icon_x0, icon_y0, icon_x1, icon_y1, strong=True, selected=selected))
        else:
            ids.append(self.canvas.create_rectangle(icon_x0, icon_y0, icon_x1, icon_y1,
                                                    fill="#19180f", outline=frame,
                                                    width=max(1, int(2 * self.canvas_zoom)), tags="focus_box"))
            photo = self._get_focus_icon_photo(node.icon, (int(icon_w - self._scale(8)), int(icon_h - self._scale(6))))
            if photo is not None:
                ids.append(self.canvas.create_image((icon_x0 + icon_x1) / 2, (icon_y0 + icon_y1) / 2,
                                                    image=photo, tags="focus_box"))
            else:
                ids.extend(self._draw_question_icon(icon_x0, icon_y0, icon_x1, icon_y1, strong=True, selected=selected))

        title_y0 = y + self._scale(88)
        title_y1 = y + h - self._scale(8)
        ids.append(self.canvas.create_rectangle(x + self._scale(8), title_y0,
                                                x + w - self._scale(8), title_y1,
                                                fill="#111009", outline="#463d26", width=1, tags="focus_box"))
        title = (node.title or node.focus_id).upper()
        ids.append(self.canvas.create_text(x + w / 2, (title_y0 + title_y1) / 2,
                                           text=title, fill="#efe6c9",
                                           font=font(max(6, int(8 * self.canvas_zoom)), "bold"),
                                           width=max(48, w - self._scale(18)), tags="focus_box"))

        coord = f"{node.x},{node.y}"
        ids.append(self.canvas.create_rectangle(x + self._scale(6), y + self._scale(6),
                                                x + self._scale(38), y + self._scale(20),
                                                fill="#0b0b07", outline="#40351f", tags="focus_box"))
        ids.append(self.canvas.create_text(x + self._scale(22), y + self._scale(13), text=coord,
                                           fill="#c8b887", font=font(max(5, int(6 * self.canvas_zoom)), mono=True),
                                           tags="focus_box"))

        effect_count = len([e for e in node.effects if e.command.strip()])
        if effect_count:
            bx = x + w - self._scale(26)
            by = y + self._scale(6)
            ids.append(self.canvas.create_rectangle(bx, by, bx + self._scale(20), by + self._scale(14),
                                                    fill="#6d5a38", outline="#b99045", tags="focus_box"))
            ids.append(self.canvas.create_text(bx + self._scale(10), by + self._scale(7), text=str(effect_count),
                                               fill="#f2ead0", font=font(max(5, int(7 * self.canvas_zoom)), "bold"),
                                               tags="focus_box"))

        if is_duplicate:
            ids.append(self.canvas.create_text(x + w / 2, y - self._scale(14), text="SLOT OCCUPIED",
                                               fill=PALETTE.accent_danger_bright,
                                               font=font(max(6, int(8 * self.canvas_zoom)), "bold"),
                                               tags="focus_box"))

        for item in ids:
            self.focus_item_to_node[item] = node

    def _draw_tree(self):
        self._update_scrollregion()
        self.canvas.delete("all")
        self.focus_item_to_node.clear()
        self._draw_grid()

        lookup = {n.focus_id: n for n in self.doc.nodes}
        for node in self.doc.nodes:
            if node.prerequisite and node.prerequisite in lookup:
                self._draw_prerequisite_link(lookup[node.prerequisite], node)

        duplicates = self._duplicate_positions()
        for node in self.doc.nodes:
            self._draw_focus_node(node, duplicates)
        self.canvas.tag_raise("focus_box")

    def _node_at(self, event) -> FocusNode | None:
        x = self.canvas.canvasx(event.x)
        y = self.canvas.canvasy(event.y)
        for item in reversed(self.canvas.find_overlapping(x, y, x, y)):
            node = self.focus_item_to_node.get(item)
            if node:
                return node
        return None

    def _on_canvas_press(self, event):
        node = self._node_at(event)
        if node:
            self.drag_node = node
            self.drag_start = (self.canvas.canvasx(event.x), self.canvas.canvasy(event.y))
            pointer_x = self._unscale(self.drag_start[0])
            pointer_y = self._unscale(self.drag_start[1])
            node_x, node_y = self._base_node_xy(node)
            self.drag_offset = (pointer_x - node_x, pointer_y - node_y)
            self._select_node(node)
        else:
            self.canvas.scan_mark(event.x, event.y)
            self.drag_node = None

    def _on_canvas_drag(self, event):
        if self.drag_node:
            cx = self._unscale(self.canvas.canvasx(event.x))
            cy = self._unscale(self.canvas.canvasy(event.y))
            left = cx - self.drag_offset[0]
            top = cy - self.drag_offset[1]
            gx = max(self.min_grid, min(self.max_grid, int(round((left - TREE_ORIGIN_X) / GRID_X))))
            gy = max(self.min_grid, min(self.max_grid, int(round((top - TREE_ORIGIN_Y) / GRID_Y))))
            if (gx, gy) != (self.drag_node.x, self.drag_node.y):
                if self._can_move_node_to(self.drag_node, gx, gy):
                    self.drag_node.x = gx
                    self.drag_node.y = gy
                    self.dirty = True
                    self._draw_tree()
                    self._render_inspector()
                    self._status(f"{self.drag_node.focus_id} placed at HOI4 slot x={gx}, y={gy}.")
                else:
                    self._status(f"Slot x={gx}, y={gy} is occupied. Move the other focus first.", error=True)
        else:
            self.canvas.scan_dragto(event.x, event.y, gain=1)

    def _on_canvas_release(self, _event):
        self.drag_node = None
        self.drag_offset = (0.0, 0.0)

    def _clear_selection(self):
        self.selected = None
        self._draw_tree()
        self._show_empty_inspector()

    def _select_node(self, node: FocusNode):
        self.selected = node
        self._draw_tree()
        self._render_inspector()

    def _next_open_grid_position(self) -> tuple[int, int]:
        occupied = self._occupied_positions()
        if self.selected:
            start_x = self.selected.x
            start_y = self.selected.y + 1
        elif self.doc.nodes:
            start_x = 0
            start_y = max(n.y for n in self.doc.nodes) + 1
        else:
            start_x = 0
            start_y = 0
        start_x = max(self.min_grid, min(self.max_grid, start_x))
        start_y = max(self.min_grid, min(self.max_grid, start_y))
        if (start_x, start_y) not in occupied:
            return start_x, start_y

        for radius in range(1, 18):
            for dy in range(-radius, radius + 1):
                for dx in range(-radius, radius + 1):
                    if abs(dx) != radius and abs(dy) != radius:
                        continue
                    gx = max(self.min_grid, min(self.max_grid, start_x + dx))
                    gy = max(self.min_grid, min(self.max_grid, start_y + dy))
                    if (gx, gy) not in occupied:
                        return gx, gy
        for gy in range(0, self.max_grid + 1):
            for gx in range(self.min_grid, self.max_grid + 1):
                if (gx, gy) not in occupied:
                    return gx, gy
        return start_x, start_y

    def _new_focus(self):
        base = f"{self.choice.tag}_new_focus"
        existing = {n.focus_id for n in self.doc.nodes}
        idx = 1
        while f"{base}_{idx}" in existing:
            idx += 1
        x, y = self._next_open_grid_position()
        node = FocusNode(f"{base}_{idx}", "New Focus", "Describe what this focus does.", x, y)
        self.doc.nodes.append(node)
        self.dirty = True
        self._select_node(node)
        self.after_idle(lambda n=node: self._center_tree_view(n))
        self._status(f"New focus added at the next open HOI4 slot: x={x}, y={y}.")

    def _clear_inspector(self):
        for child in self.inspect_body.winfo_children():
            child.destroy()

    def _show_empty_inspector(self):
        self._clear_inspector()
        tk.Label(self.inspect_body, text="Click a focus to edit it.\nUse NEW FOCUS to create one.",
                 bg=PALETTE.bg_panel, fg=PALETTE.text_dim, font=font(10), justify="left").pack(anchor="nw", padx=8, pady=18)
        HelpBox(
            self.inspect_body,
            "No focus selected",
            "Create or click a focus first. Focus IDs must stay unique inside the tree and should use the country tag as a prefix.",
            bg=PALETTE.bg_panel,
            wraplength=320,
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
            add_tooltip(text, f"Edit {label}. This text is written to focus localisation or generated script.")
            def changed(_e=None):
                callback(text.get("1.0", "end-1c"))
            text.bind("<KeyRelease>", changed)
            return text
        var = tk.StringVar(value=value)
        entry = dark_entry(row, textvariable=var)
        entry.pack(fill="x", ipady=3)
        add_tooltip(entry, f"Edit {label}. Save writes this value into the generated focus tree.")
        var.trace_add("write", lambda *_: callback(var.get()))
        return entry

    def _render_inspector(self):
        self._clear_inspector()
        node = self.selected
        if not node:
            self._show_empty_inspector()
            return

        tk.Label(self.inspect_body, text=node.focus_id, bg=PALETTE.bg_panel, fg=PALETTE.text_primary,
                 font=font(12, "bold"), wraplength=360, justify="left").pack(fill="x", padx=8, pady=(0, 8))

        def update_id(v: str):
            clean = re.sub(r"[^A-Za-z0-9_\.\-]", "_", v.strip())
            if clean and node.focus_id != clean:
                old = node.focus_id
                node.focus_id = clean
                for other in self.doc.nodes:
                    if other.prerequisite == old:
                        other.prerequisite = clean
                self.dirty = True
                self._draw_tree()
        self._field("Focus ID", node.focus_id, update_id)
        self._field("Title", node.title, lambda v: self._update_node(node, "title", v))
        self._field("Description", node.description, lambda v: self._update_node(node, "description", v), multiline=True)
        self._field("X", str(node.x), lambda v: self._set_int(node, "x", v, self.min_grid, self.max_grid))
        self._field("Y", str(node.y), lambda v: self._set_int(node, "y", v, self.min_grid, self.max_grid))
        self._field("Duration days (completion length)", str(_duration_days_from_cost(node.cost)), lambda v: self._set_duration_days(node, v))
        self._field("HOI4 cost / weeks", str(node.cost), lambda v: self._set_int(node, "cost", v, 0, 521))

        icon_panel = tk.Frame(self.inspect_body, bg=PALETTE.bg_panel_alt, padx=8, pady=8)
        icon_panel.pack(fill="x", padx=8, pady=8)
        tk.Label(icon_panel, text="ICON", bg=PALETTE.bg_panel_alt, fg=PALETTE.text_secondary,
                 font=font(8, "bold")).pack(anchor="w")
        tk.Label(icon_panel, text=node.icon, bg=PALETTE.bg_panel_alt, fg=PALETTE.text_primary,
                 font=font(8), wraplength=330, justify="left").pack(fill="x", pady=(3, 6))
        preview_row = tk.Frame(icon_panel, bg=PALETTE.bg_panel_alt)
        preview_row.pack(fill="x", pady=(0, 8))
        preview = tk.Canvas(preview_row, width=96, height=58, bg="#211d14", highlightthickness=1,
                            highlightbackground=PALETTE.border)
        preview.pack(side="left")
        photo = self._get_focus_icon_photo(node.icon, (86, 50))
        if photo is not None and not self._uses_placeholder_icon(node):
            preview.create_image(48, 29, image=photo)
        else:
            preview.create_rectangle(8, 5, 88, 53, fill="#262417", outline="#8e794c", width=2)
            preview.create_oval(28, 12, 68, 52, fill="#1a1a11", outline="#5d5132")
            preview.create_text(48, 30, text="?", fill="#d8c7a7", font=font(24, "bold"))
        tk.Label(preview_row, text="The canvas uses the same question-mark placeholder for new or missing icons.",
                 bg=PALETTE.bg_panel_alt, fg=PALETTE.text_dim, font=font(8), wraplength=220,
                 justify="left").pack(side="left", padx=(10, 0), fill="x", expand=True)
        FancyButton(icon_panel, text="CHOOSE IN-GAME ICON", command=self._open_icon_picker,
                    bg=PALETTE.bg_panel_alt, fg=PALETTE.text_primary, hover_bg=PALETTE.border_bright,
                    border_color=PALETTE.border_bright, height_px=32, font_size=8,
                    min_width_px=180).pack(anchor="w")

        prereq_values = [""] + [n.focus_id for n in self.doc.nodes if n is not node]
        pre_panel = tk.Frame(self.inspect_body, bg=PALETTE.bg_panel, padx=8)
        pre_panel.pack(fill="x", pady=5)
        tk.Label(pre_panel, text="PREREQUISITE", bg=PALETTE.bg_panel, fg=PALETTE.text_secondary,
                 font=font(8, "bold")).pack(anchor="w")
        pre_var = tk.StringVar(value=node.prerequisite)
        pre_box = ttk.Combobox(pre_panel, textvariable=pre_var, values=prereq_values, style="StateForge.TCombobox")
        pre_box.pack(fill="x", pady=(3, 0))
        add_tooltip(pre_box, "Pick the focus that must complete before this focus unlocks. Blank means no prerequisite.")
        pre_var.trace_add("write", lambda *_: self._update_node(node, "prerequisite", pre_var.get()))

        tk.Frame(self.inspect_body, bg=PALETTE.border, height=1).pack(fill="x", padx=8, pady=10)
        self._build_available_editor(node)
        tk.Frame(self.inspect_body, bg=PALETTE.border, height=1).pack(fill="x", padx=8, pady=10)
        self._build_effects_editor(node)

        FancyButton(self.inspect_body, text="DELETE FOCUS", command=self._delete_selected,
                    bg="#4a2119", fg=PALETTE.accent_danger_bright, hover_bg="#5d2a1f",
                    border_color=PALETTE.accent_danger, height_px=36, font_size=9,
                    min_width_px=140).pack(fill="x", padx=8, pady=(10, 4))

    def _build_available_editor(self, node: FocusNode):
        panel = tk.Frame(self.inspect_body, bg=PALETTE.bg_panel_alt, padx=8, pady=8)
        panel.pack(fill="x", padx=8, pady=6)
        tk.Label(panel, text=f"AVAILABLE / UNLOCK CONDITIONS (MAX {MAX_FOCUS_AVAILABLE_CONDITIONS})",
                 bg=PALETTE.bg_panel_alt, fg=PALETTE.text_secondary,
                 font=font(8, "bold")).pack(anchor="w", pady=(0, 6))

        for i in range(MAX_FOCUS_AVAILABLE_CONDITIONS):
            condition = node.available[i] if i < len(node.available) else FocusCondition("", "")
            row = tk.Frame(panel, bg=PALETTE.bg_panel_alt)
            row.pack(fill="x", pady=4)
            tk.Label(row, text=f"#{i+1}", bg=PALETTE.bg_panel_alt, fg=PALETTE.text_dim,
                     font=font(8, "bold"), width=3).pack(side="left")
            type_var = tk.StringVar(value=condition.condition_type)
            value_var = tk.StringVar(value=condition.value)
            combo = ttk.Combobox(row, textvariable=type_var, values=FOCUS_AVAILABLE_TYPES,
                                 style="StateForge.TCombobox", width=22)
            combo.pack(side="left", padx=(4, 4))
            add_tooltip(combo, "Choose the unlock condition type for this focus.")
            val_entry = dark_entry(row, textvariable=value_var, width=14)
            val_entry.pack(side="left", fill="x", expand=True, ipady=2)
            add_tooltip(val_entry, "Value for the selected unlock condition.")
            if self.start_date_values:
                date_box = ttk.Combobox(row, values=self.start_date_values, style="StateForge.TCombobox",
                                        width=10, state="readonly")
                date_box.pack(side="left", padx=(4, 0))
                date_box.bind("<<ComboboxSelected>>", lambda _e, box=date_box, vv=value_var: vv.set(box.get()))

            help_lbl = tk.Label(panel, text=FOCUS_AVAILABLE_HELP.get(condition.condition_type, ""),
                                bg=PALETTE.bg_panel_alt, fg=PALETTE.text_dim,
                                font=font(7), wraplength=340, justify="left")
            help_lbl.pack(fill="x", pady=(0, 2))

            def sync(idx=i, tv=type_var, vv=value_var):
                self._set_available_condition(idx, tv.get(), vv.get())

            def on_pick(_e=None, tv=type_var, vv=value_var, idx=i, hl=help_lbl):
                defaults = {
                    "has_war": "yes",
                    "has_war_with": "GER",
                    "not_at_war": "yes",
                    "date_after": "1939.1.1",
                    "has_country_flag": f"{self.doc.tag}_chain_flag",
                    "has_global_flag": f"{self.doc.tag}_global_chain_flag",
                    "controls_state": "10",
                    "owns_state": "10",
                    "custom_trigger_text": "always = yes",
                }
                if not vv.get().strip():
                    vv.set(defaults.get(tv.get(), ""))
                hl.config(text=FOCUS_AVAILABLE_HELP.get(tv.get().strip(), ""))
                self._set_available_condition(idx, tv.get(), vv.get())

            combo.bind("<<ComboboxSelected>>", on_pick)
            type_var.trace_add("write", lambda *_args, s=sync: s())
            value_var.trace_add("write", lambda *_args, s=sync: s())

        tk.Label(panel, text="These write into available = { }, so they gate whether the focus can be started.",
                 bg=PALETTE.bg_panel_alt, fg=PALETTE.text_dim, font=font(8), wraplength=340,
                 justify="left").pack(fill="x", pady=(6, 0))

    def _build_effects_editor(self, node: FocusNode):
        panel = tk.Frame(self.inspect_body, bg=PALETTE.bg_panel_alt, padx=8, pady=8)
        panel.pack(fill="x", padx=8, pady=6)
        tk.Label(panel, text=f"COMPLETION EFFECTS (MAX {MAX_FOCUS_EFFECTS})", bg=PALETTE.bg_panel_alt,
                 fg=PALETTE.text_secondary, font=font(8, "bold")).pack(anchor="w", pady=(0, 6))

        for i in range(MAX_FOCUS_EFFECTS):
            effect = node.effects[i] if i < len(node.effects) else FocusEffect("", "")
            row = tk.Frame(panel, bg=PALETTE.bg_panel_alt)
            row.pack(fill="x", pady=4)
            tk.Label(row, text=f"#{i+1}", bg=PALETTE.bg_panel_alt, fg=PALETTE.text_dim,
                     font=font(8, "bold"), width=3).pack(side="left")
            command_var = tk.StringVar(value=effect.command)
            value_var = tk.StringVar(value=effect.value)
            combo_values = [cmd for _label, cmd, _default in EFFECT_CATALOG]
            combo = ttk.Combobox(row, textvariable=command_var, values=combo_values, style="StateForge.TCombobox", width=22)
            combo.pack(side="left", padx=(4, 4))
            val_entry = dark_entry(row, textvariable=value_var, width=14)
            val_entry.pack(side="left", fill="x", expand=True, ipady=2)

            def sync(idx=i, cv=command_var, vv=value_var):
                self._set_effect(idx, cv.get(), vv.get())

            help_lbl = tk.Label(row, text="", bg=PALETTE.bg_panel_alt, fg=PALETTE.text_dim,
                                font=font(7), wraplength=340, justify="left")
            help_lbl.pack(fill="x", pady=(2, 0))

            def on_pick(_e=None, cv=command_var, vv=value_var, idx=i, hl=help_lbl):
                for _label, cmd, default in EFFECT_CATALOG:
                    if cmd == cv.get():
                        if not vv.get().strip():
                            vv.set(default)
                        hl.config(text=EFFECT_HELP.get(cmd, ""))
                        break
                else:
                    hl.config(text="")
                self._set_effect(idx, cv.get(), vv.get())

            def on_key_release(cv=command_var, hl=help_lbl):
                hl.config(text=EFFECT_HELP.get(cv.get().strip(), ""))

            combo.bind("<<ComboboxSelected>>", on_pick)
            combo.bind("<KeyRelease>", lambda _e, f=on_key_release: f())
            command_var.trace_add("write", lambda *_args, s=sync: s())
            value_var.trace_add("write", lambda *_args, s=sync: s())

        tk.Label(panel, text="Tip: values can be plain numbers or full HOI4 blocks like { target = GER type = annex_everything }.",
                 bg=PALETTE.bg_panel_alt, fg=PALETTE.text_dim, font=font(8), wraplength=340,
                 justify="left").pack(fill="x", pady=(6, 0))

    def _set_effect(self, idx: int, command: str, value: str):
        node = self.selected
        if not node:
            return
        while len(node.effects) <= idx:
            node.effects.append(FocusEffect("", ""))
        node.effects[idx] = FocusEffect(command.strip(), value.strip())
        node.effects = [e for e in node.effects[:MAX_FOCUS_EFFECTS] if e.command.strip() or e.value.strip()]
        self.dirty = True

    def _set_available_condition(self, idx: int, condition_type: str, value: str):
        node = self.selected
        if not node:
            return
        while len(node.available) <= idx:
            node.available.append(FocusCondition("", ""))
        node.available[idx] = FocusCondition(condition_type.strip(), value.strip())
        node.available = [
            c for c in node.available[:MAX_FOCUS_AVAILABLE_CONDITIONS]
            if c.condition_type.strip() or c.value.strip()
        ]
        self.dirty = True

    def _set_duration_days(self, node: FocusNode, value: str):
        cost = _cost_from_duration_days(value)
        if node.cost != cost:
            node.cost = cost
            self.dirty = True
            self._draw_tree()

    def _update_node(self, node: FocusNode, attr: str, value):
        setattr(node, attr, value)
        self.dirty = True
        if attr in {"title", "description", "prerequisite"}:
            self._draw_tree()

    def _set_int(self, node: FocusNode, attr: str, value: str, low: int, high: int):
        try:
            parsed = int(str(value).strip())
        except ValueError:
            return
        parsed = max(low, min(high, parsed))
        if attr in {"x", "y"}:
            target_x = parsed if attr == "x" else node.x
            target_y = parsed if attr == "y" else node.y
            if (target_x, target_y) != (node.x, node.y) and not self._can_move_node_to(node, target_x, target_y):
                self._status(f"Slot x={target_x}, y={target_y} is occupied. Pick an empty HOI4 focus slot.", error=True)
                self.after_idle(self._render_inspector)
                return
        if getattr(node, attr) != parsed:
            setattr(node, attr, parsed)
            self.dirty = True
            self._draw_tree()

    def _open_icon_picker(self):
        node = self.selected
        if not node:
            return
        IconPicker(self, self.icons, node.icon, lambda icon: self._set_icon(node, icon), icon_paths=self.icon_paths)

    def _set_icon(self, node: FocusNode, icon: str):
        requested = _normalise_focus_icon(icon)
        safe_icon = _safe_focus_icon(requested, self.game_root, self.mod_root)
        node.icon = safe_icon
        self.dirty = True
        self._draw_tree()
        self._render_inspector()
        if safe_icon != requested:
            self._status(
                f"{requested} has no focus shine sprite, so StateForge used {safe_icon} instead.",
                error=True,
            )

    def _repair_unsafe_focus_icons(self) -> list[tuple[str, str, str]]:
        replacements: list[tuple[str, str, str]] = []
        for node in self.doc.nodes:
            requested = _normalise_focus_icon(node.icon)
            safe_icon = _safe_focus_icon(requested, self.game_root, self.mod_root)
            if safe_icon != requested:
                node.icon = safe_icon
                replacements.append((node.focus_id, requested, safe_icon))
        return replacements

    def _delete_selected(self):
        node = self.selected
        if not node:
            return
        if not messagebox.askyesno("Delete Focus", f"Delete {node.focus_id}?"):
            return
        self.doc.nodes = [n for n in self.doc.nodes if n is not node]
        for other in self.doc.nodes:
            if other.prerequisite == node.focus_id:
                other.prerequisite = ""
        self.selected = None
        self.dirty = True
        self._draw_tree()
        self._show_empty_inspector()
        self._status("Focus deleted.")

    def _open_live_code(self):
        """Open a live Clausewitz code viewer showing the generated focus tree."""
        win = tk.Toplevel(self)
        win.configure(bg=PALETTE.bg_void)
        win.geometry("900x700")
        win.minsize(640, 440)
        apply_window_chrome(win, f"LIVE CODE // {self.choice.tag} Focus Tree")
        tk.Frame(win, bg=PALETTE.accent, height=3).pack(fill="x")
        top = tk.Frame(win, bg=PALETTE.bg_void, padx=16, pady=10)
        top.pack(fill="x")
        tk.Label(top, text="LIVE CLAUSEWITZ SCRIPT VIEWER", bg=PALETTE.bg_void, fg=PALETTE.text_primary,
                 font=font(13, "bold")).pack(side="left")

        btn_row = tk.Frame(win, bg=PALETTE.bg_panel, padx=10, pady=6)
        btn_row.pack(fill="x")
        tab_var = tk.StringVar(value="focus")

        def show_tab(tab):
            tab_var.set(tab)
            refresh()

        for tab_name, tab_key in [("Focus Tree", "focus"), ("Localisation", "loc")]:
            FancyButton(btn_row, text=tab_name, command=lambda k=tab_key: show_tab(k),
                        bg=PALETTE.bg_panel_alt, fg=PALETTE.text_primary, hover_bg=PALETTE.border_bright,
                        border_color=PALETTE.border_bright, height_px=30, font_size=9, min_width_px=130
                        ).pack(side="left", padx=(0, 6))
        FancyButton(btn_row, text="↻ REFRESH", command=lambda: refresh(),
                    bg="#26391f", fg=PALETTE.accent_good_bright, hover_bg="#314b29",
                    border_color=PALETTE.accent_good, height_px=30, font_size=9, min_width_px=100
                    ).pack(side="right")

        wrap = tk.Frame(win, bg=PALETTE.border)
        wrap.pack(fill="both", expand=True, padx=10, pady=(4, 10))
        wrap.grid_rowconfigure(0, weight=1)
        wrap.grid_columnconfigure(0, weight=1)
        text = tk.Text(wrap, bg="#211d14", fg="#efe6c9", insertbackground=PALETTE.accent,
                       relief="flat", borderwidth=0, highlightthickness=0,
                       font=font(10, mono=True), wrap="none")
        vscroll = ttk.Scrollbar(wrap, orient="vertical", command=text.yview, style="StateForge.Vertical.TScrollbar")
        hscroll = ttk.Scrollbar(wrap, orient="horizontal", command=text.xview, style="StateForge.Horizontal.TScrollbar")
        text.configure(yscrollcommand=vscroll.set, xscrollcommand=hscroll.set)
        text.grid(row=0, column=0, sticky="nsew", padx=1, pady=1)
        vscroll.grid(row=0, column=1, sticky="ns")
        hscroll.grid(row=1, column=0, sticky="ew")

        text.tag_configure("comment",  foreground="#7fa05a")
        text.tag_configure("key",      foreground="#d8c7a7")
        text.tag_configure("string",   foreground="#aeb878")
        text.tag_configure("number",   foreground="#d0aa58")
        text.tag_configure("brace",    foreground="#d0aa58")
        text.tag_configure("tag_val",  foreground="#b35a3c")
        text.tag_configure("loc_key",  foreground="#d0aa58")

        import re as _re

        def _line_col(full: str, idx: int) -> str:
            before = full[:idx]
            line = before.count("\n") + 1
            col = len(before) - (before.rfind("\n") + 1)
            return f"{line}.{col}"

        def apply_highlights(content: str):
            for tag in ("comment", "key", "string", "number", "brace", "tag_val", "loc_key"):
                text.tag_remove(tag, "1.0", "end")
            for m in _re.finditer(r"#.*", content):
                text.tag_add("comment", _line_col(content, m.start()), _line_col(content, m.end()))
            for m in _re.finditer(r"\b([A-Za-z_][A-Za-z0-9_]*)\s*=", content):
                text.tag_add("key", _line_col(content, m.start(1)), _line_col(content, m.end(1)))
            for m in _re.finditer(r"\"[^\"]*\"", content):
                text.tag_add("string", _line_col(content, m.start()), _line_col(content, m.end()))
            for m in _re.finditer(r"\b\d+\.?\d*\b", content):
                text.tag_add("number", _line_col(content, m.start()), _line_col(content, m.end()))
            for m in _re.finditer(r"[{}]", content):
                text.tag_add("brace", _line_col(content, m.start()), _line_col(content, m.end()))
            for m in _re.finditer(r"\b([A-Z]{2,4})\b", content):
                text.tag_add("tag_val", _line_col(content, m.start()), _line_col(content, m.end()))

        def refresh():
            try:
                tab = tab_var.get()
                if tab == "focus":
                    code = build_focus_text(self.doc)
                else:
                    lines = ["l_english:"]
                    for node in self.doc.nodes:
                        loc_id = node.focus_id
                        lines.append(f' {loc_id}: 0 "{node.title}"')
                        lines.append(f' {loc_id}_desc: 0 "{node.description}"')
                    code = "\n".join(lines)
                text.configure(state="normal")
                text.delete("1.0", "end")
                text.insert("1.0", code)
                apply_highlights(code)
                text.configure(state="disabled")
            except Exception as exc:
                text.configure(state="normal")
                text.delete("1.0", "end")
                text.insert("1.0", f"# Error generating code:\n# {type(exc).__name__}: {exc}")
                text.configure(state="disabled")

        refresh()
        bring_to_front(win)

    def _validate(self) -> list[str]:
        issues = []
        if not _tag_ok(self.doc.tag):
            issues.append("Country tag is not a valid HOI4-style tag.")
        if _is_shared_branch_file(self.doc.file_path):
            issues.append(f"Refusing to save country tree into shared/branch file: {self.doc.file_path.name}")
        seen = set()
        occupied: dict[tuple[int, int], str] = {}
        for node in self.doc.nodes:
            if not node.focus_id:
                issues.append("A focus has an empty ID.")
            if node.focus_id in seen:
                issues.append(f"Duplicate focus ID: {node.focus_id}")
            seen.add(node.focus_id)
            pos = (node.x, node.y)
            if pos in occupied:
                issues.append(f"{node.focus_id} overlaps {occupied[pos]} at HOI4 slot x={node.x}, y={node.y}.")
            else:
                occupied[pos] = node.focus_id
            if not re.fullmatch(r"[A-Za-z0-9_\.\-]+", node.focus_id or ""):
                issues.append(f"Focus ID has invalid characters: {node.focus_id}")
            if (node.icon or "").endswith("_shine"):
                issues.append(f"{node.focus_id} uses a _shine icon. Pick the base icon instead.")
            if len(node.effects) > MAX_FOCUS_EFFECTS:
                issues.append(f"{node.focus_id} has more than {MAX_FOCUS_EFFECTS} effects.")
            for effect in node.effects:
                if bool(effect.command.strip()) != bool(effect.value.strip()):
                    issues.append(f"{node.focus_id} has an incomplete effect row.")
                bad_cmd = effect.command.strip()
                if bad_cmd in HOI4_INVALID_EFFECTS:
                    issues.append(f"{node.focus_id} uses invalid effect '{bad_cmd}'; correct form: {HOI4_INVALID_EFFECTS[bad_cmd]}")
                # Check for placeholder values in effects
                for ph in detect_placeholder_values(f"{bad_cmd} = {effect.value}"):
                    issues.append(f"{node.focus_id} effect contains unfilled placeholder '{ph}' — replace before saving.")
            if len(node.available) > MAX_FOCUS_AVAILABLE_CONDITIONS:
                issues.append(f"{node.focus_id} has more than {MAX_FOCUS_AVAILABLE_CONDITIONS} available conditions.")
            for condition in node.available:
                kind = condition.condition_type.strip()
                value = condition.value.strip()
                if bool(kind) != bool(value):
                    issues.append(f"{node.focus_id} has an incomplete available/unlock condition row.")
                if kind and kind not in FOCUS_AVAILABLE_TYPES:
                    issues.append(f"{node.focus_id} has unknown available condition '{kind}'.")
                if kind == "date_after" and value and not validate_date(value):
                    issues.append(f"{node.focus_id} has invalid unlock date '{value}'. Use YYYY.M.D like 1939.1.1.")
                if kind == "has_war_with" and value and not re.fullmatch(r"[A-Z0-9_]{2,4}", value.upper()):
                    issues.append(f"{node.focus_id} has invalid war target tag '{value}'.")
                if kind in {"controls_state", "owns_state"} and value and not re.search(r"\d+", value):
                    issues.append(f"{node.focus_id} state condition needs a numeric state ID.")
                for ph in detect_placeholder_values(f"{kind} = {value}"):
                    issues.append(f"{node.focus_id} available condition contains unfilled placeholder '{ph}' — replace before saving.")
            if node.prerequisite and node.prerequisite not in seen and node.prerequisite not in {n.focus_id for n in self.doc.nodes}:
                issues.append(f"{node.focus_id} has a missing prerequisite: {node.prerequisite}")
        return issues

    def _validate_show(self):
        issues = self._validate()
        if issues:
            self._status("Validation found issues: " + "; ".join(issues), error=True)
            messagebox.showwarning("Validation Issues", "\n".join(f"• {i}" for i in issues))
        else:
            self._status("Validation passed. No obvious StateForge focus-tree issues found.")
            messagebox.showinfo("Validation Passed", "No obvious StateForge focus-tree issues found.")

    def _save_tree(self):
        icon_replacements = self._repair_unsafe_focus_icons()
        if icon_replacements:
            self.dirty = True
            self._draw_tree()
        issues = self._validate()
        if issues:
            self._status("Cannot save yet: " + "; ".join(issues), error=True)
            messagebox.showwarning("Fix Before Saving", "\n".join(f"• {i}" for i in issues))
            return
        try:
            self.doc.file_path.parent.mkdir(parents=True, exist_ok=True)
            for node in self.doc.nodes:
                node.icon = _normalise_focus_icon(node.icon)
            if self.doc.file_path.exists():
                safe_backup_file(self.doc.file_path, self.mod_root, label="focus_save")
            written_text = build_focus_text(self.doc)
            syntax_issues = validate_focus_tree_text(written_text, self.doc.tag)
            if syntax_issues:
                raise ValueError("Generated focus tree failed validation: " + "; ".join(syntax_issues))
            _write_text(self.doc.file_path, written_text)
            saved_text = _read_text(self.doc.file_path)
            saved_issues = validate_focus_tree_text(saved_text, self.doc.tag)
            if saved_issues:
                raise ValueError("Saved focus tree failed validation: " + "; ".join(saved_issues))
            reloaded = parse_focus_file(self.doc.file_path, self.doc.tag, self.game_root, self.mod_root)
            saved_ids = {n.focus_id for n in reloaded.nodes}
            missing_after_save = [n.focus_id for n in self.doc.nodes if n.focus_id not in saved_ids]
            if missing_after_save:
                raise ValueError("Save verification failed; missing after reload: " + ", ".join(missing_after_save))
            upsert_focus_localisation(self.mod_root / LOCALISATION_REL, self.doc.nodes)
        except Exception as exc:  # noqa: BLE001
            log_exception("Saving focus tree", exc)
            self._status(f"Save failed: {type(exc).__name__}: {exc}", error=True)
            messagebox.showerror("Save Failed", f"{type(exc).__name__}: {exc}\n\nSee stateforge_error.log for details.")
            return
        self.dirty = False
        note = ""
        if icon_replacements:
            shown = ", ".join(f"{fid}: {old}->{new}" for fid, old, new in icon_replacements[:4])
            note = f"\nAuto-repaired unsafe focus icons: {shown}"
        self._status(f"Saved focus tree and localisation.\n{self.doc.file_path}\n{self.mod_root / LOCALISATION_REL}{note}")
        messagebox.showinfo("Saved", f"Focus tree written to:\n{self.doc.file_path}\n\nLocalisation updated:\n{self.mod_root / LOCALISATION_REL}")



class NationalSpiritDialog(tk.Toplevel):
    def __init__(
        self,
        parent,
        game_root: Path,
        mod_root: Path,
        choice: CountryChoice,
        on_created: Callable[[tuple[Path, Path, Path]], None] | None = None,
        initial_idea_id: str | None = None,
    ):
        super().__init__(parent)
        self.game_root = game_root
        self.mod_root = mod_root
        self.choice = choice
        self.on_created = on_created
        self.effect_rows: list[tuple[tk.StringVar, tk.StringVar]] = []
        self.icons, self.icon_paths = scan_idea_icon_assets(game_root, mod_root)
        self.permanent_var = tk.BooleanVar(value=True)
        self.days_var = tk.StringVar(value="365")
        existing = set(_starting_ideas(game_root, mod_root, choice.tag))
        idx = 1
        while f"{choice.tag}_stateforge_spirit_{idx}" in existing:
            idx += 1
        self.initial_idea_id = initial_idea_id
        self.initial_icon, self.initial_effects = _read_stateforge_spirit_definition(mod_root, initial_idea_id) if initial_idea_id else (SAFE_IDEA_ICON, [])
        self.idea_id_var = tk.StringVar(value=initial_idea_id or f"{choice.tag}_stateforge_spirit_{idx}")
        self.name_var = tk.StringVar(value=_idea_name(initial_idea_id, parent.loc_cache) if initial_idea_id and hasattr(parent, "loc_cache") else "New National Spirit")
        if initial_idea_id and hasattr(parent, "loc_cache"):
            self.initial_desc = parent.loc_cache.get(f"{initial_idea_id}_desc", "Describe what this national spirit does.")
        else:
            self.initial_desc = "Describe what this national spirit does."
        self.icon_var = tk.StringVar(value=self.initial_icon)
        apply_window_chrome(self, f"{'EDIT' if initial_idea_id else 'ADD'} NATIONAL SPIRIT // {choice.tag}")
        style_stateforge_ttk(self)
        self.geometry("760x760")
        self.minsize(660, 620)
        self._build_ui()
        bring_to_front(self)

    def _build_ui(self):
        tk.Frame(self, bg=PALETTE.accent, height=3).pack(fill="x")
        body = tk.Frame(self, bg=PALETTE.bg_void, padx=18, pady=16)
        body.pack(fill="both", expand=True)
        action = "Edit" if self.initial_idea_id else "Add"
        SectionHeader(body, f"{action} national spirit for {self.choice.tag}", bg=PALETTE.bg_void).pack(fill="x", pady=(0, 10))
        tk.Label(body, text="Creates or updates a country idea, localisation, and the country's starting history entry.",
                 bg=PALETTE.bg_void, fg=PALETTE.text_dim, font=font(8), anchor="w").pack(fill="x", pady=(0, 10))

        form = tk.Frame(body, bg=PALETTE.bg_panel, padx=12, pady=12)
        form.pack(fill="both", expand=True)
        self._entry(form, "Idea ID", self.idea_id_var)
        self._entry(form, "Name", self.name_var)
        tk.Label(form, text="DESCRIPTION", bg=PALETTE.bg_panel, fg=PALETTE.text_secondary,
                 font=font(8, "bold")).pack(anchor="w", pady=(8, 3))
        self.desc_text = tk.Text(form, height=4, bg=PALETTE.bg_panel_alt, fg=PALETTE.text_primary,
                                 insertbackground=PALETTE.accent, relief="flat", highlightthickness=1,
                                 highlightbackground=PALETTE.border, highlightcolor=PALETTE.accent,
                                 font=font(9), wrap="word")
        self.desc_text.insert("1.0", self.initial_desc)
        self.desc_text.pack(fill="x")

        icon_panel = tk.Frame(form, bg=PALETTE.bg_panel_alt, padx=8, pady=8)
        icon_panel.pack(fill="x", pady=10)
        tk.Label(icon_panel, text="GFX ICON", bg=PALETTE.bg_panel_alt, fg=PALETTE.text_secondary,
                 font=font(8, "bold")).pack(anchor="w")
        self.icon_label = tk.Label(icon_panel, textvariable=self.icon_var, bg=PALETTE.bg_panel_alt,
                                   fg=PALETTE.text_primary, font=font(8), wraplength=560, justify="left")
        self.icon_label.pack(fill="x", pady=(3, 6))
        FancyButton(icon_panel, text="CHOOSE GFX ICON", command=self._choose_icon,
                    bg=PALETTE.bg_panel_alt, fg=PALETTE.text_primary, hover_bg=PALETTE.border_bright,
                    border_color=PALETTE.border_bright, height_px=32, font_size=8,
                    min_width_px=160).pack(anchor="w")

        expire = tk.Frame(form, bg=PALETTE.bg_panel)
        expire.pack(fill="x", pady=(2, 8))
        tk.Checkbutton(expire, text="Permanent starting spirit", variable=self.permanent_var,
                       bg=PALETTE.bg_panel, fg=PALETTE.text_primary, selectcolor=PALETTE.bg_field,
                       activebackground=PALETTE.bg_panel, activeforeground=PALETTE.text_primary,
                       font=font(9)).pack(side="left")
        tk.Label(expire, text="Days if timed:", bg=PALETTE.bg_panel, fg=PALETTE.text_secondary,
                 font=font(9)).pack(side="left", padx=(16, 6))
        dark_entry(expire, textvariable=self.days_var, width=8).pack(side="left", ipady=2)

        effects = tk.Frame(form, bg=PALETTE.bg_panel_alt, padx=8, pady=8)
        effects.pack(fill="x", pady=(4, 8))
        tk.Label(effects, text="MODIFIERS / EFFECTS (MAX 5)", bg=PALETTE.bg_panel_alt,
                 fg=PALETTE.text_secondary, font=font(8, "bold")).pack(anchor="w", pady=(0, 6))
        combo_values = [m for _label, m, _default in IDEA_MODIFIER_CATALOG]
        for i in range(5):
            row = tk.Frame(effects, bg=PALETTE.bg_panel_alt)
            row.pack(fill="x", pady=3)
            tk.Label(row, text=f"#{i+1}", bg=PALETTE.bg_panel_alt, fg=PALETTE.text_dim,
                     font=font(8, "bold"), width=3).pack(side="left")
            initial_effect = self.initial_effects[i] if i < len(self.initial_effects) else None
            mod_var = tk.StringVar(value=initial_effect.modifier if initial_effect else "")
            val_var = tk.StringVar(value=initial_effect.value if initial_effect else "")
            combo = ttk.Combobox(row, textvariable=mod_var, values=combo_values,
                                 style="StateForge.TCombobox", width=30)
            combo.pack(side="left", padx=(4, 4))
            dark_entry(row, textvariable=val_var, width=16).pack(side="left", fill="x", expand=True, ipady=2)
            def on_pick(_e=None, mv=mod_var, vv=val_var):
                for _label, modifier, default in IDEA_MODIFIER_CATALOG:
                    if modifier == mv.get() and not vv.get().strip():
                        vv.set(default)
                        break
            combo.bind("<<ComboboxSelected>>", on_pick)
            self.effect_rows.append((mod_var, val_var))

        FancyButton(form, text="WRITE NATIONAL SPIRIT", command=self._save,
                    bg="#26391f", fg=PALETTE.accent_good_bright, hover_bg="#314b29",
                    border_color=PALETTE.accent_good, height_px=38, font_size=9,
                    min_width_px=220).pack(fill="x", pady=(8, 0))

    def _entry(self, parent, label: str, var: tk.StringVar):
        tk.Label(parent, text=label.upper(), bg=PALETTE.bg_panel, fg=PALETTE.text_secondary,
                 font=font(8, "bold")).pack(anchor="w", pady=(6, 3))
        dark_entry(parent, textvariable=var).pack(fill="x", ipady=3)

    def _choose_icon(self):
        IconPicker(
            self,
            self.icons,
            self.icon_var.get(),
            lambda icon: self.icon_var.set(_normalise_gfx_name(icon, SAFE_IDEA_ICON)),
            icon_paths=self.icon_paths,
            title="Choose National Spirit Icon",
            header="In-game idea icon references",
            help_text="Only GFX_idea_* sprites are shown here because national spirits save their art as picture = GFX_idea_...",
            normalizer=lambda icon: _normalise_gfx_name(icon, SAFE_IDEA_ICON),
        )

    def _save(self):
        idea_id = re.sub(r"[^A-Za-z0-9_\.\-]", "_", self.idea_id_var.get().strip())
        if not idea_id:
            messagebox.showwarning("Missing ID", "Give the national spirit an ID first.")
            return
        try:
            days = int(self.days_var.get().strip() or "365")
        except ValueError:
            days = 365
        icon = _normalise_gfx_name(self.icon_var.get(), SAFE_IDEA_ICON)
        if not icon.startswith("GFX_idea_"):
            messagebox.showwarning("Invalid Spirit Icon", "National spirits must use GFX_idea_* icons. Choose an in-game idea icon first.")
            return
        self.icon_var.set(icon)
        effects = [NationalSpiritEffect(m.get(), v.get()) for m, v in self.effect_rows if m.get().strip() or v.get().strip()]
        if any(bool(e.modifier.strip()) != bool(e.value.strip()) for e in effects):
            messagebox.showwarning("Incomplete Effect", "Every effect row needs both a modifier and a value.")
            return
        try:
            paths = _write_country_spirit(
                self.game_root, self.mod_root, self.choice.tag,
                idea_id, self.name_var.get().strip() or idea_id,
                self.desc_text.get("1.0", "end-1c"), self.icon_var.get(),
                effects, self.permanent_var.get(), days,
            )
        except Exception as exc:  # noqa: BLE001
            log_exception("Writing national spirit", exc)
            messagebox.showerror("Save Failed", f"{type(exc).__name__}: {exc}\n\nSee stateforge_error.log for details.")
            return
        messagebox.showinfo("National Spirit Written", "Created/updated national spirit files and country history.")
        if self.on_created:
            self.on_created(paths)
        self.destroy()


class IconPicker(tk.Toplevel):
    def __init__(
        self,
        parent,
        icons: list[str],
        current: str,
        on_pick: Callable[[str], None],
        icon_paths: dict[str, Path] | None = None,
        title: str = "Choose Focus Icon",
        header: str = "In-game focus icon references",
        help_text: str = "Only focus-safe sprites are shown. Focus icons must have a matching _shine sprite so HOI4 can render them without missing-sprite errors.",
        normalizer: Callable[[str], str] = _normalise_focus_icon,
    ):
        super().__init__(parent)
        self.normalizer = normalizer
        self.icons = sorted({self.normalizer(i) for i in icons if self.normalizer(i)})
        self.icon_paths = icon_paths or {}
        self.on_pick = on_pick
        self.current = self.normalizer(current)
        self.header = header
        self.help_text = help_text
        self.preview_photo = None
        apply_window_chrome(self, title)
        style_stateforge_ttk(self)
        self.geometry("680x660")
        self.minsize(520, 500)
        self._build_ui()
        bring_to_front(self)

    def _build_ui(self):
        tk.Frame(self, bg=PALETTE.accent, height=3).pack(fill="x")
        body = tk.Frame(self, bg=PALETTE.bg_void, padx=18, pady=16)
        body.pack(fill="both", expand=True)
        SectionHeader(body, self.header, bg=PALETTE.bg_void).pack(fill="x", pady=(0, 10))
        tk.Label(
            body,
            text=self.help_text,
            bg=PALETTE.bg_void, fg=PALETTE.text_dim, font=font(8), wraplength=620, justify="left"
        ).pack(fill="x", pady=(0, 10))
        self.search_var = tk.StringVar(value="")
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
        split.add(list_wrap, minsize=260, width=360)

        preview_panel = tk.Frame(split, bg=PALETTE.bg_panel, padx=14, pady=14)
        split.add(preview_panel, minsize=220, width=280)
        tk.Label(preview_panel, text="PREVIEW", bg=PALETTE.bg_panel, fg=PALETTE.text_secondary,
                 font=font(8, "bold")).pack(anchor="w")
        self.preview_canvas = tk.Canvas(preview_panel, width=220, height=142, bg="#211d14",
                                        highlightthickness=1, highlightbackground=PALETTE.border)
        self.preview_canvas.pack(fill="x", pady=(8, 10))
        self.preview_name = tk.Label(preview_panel, text="", bg=PALETTE.bg_panel, fg=PALETTE.text_primary,
                                     font=font(9, "bold"), wraplength=230, justify="left")
        self.preview_name.pack(fill="x")
        self.preview_path = tk.Label(preview_panel, text="", bg=PALETTE.bg_panel, fg=PALETTE.text_dim,
                                     font=font(8), wraplength=230, justify="left")
        self.preview_path.pack(fill="x", pady=(6, 12))
        FancyButton(preview_panel, text="USE SELECTED ICON", command=self._choose, bg=PALETTE.bg_field,
                    fg=PALETTE.text_primary, hover_bg=PALETTE.border_bright, border_color=PALETTE.border_bright,
                    height_px=36, font_size=9, min_width_px=180).pack(fill="x", pady=(10, 0))

        self.search_var.trace_add("write", lambda *_: self._populate())
        self.listbox.bind("<<ListboxSelect>>", lambda _e: self._render_preview())
        self.listbox.bind("<Double-Button-1>", lambda _e: self._choose())
        self._populate()
        self._select_current()

    def _populate(self):
        q = self.search_var.get().strip().lower()
        self.listbox.delete(0, "end")
        shown = 0
        for icon in self.icons:
            if not q or q in icon.lower():
                self.listbox.insert("end", icon)
                shown += 1
                if shown >= 700:
                    # Avoid building a huge Tk list during broad searches.
                    self.listbox.insert("end", "... refine search to show more icons ...")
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

    def _selected_icon(self) -> str | None:
        sel = self.listbox.curselection()
        if not sel:
            return None
        value = self.listbox.get(sel[0])
        if value.startswith("..."):
            return None
        return self.normalizer(value)

    def _render_preview(self):
        self.preview_canvas.delete("all")
        icon = self._selected_icon()
        if not icon:
            self.preview_name.config(text="No icon selected")
            self.preview_path.config(text="")
            self.preview_canvas.create_text(110, 71, text="select an icon", fill=PALETTE.text_dim, font=font(9))
            return
        self.preview_name.config(text=icon)
        path = self.icon_paths.get(icon)
        self.preview_path.config(text=str(path) if path else "No texture path found in .gfx. It will still write the GFX name.")
        self.preview_photo = _load_icon_photo(icon, self.icon_paths, (190, 116))
        if self.preview_photo is not None:
            self.preview_canvas.create_image(110, 71, image=self.preview_photo)
        else:
            short = icon.replace("GFX_goal_generic_", "").replace("GFX_goal_", "").replace("GFX_focus_", "")
            self.preview_canvas.create_rectangle(35, 32, 185, 110, fill="#211d14", outline="#8e794c")
            self.preview_canvas.create_text(110, 71, text=short, fill=PALETTE.text_secondary,
                                            font=font(9, "bold"), width=140)

    def _choose(self):
        icon = self._selected_icon()
        if not icon:
            return
        self.on_pick(icon)
        self.destroy()


def _build_launcher_choices_for_roots(
    game_root: Path,
    mod_root: Path,
    summaries: list[StateSummary],
    progress: Callable[[str, float | None], None] | None = None,
) -> list[CountryChoice]:
    counts: dict[str, int] = {}
    for summary in summaries:
        tag = (summary.owner or "").upper()
        if not _tag_ok(tag):
            continue
        counts[tag] = counts.get(tag, 0) + 1
    tags = set(counts)
    if progress:
        progress(f"Indexing focus files once for {len(tags)} countries...", 0.12)
    mod_index = _create_focus_index(mod_root, tags, progress=progress)
    if progress:
        progress("Indexing game focus files once...", 0.78)
    game_index = _create_focus_index(game_root, tags, progress=None)
    choices: list[CountryChoice] = []
    items = sorted(counts.items())
    total = max(1, len(items))
    for idx, (tag, count) in enumerate(items, start=1):
        if progress and (idx == 1 or idx % 8 == 0 or idx == total):
            progress(f"Building country list... {idx}/{total} ({tag})", 0.80 + (idx / total * 0.16))
        choices.append(CountryChoice(
            tag=tag,
            display_name=display_country_name(game_root, mod_root, tag),
            state_count=count,
            has_mod_tree=bool(mod_index.get(tag)),
            has_game_tree=bool(game_index.get(tag)),
        ))
    return choices


def open_focus_tree_launcher(parent, game_folder: str, mod_folder: str, summaries: list[StateSummary]):
    game_root = Path(game_folder)
    mod_root = Path(mod_folder)

    def work(progress):
        progress("Collecting countries that own valid states...", 0.05)
        choices = _build_launcher_choices_for_roots(game_root, mod_root, summaries, progress=progress)
        progress("Opening focus tree launcher...", 0.98)
        return choices

    holder = LoadingScreen.run_blocking(
        parent,
        "Loading Focus Tree Editor",
        work,
        hint="Finding country trees can take a moment because HOI4 stores focus trees across many files."
    )
    if holder.error:
        log_exception("Loading focus tree launcher", holder.error, holder.traceback_text)
        messagebox.showerror("Focus Tree Editor Failed", f"{type(holder.error).__name__}: {holder.error}\n\nSee stateforge_error.log for details.")
        return None
    return FocusTreeLauncher(parent, game_folder, mod_folder, summaries, choices=holder.result)
