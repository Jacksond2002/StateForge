"""
oob_editor.py

StateForge HOI4 Order of Battle (OOB) Editor.

Visual HOI4 division designer + OOB deploy tool. Lets users:
  - Design division templates (5×4 battalion grid + 5 support slots)
  - Deploy named divisions to specific states with experience/equipment settings
  - Edit country starting manpower
  - Configure equipment stockpiles
  - Import and edit existing game/mod OOB files

Writes to:
  mod_root/history/units/TAG_1936.txt               — division templates + deployed units
  mod_root/history/countries/TAG*.txt               — patched with oob=, tech, manpower, stockpiles
"""

from __future__ import annotations

import re
import datetime
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import tkinter as tk
from tkinter import ttk

from map_data import StateSummary
from clausewitz_text import (
    GlobalValidator,
    ValidationIssue,
    is_backup_file,
    safe_write_file,
    validate_tag,
)
from mod_guard import guard_path
from loading_screen import LoadingScreen
import dialogs
from ui_theme import (
    PALETTE, font, FancyButton, SectionHeader,
    apply_window_chrome, bring_to_front, style_stateforge_ttk,
    dark_entry, log_exception, HelpBox, add_tooltip,
)

# ── folder paths ──────────────────────────────────────────────────────────────

UNITS_REL          = "history/units"
HIST_COUNTRIES_REL = "history/countries"
HIST_STATES_REL    = "history/states"

_CLAUSEWITZ_ID_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_.:-]*$")
_MAX_OOB_NAME_LEN = 128
_COUNTRY_BLOCK_BEGIN = "# >>> StateForge OOB Editor"
_COUNTRY_BLOCK_END = "# <<< StateForge OOB Editor"

# ── grid geometry ─────────────────────────────────────────────────────────────

GRID_COLS    = 5
GRID_ROWS    = 4
SUP_SLOTS    = 5
CELL_W       = 90
CELL_H       = 50
SUP_H        = 44
CELL_PAD     = 3

# ── battalion and support unit types ─────────────────────────────────────────

BATTALION_TYPES: dict[str, str] = {
    "infantry":                          "Infantry",
    "motorized":                         "Motorized",
    "mechanized":                        "Mechanized",
    "cavalry":                           "Cavalry",
    "mountaineers":                      "Mountain",
    "marines":                           "Marines",
    "paratroopers":                      "Para",
    "light_armor":                       "Lt. Armor",
    "medium_armor":                      "Med. Armor",
    "heavy_armor":                       "Hvy. Armor",
    "modern_armor":                      "Mod. Armor",
    "armor":                             "Armor",
    "artillery_brigade":                 "Artillery",
    "anti_tank_brigade":                 "Anti-Tank",
    "anti_air_brigade":                  "Anti-Air",
    "heavy_artillery_brigade":           "Hvy. Arty",
    "rocket_artillery_brigade":          "Rocket Art.",
    "tank_destroyer_battalion":          "Tank Dest.",
    "self_propelled_artillery_battalion": "SP Arty",
    "motorized_rocket_battalion":        "Mot. Rocket",
}

SUPPORT_TYPES: dict[str, str] = {
    "recon":                "Recon",
    "engineer":             "Engineer",
    "field_hospital":       "Hospital",
    "maintenance_company":  "Maintenance",
    "logistics_company":    "Logistics",
    "artillery":            "Sp. Artillery",
    "anti_tank":            "Sp. Anti-Tank",
    "anti_air":             "Sp. Anti-Air",
    "signal_company":       "Signal",
    "military_police":      "Mil. Police",
    "flame_tank":           "Flame Tank",
}

EQUIPMENT_TYPES: list[str] = [
    "infantry_equipment_0", "infantry_equipment_1", "infantry_equipment_2",
    "infantry_equipment_3",
    "support_equipment_1",
    "artillery_equipment_1", "artillery_equipment_2",
    "anti_tank_equipment_1", "anti_tank_equipment_2",
    "anti_air_equipment_1",
    "motorized_equipment_1",
    "mechanized_equipment_1",
    "light_tank_equipment_0", "light_tank_equipment_1", "light_tank_equipment_2",
    "medium_tank_equipment_0", "medium_tank_equipment_1",
    "heavy_tank_equipment_0", "heavy_tank_equipment_1",
    "fighter_equipment_0", "fighter_equipment_1", "fighter_equipment_2",
    "tac_bomber_equipment_0", "tac_bomber_equipment_1",
    "strat_bomber_equipment_0",
    "destroyer_0", "cruiser_0", "submarine_0", "transport_0",
]

_BATTALION_BG: dict[str, str] = {
    "infantry": "#314b29", "motorized": "#314b29", "mechanized": "#3b3b29",
    "cavalry": "#3b3021", "mountaineers": "#2f3022", "marines": "#3b3b29",
    "paratroopers": "#3b3021", "light_armor": "#4a4526", "medium_armor": "#5c4e31",
    "heavy_armor": "#5c3d20", "modern_armor": "#4a3020", "armor": "#5c4e31",
    "artillery_brigade": "#4a3020", "anti_tank_brigade": "#3b3b29",
    "anti_air_brigade": "#2f3022", "heavy_artillery_brigade": "#4a3020",
    "rocket_artillery_brigade": "#5d2a1f", "tank_destroyer_battalion": "#5c4e31",
    "self_propelled_artillery_battalion": "#3b3021",
    "motorized_rocket_battalion": "#3b2a22",
}
_SUPPORT_BG: dict[str, str] = {
    "recon": "#2f3022", "engineer": "#2f3022", "field_hospital": "#3b3021",
    "maintenance_company": "#3b3b29", "logistics_company": "#3b3021",
    "artillery": "#4a3020", "anti_tank": "#3b3b29", "anti_air": "#2f3022",
    "signal_company": "#2f3022", "military_police": "#3b3021",
    "flame_tank": "#5d2a1f",
}

# ── data model ────────────────────────────────────────────────────────────────

@dataclass
class OOBRegiment:
    unit_type: str
    x: int
    y: int


@dataclass
class OOBSupport:
    unit_type: str
    x: int
    y: int = 0


@dataclass
class OOBTemplate:
    name: str
    regiments: list[OOBRegiment] = field(default_factory=list)
    support: list[OOBSupport] = field(default_factory=list)

    def regiment_at(self, x: int, y: int) -> str:
        for r in self.regiments:
            if r.x == x and r.y == y:
                return r.unit_type
        return ""

    def support_at(self, x: int) -> str:
        for s in self.support:
            if s.x == x:
                return s.unit_type
        return ""

    def set_regiment(self, x: int, y: int, unit_type: str):
        self.regiments = [r for r in self.regiments if not (r.x == x and r.y == y)]
        if unit_type:
            self.regiments.append(OOBRegiment(unit_type, x, y))

    def set_support(self, x: int, unit_type: str):
        self.support = [s for s in self.support if s.x != x]
        if unit_type:
            self.support.append(OOBSupport(unit_type, x))

    def combat_width(self) -> float:
        # rough: infantry-line = 2 width, armored = 2 width
        return len(self.regiments) * 2.0

    def summary_counts(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for r in self.regiments:
            counts[r.unit_type] = counts.get(r.unit_type, 0) + 1
        return counts


@dataclass
class OOBUnit:
    name: str
    template: str
    state_id: int   # which state to spawn in (we resolve to province at write time)
    experience: float = 0.3
    equipment: float = 1.0


@dataclass
class OOBStockpile:
    equipment_type: str
    amount: int


@dataclass
class OOBDocument:
    tag: str
    templates: list[OOBTemplate] = field(default_factory=list)
    units: list[OOBUnit] = field(default_factory=list)
    manpower: int = 500_000
    stockpiles: list[OOBStockpile] = field(default_factory=list)


# ── file helpers ──────────────────────────────────────────────────────────────

def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8-sig", errors="ignore")
    except OSError:
        return ""


def _first(pattern: str, text: str, default: str = "") -> str:
    m = re.search(pattern, text, re.IGNORECASE | re.MULTILINE)
    return m.group(1).strip().strip('"') if m else default


def _matching_brace_block(text: str, start: int) -> tuple[str, int]:
    depth = 0
    in_str = False
    esc = False
    for i in range(start, len(text)):
        ch = text[i]
        if in_str:
            esc = (ch == "\\") if not esc else False
            if not esc and ch == '"':
                in_str = False
        elif ch == '"':
            in_str = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return text[start + 1:i], i
    return "", start


def _extract_blocks(text: str, key: str) -> list[str]:
    blocks: list[str] = []
    pat = re.compile(rf"\b{re.escape(key)}\s*=\s*\{{")
    pos = 0
    while True:
        m = pat.search(text, pos)
        if not m:
            break
        brace = text.find("{", m.start())
        block, end = _matching_brace_block(text, brace)
        if block is not None:
            blocks.append(block)
        pos = max(end + 1, m.end())
    return blocks


def _cw_string(value: str) -> str:
    """Return a safely quoted Clausewitz string value."""
    clean = str(value or "").replace("\r", " ").replace("\n", " ").strip()
    clean = clean.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{clean}"'


def _bad_quoted_value(value: str) -> bool:
    return any(ch in str(value or "") for ch in ['"', "{", "}", "\r", "\n"])


def _valid_identifier(value: str) -> bool:
    return bool(_CLAUSEWITZ_ID_RE.match(str(value or "").strip()))


def _format_validation_issues(issues: list[ValidationIssue], limit: int = 18) -> str:
    shown = issues[:limit]
    lines = [f"- {issue}" for issue in shown]
    if len(issues) > limit:
        lines.append(f"- ... and {len(issues) - limit} more")
    return "\n".join(lines)


def load_state_province_maps(game_root: Path, mod_root: Path) -> tuple[dict[int, int], dict[int, int]]:
    """Return ({state_id: first_province_id}, {province_id: state_id})."""
    first_by_state: dict[int, int] = {}
    state_by_province: dict[int, int] = {}
    for root in (mod_root, game_root):
        folder = root / HIST_STATES_REL
        if not folder.exists():
            continue
        for path in sorted(folder.glob("*.txt")):
            if is_backup_file(path):
                continue
            text = _read_text(path)
            m = re.search(r"\bid\s*=\s*(\d+)", text)
            if not m:
                continue
            sid = int(m.group(1))
            if sid in first_by_state:
                continue
            pm = re.search(r"\bprovinces\s*=\s*\{([^}]+)\}", text)
            if not pm:
                continue
            provinces = [int(p) for p in pm.group(1).split() if p.isdigit()]
            if not provinces:
                continue
            first_by_state[sid] = provinces[0]
            for province in provinces:
                state_by_province.setdefault(province, sid)
    return first_by_state, state_by_province


def load_state_provinces(game_root: Path, mod_root: Path) -> dict[int, int]:
    """Return {state_id: first_province_id} by reading history/states/ files."""
    first_by_state, _state_by_province = load_state_province_maps(game_root, mod_root)
    return first_by_state


def validate_oob_document(
    doc: OOBDocument,
    state_provinces: dict[int, int] | None = None,
    summaries: list[StateSummary] | None = None,
    *,
    include_generated_text: bool = True,
) -> list[ValidationIssue]:
    """Validate StateForge OOB data before generating Clausewitz script."""
    issues: list[ValidationIssue] = []
    state_provinces = state_provinces or {}
    summary_state_ids = {s.state_id for s in (summaries or [])}

    tag = (doc.tag or "").strip().upper()
    if not validate_tag(tag):
        issues.append(ValidationIssue(
            "error",
            "Country tag must be 2-4 uppercase letters/numbers and start with a letter.",
            "country tag",
        ))

    try:
        manpower = int(doc.manpower)
        if manpower < 0:
            issues.append(ValidationIssue("error", "Starting manpower cannot be negative.", "country setup"))
    except (TypeError, ValueError):
        issues.append(ValidationIssue("error", "Starting manpower must be a whole number.", "country setup"))

    if not doc.templates:
        issues.append(ValidationIssue("error", "No division templates defined.", "templates"))

    template_names: set[str] = set()
    template_names_lower: set[str] = set()
    for tpl in doc.templates:
        loc = f'template "{tpl.name or "Unnamed"}"'
        name = (tpl.name or "").strip()
        if not name:
            issues.append(ValidationIssue("error", "Template name cannot be blank.", loc))
        elif _bad_quoted_value(name):
            issues.append(ValidationIssue(
                "error",
                "Template names cannot contain quotes, braces, or line breaks.",
                loc,
            ))
        elif len(name) > _MAX_OOB_NAME_LEN:
            issues.append(ValidationIssue("warning", "Template name is unusually long.", loc))

        key = name.lower()
        if key in template_names_lower:
            issues.append(ValidationIssue("error", f'Duplicate template name "{name}".', loc))
        elif key:
            template_names_lower.add(key)
            template_names.add(name)

        if not tpl.regiments:
            issues.append(ValidationIssue("error", "Add at least one line battalion.", loc))

        regiment_slots: set[tuple[int, int]] = set()
        for r in tpl.regiments:
            slot = (r.x, r.y)
            rloc = f"{loc} regiment x={r.x} y={r.y}"
            if not (0 <= r.x < GRID_COLS and 0 <= r.y < GRID_ROWS):
                issues.append(ValidationIssue("error", "Regiment slot is outside the 5x4 grid.", rloc))
            if slot in regiment_slots:
                issues.append(ValidationIssue("error", "Two battalions occupy the same regiment slot.", rloc))
            regiment_slots.add(slot)
            if not _valid_identifier(r.unit_type):
                issues.append(ValidationIssue("error", f'Invalid battalion type "{r.unit_type}".', rloc))
            elif r.unit_type not in BATTALION_TYPES:
                issues.append(ValidationIssue(
                    "warning",
                    f'Battalion type "{r.unit_type}" is not in StateForge\'s built-in list; make sure the mod defines it.',
                    rloc,
                ))

        support_slots: set[int] = set()
        for s in tpl.support:
            sloc = f"{loc} support x={s.x}"
            if not (0 <= s.x < SUP_SLOTS):
                issues.append(ValidationIssue("error", "Support slot is outside the 5-slot support row.", sloc))
            if s.y != 0:
                issues.append(ValidationIssue("error", "Support companies must use y = 0.", sloc))
            if s.x in support_slots:
                issues.append(ValidationIssue("error", "Two support companies occupy the same slot.", sloc))
            support_slots.add(s.x)
            if not _valid_identifier(s.unit_type):
                issues.append(ValidationIssue("error", f'Invalid support type "{s.unit_type}".', sloc))
            elif s.unit_type not in SUPPORT_TYPES:
                issues.append(ValidationIssue(
                    "warning",
                    f'Support type "{s.unit_type}" is not in StateForge\'s built-in list; make sure the mod defines it.',
                    sloc,
                ))

    for unit in doc.units:
        loc = f'division "{unit.name or "Unnamed"}"'
        name = (unit.name or "").strip()
        if not name:
            issues.append(ValidationIssue("error", "Division name cannot be blank.", loc))
        elif _bad_quoted_value(name):
            issues.append(ValidationIssue(
                "error",
                "Division names cannot contain quotes, braces, or line breaks.",
                loc,
            ))
        elif len(name) > _MAX_OOB_NAME_LEN:
            issues.append(ValidationIssue("warning", "Division name is unusually long.", loc))

        if unit.template not in template_names:
            issues.append(ValidationIssue("error", f'References unknown template "{unit.template}".', loc))
        try:
            state_id = int(unit.state_id)
            if state_id <= 0:
                issues.append(ValidationIssue("error", "Spawn state/province must be a positive number.", loc))
            elif state_id not in state_provinces:
                if state_id in summary_state_ids:
                    issues.append(ValidationIssue(
                        "error",
                        f"State {state_id} is loaded but its province map could not be read — the "
                        f"province ID for 'location' is unknown. HOI4 will receive state ID {state_id} "
                        f"as a province ID, which is almost certainly wrong and can crash the game. "
                        f"Make sure history/states/*.txt files are accessible.",
                        loc,
                    ))
                else:
                    issues.append(ValidationIssue(
                        "error",
                        f"State ID {state_id} was not found in any loaded history/states/*.txt file. "
                        f"Without a valid province lookup, the unit file would use {state_id} as a "
                        f"province ID, which is wrong and can crash HOI4. Deploy to a state that "
                        f"appears in the state list.",
                        loc,
                    ))
        except (TypeError, ValueError):
            issues.append(ValidationIssue("error", "Spawn location must be a whole number.", loc))

        try:
            if not (0.0 <= float(unit.experience) <= 1.0):
                issues.append(ValidationIssue("error", "Experience must be between 0 and 1.", loc))
        except (TypeError, ValueError):
            issues.append(ValidationIssue("error", "Experience must be a number between 0 and 1.", loc))
        try:
            if not (0.0 <= float(unit.equipment) <= 1.0):
                issues.append(ValidationIssue("error", "Equipment factor must be between 0 and 1.", loc))
        except (TypeError, ValueError):
            issues.append(ValidationIssue("error", "Equipment factor must be a number between 0 and 1.", loc))

    for stockpile in doc.stockpiles:
        loc = f"stockpile {stockpile.equipment_type or 'unnamed'}"
        eq = (stockpile.equipment_type or "").strip()
        if not _valid_identifier(eq):
            issues.append(ValidationIssue("error", f'Invalid equipment id "{eq}".', loc))
        elif eq not in EQUIPMENT_TYPES:
            issues.append(ValidationIssue(
                "warning",
                f'Equipment id "{eq}" is not in StateForge\'s built-in list; make sure the mod defines it.',
                loc,
            ))
        try:
            amount = int(stockpile.amount)
            if amount <= 0:
                issues.append(ValidationIssue("error", "Stockpile amount must be greater than zero.", loc))
        except (TypeError, ValueError):
            issues.append(ValidationIssue("error", "Stockpile amount must be a whole number.", loc))

    if include_generated_text and not any(issue.is_error for issue in issues):
        text = build_oob_text(doc, state_provinces)
        issues.extend(GlobalValidator().validate(text, label=f"{tag or doc.tag} OOB"))

    return issues


def _find_country_hist_file(hist_dir: Path, tag: str) -> Path | None:
    if not hist_dir.exists():
        return None
    for path in hist_dir.glob(f"{tag}*.txt"):
        if not is_backup_file(path):
            return path
    # Also match "TAG - Name.txt" (vanilla format)
    for path in hist_dir.glob(f"{tag} - *.txt"):
        if not is_backup_file(path):
            return path
    return None


# ── OOB file parsing ──────────────────────────────────────────────────────────

def parse_oob_file(
    path: Path,
    tag: str,
    province_to_state: dict[int, int] | None = None,
) -> OOBDocument:
    """Parse an existing history/units/*.txt into an OOBDocument."""
    text = _read_text(path)
    doc = OOBDocument(tag=tag)
    province_to_state = province_to_state or {}
    for tblock in _extract_blocks(text, "division_template"):
        name = _first(r'name\s*=\s*"([^"]+)"', tblock, "Unnamed")
        tpl = OOBTemplate(name=name)
        for rblock in _extract_blocks(tblock, "regiments"):
            for m in re.finditer(r"\b(\w+)\s*=\s*\{\s*x\s*=\s*(\d+)\s+y\s*=\s*(\d+)", rblock):
                tpl.regiments.append(OOBRegiment(m.group(1), int(m.group(2)), int(m.group(3))))
        for sblock in _extract_blocks(tblock, "support"):
            for m in re.finditer(r"\b(\w+)\s*=\s*\{\s*x\s*=\s*(\d+)(?:\s+y\s*=\s*(\d+))?", sblock):
                sx = int(m.group(2))
                sy = int(m.group(3) or 0)
                # Vanilla OOBs encode support slot as x=0, y=<slot>. Older
                # StateForge exports used x=<slot>, y=0, so accept both.
                slot = sy if sy or sx == 0 else sx
                tpl.support.append(OOBSupport(m.group(1), slot, 0))
        doc.templates.append(tpl)
    for ublock in _extract_blocks(text, "units"):
        for dblock in _extract_blocks(ublock, "division"):
            name = _first(r'name\s*=\s*"([^"]+)"', dblock, "Unknown Division")
            loc = int(_first(r"\blocation\s*=\s*(\d+)", dblock, "0"))
            state_id = province_to_state.get(loc, loc)
            tpl = _first(r'division_template\s*=\s*"([^"]+)"', dblock, "")
            exp = float(_first(r"start_experience_factor\s*=\s*(\S+)", dblock, "0.3") or 0.3)
            eqp = float(_first(r"start_equipment_factor\s*=\s*(\S+)", dblock, "1.0") or 1.0)
            doc.units.append(OOBUnit(name=name, template=tpl, state_id=state_id,
                                     experience=exp, equipment=eqp))
    return doc


def find_existing_oob(
    tag: str,
    game_root: Path,
    mod_root: Path,
    province_to_state: dict[int, int] | None = None,
) -> tuple[OOBDocument | None, str]:
    """Try to locate and parse an existing OOB file. Returns (doc, source_label)."""
    province_to_state = province_to_state or {}
    for root, label in ((mod_root, "mod"), (game_root, "game")):
        hist_dir = root / HIST_COUNTRIES_REL
        cfile = _find_country_hist_file(hist_dir, tag)
        if cfile:
            oob_name = _first(r'oob\s*=\s*"([^"]+)"', _read_text(cfile), "")
            if oob_name:
                oob_path = root / UNITS_REL / f"{oob_name}.txt"
                if oob_path.exists():
                    try:
                        return parse_oob_file(oob_path, tag, province_to_state), label
                    except Exception:
                        pass
        # Also look for any TAG_*.txt in units folder directly
        units_dir = root / UNITS_REL
        if units_dir.exists():
            for path in sorted(units_dir.glob(f"{tag}_*.txt")):
                if not is_backup_file(path):
                    try:
                        return parse_oob_file(path, tag, province_to_state), label
                    except Exception:
                        pass
    return None, ""


# ── code generation ───────────────────────────────────────────────────────────

def build_oob_text(doc: OOBDocument, state_provinces: dict[int, int]) -> str:
    today = datetime.date.today()
    lines = [
        f"# StateForge OOB Editor - {doc.tag}",
        f"# Generated: {today}",
        "# Do not edit manually if you intend to use StateForge to re-export.",
        "",
    ]
    for tpl in doc.templates:
        lines += [
            "division_template = {",
            f"\tname = {_cw_string(tpl.name)}",
        ]
        if tpl.regiments:
            lines.append("\tregiments = {")
            for r in sorted(tpl.regiments, key=lambda r: (r.x, r.y)):
                lines.append(f"\t\t{r.unit_type} = {{ x = {r.x} y = {r.y} }}")
            lines.append("\t}")
        if tpl.support:
            lines.append("\tsupport = {")
            for s in sorted(tpl.support, key=lambda s: s.x):
                lines.append(f"\t\t{s.unit_type} = {{ x = 0 y = {s.x} }}")
            lines.append("\t}")
        lines += ["}", ""]
    if doc.units:
        lines.append("units = {")
        for unit in doc.units:
            province = state_provinces.get(unit.state_id, unit.state_id)
            if not province:
                province = 1  # absolute fallback
            lines += [
                "\tdivision = {",
                f"\t\tname = {_cw_string(unit.name)}",
                f"\t\tlocation = {province}",
                f"\t\tdivision_template = {_cw_string(unit.template)}",
                f"\t\tstart_experience_factor = {unit.experience:.2f}",
                f"\t\tstart_equipment_factor = {unit.equipment:.2f}",
                "\t}",
            ]
        lines += ["}", ""]
    return "\n".join(lines)


# ── default OOB generation ────────────────────────────────────────────────────

def _country_history_target_safe(
    doc: OOBDocument,
    game_root: Path,
    mod_root: Path,
) -> tuple[Path, str]:
    """Return the mod country-history target and base text to patch."""
    mod_hist = mod_root / HIST_COUNTRIES_REL
    game_hist = game_root / HIST_COUNTRIES_REL

    mod_file = _find_country_hist_file(mod_hist, doc.tag)
    if mod_file:
        return mod_file, _read_text(mod_file)

    game_file = _find_country_hist_file(game_hist, doc.tag)
    if game_file:
        return mod_hist / game_file.name, _read_text(game_file)

    return (
        mod_hist / f"{doc.tag} - NewCountry.txt",
        f"# StateForge created country history for {doc.tag}\ncapital = 1\n",
    )


def _history_has_tech(text: str, tech: str) -> bool:
    return bool(re.search(rf"^\s*{re.escape(tech)}\s*=\s*(?:1|yes)\b", text, re.MULTILINE))


def _required_starting_techs(doc: OOBDocument) -> list[str]:
    techs: list[str] = []

    def add(*names: str) -> None:
        for name in names:
            if name not in techs:
                techs.append(name)

    for template in doc.templates:
        for regiment in template.regiments:
            unit = regiment.unit_type
            if unit in {"infantry", "cavalry", "mountaineers", "marines", "paratroopers"}:
                add("infantry_weapons", "infantry_weapons1")
            elif unit == "artillery_brigade":
                add("gw_artillery")
            elif unit == "anti_tank_brigade":
                add("interwar_antitank")
            elif unit == "anti_air_brigade":
                add("interwar_antiair")
            elif unit in {"motorized", "motorized_rocket_battalion"}:
                add("tech_trucks", "motorised_infantry")
            elif unit == "mechanized":
                add("tech_trucks", "motorised_infantry", "mechanised_infantry")
        for support in template.support:
            unit = support.unit_type
            if unit == "engineer":
                add("tech_support", "tech_engineers")
            elif unit == "recon":
                add("tech_support", "tech_recon")
            elif unit == "artillery":
                add("tech_support", "gw_artillery")
            elif unit == "anti_tank":
                add("tech_support", "interwar_antitank")
            elif unit == "anti_air":
                add("tech_support", "interwar_antiair")
            elif unit:
                add("tech_support")
    for stockpile in doc.stockpiles:
        eq = stockpile.equipment_type
        if eq.startswith("infantry_equipment"):
            add("infantry_weapons")
            if eq != "infantry_equipment_0":
                add("infantry_weapons1")
        elif eq.startswith("support_equipment"):
            add("tech_support")
        elif eq.startswith("artillery_equipment"):
            add("gw_artillery")
        elif eq.startswith("anti_tank_equipment"):
            add("interwar_antitank")
        elif eq.startswith("anti_air_equipment"):
            add("interwar_antiair")
        elif eq.startswith("motorized_equipment"):
            add("tech_trucks", "motorised_infantry")
        elif eq.startswith("mechanized_equipment"):
            add("tech_trucks", "motorised_infantry", "mechanised_infantry")
    return techs


def build_country_history_text(doc: OOBDocument, oob_name: str, base_text: str) -> str:
    """Patch country history text with oob, matching starting tech, manpower, and stockpiles."""
    text = base_text or ""
    if re.search(r"^\s*oob\s*=", text, re.MULTILINE):
        text = re.sub(r"(^\s*oob\s*=\s*).*$", rf"\g<1>{_cw_string(oob_name)}", text, flags=re.MULTILINE)
    else:
        text = f"oob = {_cw_string(oob_name)}\n" + text

    text = re.sub(
        rf"\n?{re.escape(_COUNTRY_BLOCK_BEGIN)}.*?{re.escape(_COUNTRY_BLOCK_END)}\n?",
        "\n",
        text,
        flags=re.DOTALL,
    )
    text = re.sub(
        r"\n# StateForge OOB Editor.*?(?=\n[^#\t]|\Z)",
        "",
        text,
        flags=re.DOTALL,
    )

    missing_techs = [tech for tech in _required_starting_techs(doc) if not _history_has_tech(text, tech)]
    addon: list[str] = [
        "",
        _COUNTRY_BLOCK_BEGIN,
        f"# Country: {doc.tag}",
        f"# Generated: {datetime.date.today()}",
    ]
    if missing_techs:
        addon.append("set_technology = {")
        addon.extend(f"\t{tech} = 1" for tech in missing_techs)
        addon.append("}")
    if doc.manpower > 0:
        addon.append(f"add_manpower = {doc.manpower}")
    for stockpile in doc.stockpiles:
        addon += [
            "add_equipment_to_stockpile = {",
            f"\ttype = {stockpile.equipment_type}",
            f"\tamount = {stockpile.amount}",
            f"\tproducer = {doc.tag}",
            "}",
        ]
    addon.append(_COUNTRY_BLOCK_END)
    return text.rstrip("\n") + "\n" + "\n".join(addon) + "\n"


def _patch_country_history(
    doc: OOBDocument,
    oob_name: str,
    game_root: Path,
    mod_root: Path,
) -> Path:
    """Find or create the country history file and inject OOB setup."""
    mod_file, base_text = _country_history_target_safe(doc, game_root, mod_root)
    safe_write_file(
        mod_file,
        build_country_history_text(doc, oob_name, base_text),
        mod_root=mod_root,
        validator=GlobalValidator(),
        label="oob_editor_country",
    )
    return mod_file


def write_oob_files(doc: OOBDocument, mod_root: Path, game_root: Path,
                    state_provinces: dict[int, int]) -> list[Path]:
    issues = validate_oob_document(doc, state_provinces, include_generated_text=True)
    errors = [issue for issue in issues if issue.is_error]
    if errors:
        raise ValueError("OOB validation failed:\n" + _format_validation_issues(errors))

    written: list[Path] = []

    # Use plain TAG_1936 naming with the canonical tag casing. HOI4's virtual
    # filesystem can be less forgiving than Windows when a history file asks
    # for "era_1936" but the OOB file is actually "ERA_1936.txt".
    oob_name = f"{doc.tag.upper()}_1936"
    oob_path = mod_root / UNITS_REL / f"{oob_name}.txt"

    # Migration: remove any old stateforge_TAG_1936.txt that would otherwise
    # be double-loaded by HOI4, causing duplicate templates and a CTD.
    old_oob_name = f"stateforge_{doc.tag.lower()}_1936"
    old_oob_path = mod_root / UNITS_REL / f"{old_oob_name}.txt"
    if old_oob_path.exists() and old_oob_path.resolve() != oob_path.resolve():
        guard_path(old_oob_path)  # hard-lock: only ever delete OOB files inside the mod
        safe_backup_file(old_oob_path, mod_root, label="oob_migration_rename")
        old_oob_path.unlink(missing_ok=True)

    safe_write_file(
        oob_path,
        build_oob_text(doc, state_provinces),
        mod_root=mod_root,
        validator=GlobalValidator(),
        label="oob_editor_oob",
    )
    written.append(oob_path)

    hist_file = _patch_country_history(doc, oob_name, game_root, mod_root)
    if hist_file not in written:
        written.append(hist_file)
    return written


def generate_default_oob(tag: str, owned_state_ids: list[int]) -> OOBDocument:
    """Generate a vanilla-shaped starting OOB: 15 medium-strength divisions."""
    doc = OOBDocument(tag=tag, manpower=500_000)

    tpl = OOBTemplate(name="Infantry Division")
    # 3 columns x 3 rows of infantry = 9 battalions.
    for x in range(3):
        for y in range(3):
            tpl.regiments.append(OOBRegiment("infantry", x, y))
    # Vanilla support coordinates export as x=0, y=<slot>; the UI stores the slot in x.
    tpl.regiments.append(OOBRegiment("artillery_brigade", 3, 0))
    tpl.regiments.append(OOBRegiment("artillery_brigade", 3, 1))
    tpl.support.append(OOBSupport("engineer", 0))
    tpl.support.append(OOBSupport("recon", 1))
    doc.templates.append(tpl)

    states_pool = owned_state_ids[:5] if owned_state_ids else [1]
    for i in range(15):
        state = states_pool[i % len(states_pool)]
        doc.units.append(OOBUnit(
            name=f"{i + 1}. Infantry Division",
            template="Infantry Division",
            state_id=state,
            experience=0.3,
            equipment=0.8,
        ))

    doc.stockpiles = [
        OOBStockpile("infantry_equipment_0", 5000),
        OOBStockpile("support_equipment_1", 500),
        OOBStockpile("artillery_equipment_1", 300),
    ]
    return doc


# ── division grid canvas widget ───────────────────────────────────────────────

class DivisionGrid(tk.Canvas):
    """Clickable 5×4 regiment grid + 5 support slots for the division designer."""

    def __init__(self, parent: tk.Widget, on_change: Callable | None = None, **kwargs):
        cw = CELL_PAD + GRID_COLS * (CELL_W + CELL_PAD)
        ch = (CELL_PAD + GRID_ROWS * (CELL_H + CELL_PAD)
              + 22 + CELL_PAD + SUP_H + CELL_PAD)
        super().__init__(parent, width=cw, height=ch,
                         bg=PALETTE.bg_void, highlightthickness=1,
                         highlightbackground=PALETTE.border, **kwargs)
        self._tpl: OOBTemplate | None = None
        self._on_change = on_change
        self.bind("<Button-1>", self._on_click)
        self.bind("<Configure>", lambda _: self._redraw())

    def set_template(self, tpl: OOBTemplate | None):
        self._tpl = tpl
        self._redraw()

    # ── geometry helpers ───────────────────────────────────────────────

    def _cell_rect(self, col: int, row: int) -> tuple[int, int, int, int]:
        x1 = CELL_PAD + col * (CELL_W + CELL_PAD)
        y1 = CELL_PAD + row * (CELL_H + CELL_PAD)
        return x1, y1, x1 + CELL_W, y1 + CELL_H

    def _sup_rect(self, slot: int) -> tuple[int, int, int, int]:
        yoff = CELL_PAD + GRID_ROWS * (CELL_H + CELL_PAD) + 22
        x1 = CELL_PAD + slot * (CELL_W + CELL_PAD)
        return x1, yoff, x1 + CELL_W, yoff + SUP_H

    # ── drawing ────────────────────────────────────────────────────────

    def _redraw(self):
        self.delete("all")
        tpl = self._tpl
        sep_y = CELL_PAD + GRID_ROWS * (CELL_H + CELL_PAD)

        # Section label: REGIMENTS
        self.create_rectangle(0, 0, 10000, CELL_PAD - 1, fill=PALETTE.bg_void, outline="")
        self.create_text(CELL_PAD + 2, CELL_PAD // 2 + 1,
                         text="REGIMENTS  (click to change)", fill=PALETTE.text_dim,
                         font=font(7), anchor="w")

        # Regiment cells
        for col in range(GRID_COLS):
            for row in range(GRID_ROWS):
                x1, y1, x2, y2 = self._cell_rect(col, row)
                ut = tpl.regiment_at(col, row) if tpl else ""
                bg = _BATTALION_BG.get(ut, "#211d14") if ut else "#211d14"
                ol = "#8e794c" if ut else "#3b3b29"
                self.create_rectangle(x1, y1, x2, y2, fill=bg, outline=ol, width=1)
                if ut:
                    label = BATTALION_TYPES.get(ut, ut)
                    # Top accent
                    self.create_rectangle(x1 + 1, y1 + 1, x2 - 1, y1 + 6,
                                          fill=ol, outline="")
                    self.create_text((x1 + x2) // 2, (y1 + y2) // 2,
                                     text=label, fill=PALETTE.text_primary, font=font(8, "bold"))
                else:
                    self.create_text((x1 + x2) // 2, (y1 + y2) // 2,
                                     text="＋", fill="#3b3b29", font=font(14))

        # Support separator
        self.create_rectangle(0, sep_y, 10000, sep_y + 22, fill="#211d14", outline="")
        self.create_text(CELL_PAD + 4, sep_y + 11, text="SUPPORT COMPANIES",
                         fill=PALETTE.text_secondary, font=font(7, "bold"), anchor="w")

        # Support slots
        for slot in range(SUP_SLOTS):
            x1, y1, x2, y2 = self._sup_rect(slot)
            ut = tpl.support_at(slot) if tpl else ""
            bg = _SUPPORT_BG.get(ut, "#211d14") if ut else "#211d14"
            ol = "#a68d4e" if ut else "#3b3b29"
            self.create_rectangle(x1, y1, x2, y2, fill=bg, outline=ol, width=1)
            if ut:
                label = SUPPORT_TYPES.get(ut, ut)
                self.create_rectangle(x1 + 1, y1 + 1, x2 - 1, y1 + 6,
                                      fill=ol, outline="")
                self.create_text((x1 + x2) // 2, (y1 + y2) // 2,
                                 text=label, fill=PALETTE.text_primary, font=font(8, "bold"))
            else:
                self.create_text((x1 + x2) // 2, (y1 + y2) // 2,
                                 text="＋", fill="#3b3b29", font=font(12))

    # ── click handling ─────────────────────────────────────────────────

    def _on_click(self, event):
        if not self._tpl:
            return
        x, y = event.x, event.y
        for col in range(GRID_COLS):
            for row in range(GRID_ROWS):
                x1, y1, x2, y2 = self._cell_rect(col, row)
                if x1 <= x <= x2 and y1 <= y <= y2:
                    self._pick_type(col, row, is_support=False)
                    return
        for slot in range(SUP_SLOTS):
            x1, y1, x2, y2 = self._sup_rect(slot)
            if x1 <= x <= x2 and y1 <= y <= y2:
                self._pick_type(slot, 0, is_support=True)
                return

    def _pick_type(self, col: int, row: int, is_support: bool):
        tpl = self._tpl
        current = tpl.support_at(col) if is_support else tpl.regiment_at(col, row)
        types_dict = SUPPORT_TYPES if is_support else BATTALION_TYPES

        dlg = tk.Toplevel(self)
        dlg.configure(bg=PALETTE.bg_void)
        dlg.geometry("420x500")
        dlg.grab_set()
        try:
            apply_window_chrome(dlg, "SELECT UNIT TYPE")
        except Exception:
            pass
        bring_to_front(dlg)

        tk.Frame(dlg, bg=PALETTE.accent, height=3).pack(fill="x")
        header = "SUPPORT COMPANY" if is_support else "BATTALION TYPE"
        tk.Label(dlg, text=f"SELECT {header}", bg=PALETTE.bg_void,
                 fg=PALETTE.text_primary, font=font(12, "bold"),
                 padx=14, pady=10).pack(anchor="w")

        wrap = tk.Frame(dlg, bg=PALETTE.border)
        wrap.pack(fill="both", expand=True, padx=12, pady=(0, 4))
        lb = tk.Listbox(wrap, bg=PALETTE.bg_panel_alt, fg=PALETTE.text_primary,
                        selectbackground=PALETTE.accent_dim, activestyle="none",
                        relief="flat", highlightthickness=0,
                        font=font(10), exportselection=False)
        sb = ttk.Scrollbar(wrap, orient="vertical", command=lb.yview,
                            style="StateForge.Vertical.TScrollbar")
        lb.configure(yscrollcommand=sb.set)
        lb.pack(side="left", fill="both", expand=True, padx=(1, 0), pady=1)
        sb.pack(side="right", fill="y", padx=(0, 1), pady=1)

        items = [("", "[Empty — clear slot]")] + list(types_dict.items())
        for ut, label in items:
            display = f"  {label}" + (f"  ({ut})" if ut else "")
            lb.insert("end", display)
        # Pre-select current
        for i, (ut, _) in enumerate(items):
            if ut == current:
                lb.selection_set(i)
                lb.see(i)
                break

        def choose(idx: int | None = None):
            if idx is None:
                sel = lb.curselection()
                if not sel:
                    return
                idx = sel[0]
            ut, _ = items[idx]
            if is_support:
                tpl.set_support(col, ut)
            else:
                tpl.set_regiment(col, row, ut)
            self._redraw()
            if self._on_change:
                self._on_change()
            dlg.destroy()

        lb.bind("<<ListboxSelect>>", lambda _e: choose())
        lb.bind("<Double-Button-1>", lambda _e: choose())

        btn_row = tk.Frame(dlg, bg=PALETTE.bg_panel, padx=10, pady=8)
        btn_row.pack(fill="x")
        FancyButton(btn_row, text="CANCEL", command=dlg.destroy,
                    bg=PALETTE.bg_panel_alt, fg=PALETTE.text_primary,
                    hover_bg=PALETTE.border_bright, border_color=PALETTE.border_bright,
                    height_px=32, font_size=9, min_width_px=90).pack(side="right")
        FancyButton(btn_row, text="CLEAR SLOT", command=lambda: choose(0),
                    bg="#4a2119", fg=PALETTE.accent_danger_bright,
                    hover_bg="#5d2a1f", border_color=PALETTE.accent_danger,
                    height_px=32, font_size=9, min_width_px=110).pack(side="left")


# ── mini grid (read-only, for deployment chart) ───────────────────────────────

class _MiniGrid(tk.Canvas):
    """Scaled-down read-only copy of a division template grid for deployment cards."""
    _MW, _MH, _MP = 11, 7, 2  # mini cell: width, height, padding

    def __init__(self, parent: tk.Widget, tpl: OOBTemplate, **kwargs):
        cw = self._MP + GRID_COLS * (self._MW + self._MP)
        ch = (self._MP + GRID_ROWS * (self._MH + self._MP)
              + 10 + self._MP + 5 + self._MP)
        super().__init__(parent, width=cw, height=ch,
                         bg=PALETTE.bg_void, highlightthickness=0, **kwargs)
        self._tpl = tpl
        self._draw()

    def _draw(self):
        self.delete("all")
        tpl = self._tpl
        P, MW, MH = self._MP, self._MW, self._MH
        for col in range(GRID_COLS):
            for row in range(GRID_ROWS):
                x1 = P + col * (MW + P)
                y1 = P + row * (MH + P)
                ut = tpl.regiment_at(col, row)
                bg = _BATTALION_BG.get(ut, "#211d14") if ut else "#211d14"
                ol = "#8e794c" if ut else "#2f3022"
                self.create_rectangle(x1, y1, x1 + MW, y1 + MH, fill=bg, outline=ol)
        sep_y = P + GRID_ROWS * (MH + P)
        self.create_rectangle(0, sep_y, 9999, sep_y + 10, fill="#19180f", outline="")
        for slot in range(SUP_SLOTS):
            x1 = P + slot * (MW + P)
            y1 = sep_y + 10 + P
            ut = tpl.support_at(slot)
            bg = _SUPPORT_BG.get(ut, "#211d14") if ut else "#211d14"
            ol = "#806334" if ut else "#2f3022"
            self.create_rectangle(x1, y1, x1 + MW, y1 + 5, fill=bg, outline=ol)


# ── launcher ──────────────────────────────────────────────────────────────────

class OOBLauncher(tk.Toplevel):
    def __init__(self, parent, game_folder: str, mod_folder: str,
                 summaries: list[StateSummary]):
        super().__init__(parent)
        self.game_root = Path(game_folder)
        self.mod_root = Path(mod_folder)
        self.summaries = summaries
        apply_window_chrome(self, "STATEFORGE // OOB EDITOR")
        style_stateforge_ttk(self)
        self.geometry("900x680")
        self.minsize(720, 520)
        self._build()
        bring_to_front(self)
        self.after(60, self._populate)

    def _build(self):
        tk.Frame(self, bg=PALETTE.accent, height=3).pack(fill="x")
        top = tk.Frame(self, bg=PALETTE.bg_void, padx=24, pady=16)
        top.pack(fill="x")
        tk.Label(top, text="ORDER OF BATTLE EDITOR", bg=PALETTE.bg_void,
                 fg=PALETTE.text_primary, font=font(20, "bold")).pack(anchor="w")
        tk.Label(top, text="Design division templates · deploy units · set manpower & stockpiles",
                 bg=PALETTE.bg_void, fg=PALETTE.text_secondary, font=font(10)).pack(anchor="w", pady=(2, 0))
        HelpBox(
            top,
            "OOB workflow",
            "Pick a country, then design templates, deploy starting units, set manpower, and add starting stockpiles. Saves write history/units and patch the country history file.",
            bg=PALETTE.bg_void,
            wraplength=760,
            compact=True,
        ).pack(fill="x", pady=(10, 0))

        body = tk.Frame(self, bg=PALETTE.bg_void, padx=24)
        body.pack(fill="both", expand=True)

        row = tk.Frame(body, bg=PALETTE.bg_void)
        row.pack(fill="x", pady=(0, 8))
        tk.Label(row, text="Search", bg=PALETTE.bg_void, fg=PALETTE.text_secondary,
                 font=font(9, "bold")).pack(side="left")
        self._search_var = tk.StringVar()
        ent = dark_entry(row, textvariable=self._search_var)
        ent.pack(side="left", fill="x", expand=True, padx=(10, 0), ipady=3)
        add_tooltip(ent, "Filter countries by tag.")
        self._search_var.trace_add("write", lambda *_: self._populate())

        wrap = tk.Frame(body, bg=PALETTE.border)
        wrap.pack(fill="both", expand=True, pady=(0, 12))
        wrap.grid_rowconfigure(0, weight=1)
        wrap.grid_columnconfigure(0, weight=1)
        self._canvas = tk.Canvas(wrap, bg=PALETTE.bg_panel, highlightthickness=0)
        sb = ttk.Scrollbar(wrap, orient="vertical", command=self._canvas.yview,
                            style="StateForge.Vertical.TScrollbar")
        self._canvas.configure(yscrollcommand=sb.set)
        self._canvas.grid(row=0, column=0, sticky="nsew", padx=(1, 0), pady=1)
        sb.grid(row=0, column=1, sticky="ns", padx=(0, 1), pady=1)
        self._inner = tk.Frame(self._canvas, bg=PALETTE.bg_panel)
        self._inner_id = self._canvas.create_window((0, 0), window=self._inner, anchor="nw")
        self._inner.bind("<Configure>", lambda _: self._canvas.configure(scrollregion=self._canvas.bbox("all")))
        self._canvas.bind("<Configure>", lambda e: self._canvas.itemconfigure(self._inner_id, width=e.width))

    def _populate(self):
        for w in self._inner.winfo_children():
            w.destroy()

        # Build per-tag state/country info
        counts: dict[str, int] = {}
        for s in self.summaries:
            tag = (s.owner or "").upper()
            if len(tag) >= 2:
                counts[tag] = counts.get(tag, 0) + 1

        q = self._search_var.get().strip().lower()
        shown = 0
        for tag in sorted(counts):
            if q and q not in tag.lower():
                continue
            shown += 1
            has_oob = (self.mod_root / UNITS_REL).exists() and any(
                (self.mod_root / UNITS_REL).glob(f"{tag}*.txt")
            ) or (self.game_root / UNITS_REL).exists() and any(
                (self.game_root / UNITS_REL).glob(f"{tag}*.txt")
            )
            is_new = not _find_country_hist_file(self.game_root / HIST_COUNTRIES_REL, tag)

            row = tk.Frame(self._inner, bg=PALETTE.bg_panel_alt, padx=10, pady=9)
            row.pack(fill="x", padx=8, pady=4)
            left = tk.Frame(row, bg=PALETTE.bg_panel_alt)
            left.pack(side="left", fill="x", expand=True)
            tk.Label(left, text=tag, bg=PALETTE.bg_panel_alt,
                     fg=PALETTE.text_primary, font=font(13, "bold"), anchor="w").pack(fill="x")
            badge_row = tk.Frame(left, bg=PALETTE.bg_panel_alt)
            badge_row.pack(fill="x")
            oob_color = PALETTE.accent_good_bright if has_oob else PALETTE.text_dim
            oob_text = "● Has existing OOB" if has_oob else "○ No existing OOB"
            tk.Label(badge_row, text=oob_text, bg=PALETTE.bg_panel_alt,
                     fg=oob_color, font=font(9)).pack(side="left")
            if is_new:
                tk.Label(badge_row, text="  ★ NEW COUNTRY", bg=PALETTE.bg_panel_alt,
                         fg=PALETTE.accent_warn, font=font(9, "bold")).pack(side="left")
            tk.Label(left, text=f"{counts[tag]} owned state(s) loaded",
                     bg=PALETTE.bg_panel_alt, fg=PALETTE.text_dim, font=font(8)).pack(fill="x")
            FancyButton(row, text="OPEN OOB EDITOR", command=lambda t=tag, n=is_new, h=has_oob: self._open(t, n, h),
                        bg=PALETTE.bg_panel_alt, fg=PALETTE.text_primary, hover_bg=PALETTE.border_bright,
                        border_color=PALETTE.border_bright, height_px=36, font_size=9,
                        min_width_px=170,
                        tooltip=f"Open templates, deployed units, manpower, and stockpiles for {tag}.").pack(side="right")

        if shown == 0:
            tk.Label(self._inner, text="No matching countries found. Make sure states have valid owners.",
                     bg=PALETTE.bg_panel, fg=PALETTE.text_dim, font=font(10)).pack(padx=12, pady=18)

    def _open(self, tag: str, is_new: bool, has_oob: bool):
        def work(progress):
            progress("Loading state province map…", 0.1)
            sp, province_to_state = load_state_province_maps(self.game_root, self.mod_root)
            progress("Scanning existing OOB…", 0.4)
            doc, source = find_existing_oob(tag, self.game_root, self.mod_root, province_to_state)
            progress("Building state list…", 0.8)
            owned = sorted({s.state_id for s in self.summaries if (s.owner or "").upper() == tag})
            progress("Ready.", 1.0)
            return sp, doc, source, owned

        holder = LoadingScreen.run_blocking(
            self, f"Opening OOB editor for {tag}", work,
            hint="Reading state province mapping and scanning existing OOB files.",
        )
        if holder.cancelled or holder.error:
            if holder.error:
                dialogs.show_error(self, "Load Failed",
                                   f"Failed to load OOB data for {tag}.",
                                   detail=str(holder.error))
            return
        sp, doc, source, owned = holder.result

        if doc and has_oob:
            # Ask: import the existing file, or start fresh?
            choice = dialogs.show_oob_choice(self, tag, source)
            if choice == "cancel":
                return
            elif choice == "fresh":
                doc = OOBDocument(tag=tag)
            # else "import" — use the loaded doc as-is

        elif not doc and not has_oob:
            # New country with zero OOB: offer to generate a default
            want_default = dialogs.show_yesno(
                self,
                f"No OOB Found — {tag}",
                f"{tag} has no existing OOB in the game or mod folder.",
                detail=(
                    "Generate a default starting OOB?\n"
                    "• 15 infantry divisions (medium strength, seasoned)\n"
                    "• Engineer + recon support companies\n"
                    "• 500,000 starting manpower\n"
                    "• Basic equipment stockpile"
                ),
                yes_label="GENERATE DEFAULT",
                no_label="START BLANK",
            )
            if want_default:
                doc = generate_default_oob(tag, owned)
            else:
                doc = OOBDocument(tag=tag)

        elif not doc:
            doc = OOBDocument(tag=tag)

        OOBEditor(self, self.game_root, self.mod_root, self.summaries,
                  tag, doc, sp, source_label=source)


# ── main editor ───────────────────────────────────────────────────────────────

class OOBEditor(tk.Toplevel):
    def __init__(self, parent, game_root: Path, mod_root: Path,
                 summaries: list[StateSummary], tag: str,
                 doc: OOBDocument, state_provinces: dict[int, int],
                 source_label: str = ""):
        super().__init__(parent)
        self.game_root = game_root
        self.mod_root = mod_root
        self.summaries = summaries
        self.tag = tag
        self.doc = doc
        self.state_provinces = state_provinces
        self._selected_tpl: OOBTemplate | None = doc.templates[0] if doc.templates else None
        self._dirty = False

        apply_window_chrome(self, f"OOB EDITOR // {tag}")
        style_stateforge_ttk(self)
        self.geometry("1480x900")
        self.minsize(1200, 720)
        self._build_ui(source_label)
        bring_to_front(self)

    # ── UI construction ────────────────────────────────────────────────

    def _build_ui(self, source_label: str):
        tk.Frame(self, bg=PALETTE.accent, height=3).pack(fill="x")

        # Toolbar
        tb = tk.Frame(self, bg=PALETTE.bg_panel, height=56)
        tb.pack(fill="x")
        tb.pack_propagate(False)
        left = tk.Frame(tb, bg=PALETTE.bg_panel)
        left.pack(side="left", padx=10, pady=8)
        FancyButton(left, text="＋ NEW TEMPLATE", command=self._new_template,
                    bg="#26391f", fg=PALETTE.accent_good_bright, hover_bg="#314b29",
                    border_color=PALETTE.accent_good, height_px=38, font_size=9, min_width_px=155,
                    tooltip="Add a blank division template to the OOB document."
                    ).pack(side="left", padx=(0, 7))
        FancyButton(left, text="GENERATE DEFAULT OOB", command=self._gen_default,
                    bg=PALETTE.bg_panel_alt, fg=PALETTE.text_primary, hover_bg=PALETTE.border_bright,
                    border_color=PALETTE.border_bright, height_px=38, font_size=9, min_width_px=200,
                    tooltip="Replace the current document with StateForge's default starter OOB."
                    ).pack(side="left", padx=(0, 7))
        FancyButton(left, text="WRITE / SAVE", command=self._save,
                    bg=PALETTE.bg_panel_alt, fg=PALETTE.text_primary, hover_bg=PALETTE.border_bright,
                    border_color=PALETTE.border_bright, height_px=38, font_size=9, min_width_px=138,
                    tooltip="Validate and write OOB files into the mod folder."
                    ).pack(side="left", padx=(0, 7))

        right = tk.Frame(tb, bg=PALETTE.bg_panel)
        right.pack(side="right", padx=12)
        src_col = PALETTE.accent_good_bright if source_label == "mod" else PALETTE.text_secondary
        src_text = f"Source: {source_label.upper()}" if source_label else "NEW"
        tk.Label(right, text=f"{self.tag}  ·  {src_text}", bg=PALETTE.bg_panel,
                 fg=src_col, font=font(10, "bold")).pack(anchor="e")
        self._dirty_lbl = tk.Label(right, text="", bg=PALETTE.bg_panel,
                                   fg=PALETTE.accent_warn, font=font(9, "bold"))
        self._dirty_lbl.pack(anchor="e")

        # Three-pane body
        body = tk.PanedWindow(self, orient="horizontal", sashwidth=4, bg=PALETTE.border, bd=0)
        body.pack(fill="both", expand=True, padx=0, pady=0)

        left_panel = tk.Frame(body, bg=PALETTE.bg_panel)
        mid_panel = tk.Frame(body, bg=PALETTE.bg_void)
        right_panel = tk.Frame(body, bg=PALETTE.bg_panel)

        body.add(left_panel, minsize=220, width=250)
        body.add(mid_panel,  minsize=500, width=560)
        body.add(right_panel, minsize=380, width=680)

        self._build_template_panel(left_panel)
        self._build_designer_panel(mid_panel)
        self._build_deploy_panel(right_panel)

    # ── LEFT: template list ────────────────────────────────────────────

    def _build_template_panel(self, parent: tk.Frame):
        SectionHeader(parent, "Division Templates", bg=PALETTE.bg_panel
                      ).pack(fill="x", padx=10, pady=(10, 6))
        HelpBox(
            parent,
            "Templates",
            "Click a template to edit its battalions and support companies. Deployed units reference these template names.",
            bg=PALETTE.bg_panel,
            wraplength=220,
            compact=True,
        ).pack(fill="x", padx=10, pady=(0, 6))

        wrap = tk.Frame(parent, bg=PALETTE.border)
        wrap.pack(fill="both", expand=True, padx=8, pady=(0, 8))
        self._tpl_list = tk.Listbox(wrap, bg=PALETTE.bg_panel_alt, fg=PALETTE.text_primary,
                                    selectbackground=PALETTE.accent_dim, activestyle="none",
                                    relief="flat", highlightthickness=0, font=font(10),
                                    exportselection=False)
        self._tpl_list.pack(fill="both", expand=True, padx=1, pady=1)
        self._tpl_list.bind("<<ListboxSelect>>", self._on_tpl_select)
        add_tooltip(self._tpl_list, "Select a template to edit it in the center designer.")
        self._refresh_tpl_list()

        btn_row = tk.Frame(parent, bg=PALETTE.bg_panel)
        btn_row.pack(fill="x", padx=8, pady=(0, 8))
        FancyButton(btn_row, text="RENAME", command=self._rename_template,
                    bg=PALETTE.bg_panel_alt, fg=PALETTE.text_primary, hover_bg=PALETTE.border_bright,
                    border_color=PALETTE.border_bright, height_px=30, font_size=8, min_width_px=90
                    ).pack(side="left", padx=(0, 4))
        FancyButton(btn_row, text="DELETE", command=self._delete_template,
                    bg="#4a2119", fg=PALETTE.accent_danger_bright, hover_bg="#5d2a1f",
                    border_color=PALETTE.accent_danger, height_px=30, font_size=8, min_width_px=90
                    ).pack(side="left")

    def _refresh_tpl_list(self):
        self._tpl_list.delete(0, "end")
        for tpl in self.doc.templates:
            counts = tpl.summary_counts()
            main = next((BATTALION_TYPES.get(k, k) for k in counts), "Empty")
            w = tpl.combat_width()
            self._tpl_list.insert("end", f"  {tpl.name}")
            # Tooltip-style: re-use hover/title in list
        # Re-select
        if self._selected_tpl and self._selected_tpl in self.doc.templates:
            idx = self.doc.templates.index(self._selected_tpl)
            self._tpl_list.selection_set(idx)
            self._tpl_list.see(idx)

    def _on_tpl_select(self, _event=None):
        sel = self._tpl_list.curselection()
        if not sel:
            return
        idx = sel[0]
        if idx < len(self.doc.templates):
            self._selected_tpl = self.doc.templates[idx]
            self._grid.set_template(self._selected_tpl)
            self._update_stats()

    # ── MIDDLE: division designer ──────────────────────────────────────

    def _build_designer_panel(self, parent: tk.Frame):
        SectionHeader(parent, "Division Designer", bg=PALETTE.bg_void
                      ).pack(fill="x", padx=10, pady=(10, 4))
        HelpBox(
            parent,
            "Designer grid",
            "Click any slot to change its battalion or support type. The grid writes HOI4 division_template regiments and support companies.",
            bg=PALETTE.bg_void,
            wraplength=500,
            compact=True,
        ).pack(fill="x", padx=10, pady=(0, 8))

        # Template name bar
        name_row = tk.Frame(parent, bg=PALETTE.bg_void, padx=10)
        name_row.pack(fill="x", pady=(6, 4))
        tk.Label(name_row, text="TEMPLATE NAME", bg=PALETTE.bg_void,
                 fg=PALETTE.text_secondary, font=font(8, "bold")).pack(side="left")
        self._tpl_name_var = tk.StringVar()
        name_ent = dark_entry(name_row, textvariable=self._tpl_name_var)
        name_ent.pack(side="left", fill="x", expand=True, padx=(8, 0), ipady=3)
        add_tooltip(name_ent, "Template name used by deployed divisions. Keep it unique inside this country's OOB.")
        self._tpl_name_var.trace_add("write", self._on_name_change)

        # Grid
        grid_wrap = tk.Frame(parent, bg=PALETTE.bg_void, padx=10)
        grid_wrap.pack(anchor="w", pady=(4, 4))
        self._grid = DivisionGrid(grid_wrap, on_change=self._on_grid_change)
        self._grid.pack()

        # Stats panel
        stats_frame = tk.Frame(parent, bg=PALETTE.bg_panel_alt, padx=10, pady=8)
        stats_frame.pack(fill="x", padx=10, pady=(6, 4))
        tk.Label(stats_frame, text="TEMPLATE STATS", bg=PALETTE.bg_panel_alt,
                 fg=PALETTE.text_secondary, font=font(8, "bold")).pack(anchor="w")
        self._stats_lbl = tk.Label(stats_frame, text="—", bg=PALETTE.bg_panel_alt,
                                   fg=PALETTE.text_primary, font=font(9, mono=True),
                                   justify="left", anchor="w")
        self._stats_lbl.pack(fill="x")

        # Load template into grid
        self._grid.set_template(self._selected_tpl)
        if self._selected_tpl:
            self._tpl_name_var.set(self._selected_tpl.name)
        self._update_stats()

    def _on_name_change(self, *_):
        tpl = self._selected_tpl
        if not tpl:
            return
        new_name = self._tpl_name_var.get()
        if new_name != tpl.name:
            tpl.name = new_name
            self._refresh_tpl_list()
            self._refresh_deploy_template_combo()
            self._set_dirty()

    def _on_grid_change(self):
        self._update_stats()
        self._set_dirty()

    def _update_stats(self):
        tpl = self._selected_tpl
        if not tpl:
            self._stats_lbl.config(text="No template selected.")
            return
        counts = tpl.summary_counts()
        lines = []
        for ut, n in sorted(counts.items(), key=lambda x: -x[1]):
            label = BATTALION_TYPES.get(ut, ut)
            lines.append(f"  {label:20s} × {n}")
        sups = [SUPPORT_TYPES.get(s.unit_type, s.unit_type) for s in sorted(tpl.support, key=lambda s: s.x)]
        lines.append(f"  Support:  {', '.join(sups) if sups else 'None'}")
        lines.append(f"  Width ≈ {tpl.combat_width():.0f}  ·  Regiments: {len(tpl.regiments)}")
        self._stats_lbl.config(text="\n".join(lines) if lines else "Empty template.")

    # ── RIGHT: deploy + country setup ─────────────────────────────────

    def _build_deploy_panel(self, parent: tk.Frame):
        sb = ttk.Scrollbar(parent, orient="vertical",
                           style="StateForge.Vertical.TScrollbar")
        sb.pack(side="right", fill="y")
        self._dp_canvas = tk.Canvas(parent, bg=PALETTE.bg_panel,
                                    highlightthickness=0, yscrollcommand=sb.set)
        self._dp_canvas.pack(side="left", fill="both", expand=True)
        sb.configure(command=self._dp_canvas.yview)
        self._dp_body = tk.Frame(self._dp_canvas, bg=PALETTE.bg_panel)
        self._dp_win_id = self._dp_canvas.create_window(
            (0, 0), window=self._dp_body, anchor="nw")
        self._dp_body.bind("<Configure>", self._on_dp_body_configure)
        self._dp_canvas.bind("<Configure>", self._on_dp_canvas_configure)
        self._build_deploy_content()
        self.after(120, self._on_dp_body_configure)

    def _on_dp_body_configure(self, _event=None):
        try:
            self._dp_canvas.configure(scrollregion=self._dp_canvas.bbox("all"))
        except (tk.TclError, AttributeError):
            pass

    def _on_dp_canvas_configure(self, event):
        try:
            self._dp_canvas.itemconfigure(self._dp_win_id, width=event.width)
            self.after_idle(self._on_dp_body_configure)
        except (tk.TclError, AttributeError):
            pass

    def _build_deploy_content(self):
        for w in self._dp_body.winfo_children():
            w.destroy()
        p = self._dp_body

        # ── Deploy Section ─────────────────────────────────────────────
        SectionHeader(p, "Deploy Divisions", bg=PALETTE.bg_panel
                      ).pack(fill="x", padx=10, pady=(10, 4))
        HelpBox(
            p,
            "Deployment",
            "Choose a template, choose an owned spawn state, set count/experience/equipment, then add divisions to the starting OOB.",
            bg=PALETTE.bg_panel,
            wraplength=560,
            compact=True,
        ).pack(fill="x", padx=10, pady=(0, 8))

        def lbl(text):
            tk.Label(p, text=text, bg=PALETTE.bg_panel, fg=PALETTE.text_secondary,
                     font=font(8, "bold"), anchor="w").pack(fill="x", padx=12, pady=(5, 1))

        # Template chooser
        lbl("TEMPLATE")
        self._deploy_tpl_var = tk.StringVar()
        tpl_names = [t.name for t in self.doc.templates] or ["(no templates)"]
        if self._selected_tpl and self._selected_tpl.name in tpl_names:
            self._deploy_tpl_var.set(self._selected_tpl.name)
        elif tpl_names:
            self._deploy_tpl_var.set(tpl_names[0])
        self._deploy_tpl_combo = ttk.Combobox(
            p, textvariable=self._deploy_tpl_var, values=tpl_names,
            style="StateForge.TCombobox")
        self._deploy_tpl_combo.pack(fill="x", padx=12)
        add_tooltip(self._deploy_tpl_combo, "Template these new starting divisions will use.")

        # State chooser
        lbl("SPAWN STATE  (first province in state)")
        self._deploy_state_var = tk.StringVar()
        owned_by_id = {
            s.state_id: s
            for s in self.summaries
            if (s.owner or "").upper() == self.tag
        }
        owned_states = [owned_by_id[sid] for sid in sorted(owned_by_id)]
        state_labels = [f"{s.state_id} — {s.name}" for s in owned_states]
        if state_labels:
            self._deploy_state_var.set(state_labels[0])
        self._deploy_state_combo = ttk.Combobox(
            p, textvariable=self._deploy_state_var, values=state_labels,
            style="StateForge.TCombobox")
        self._deploy_state_combo.pack(fill="x", padx=12)
        add_tooltip(self._deploy_state_combo, "Owned state where divisions will spawn at game start.")

        # Name prefix
        lbl("DIVISION NAME PREFIX")
        self._deploy_name_var = tk.StringVar(
            value=self._selected_tpl.name if self._selected_tpl else "Infantry Division")
        name_entry = dark_entry(p, textvariable=self._deploy_name_var)
        name_entry.pack(fill="x", padx=12, ipady=3)
        add_tooltip(name_entry, "Prefix used to name units as 1. PREFIX, 2. PREFIX, and so on.")
        tk.Label(p, text="Named '1. PREFIX', '2. PREFIX', etc.",
                 bg=PALETTE.bg_panel, fg=PALETTE.text_dim, font=font(7), anchor="w"
                 ).pack(fill="x", padx=12)

        # Count / Experience / Equipment
        nums_row = tk.Frame(p, bg=PALETTE.bg_panel)
        nums_row.pack(fill="x", padx=12, pady=(6, 0))
        for lbl_text, var_attr, default, hint in [
            ("COUNT", "_deploy_count_var", "5", "1–99"),
            ("EXPERIENCE", "_deploy_exp_var", "0.3", "0=raw  1=vet"),
            ("EQUIPMENT", "_deploy_eqp_var", "1.0", "0=none  1=full"),
        ]:
            col = tk.Frame(nums_row, bg=PALETTE.bg_panel)
            col.pack(side="left", fill="x", expand=True, padx=(0, 6))
            tk.Label(col, text=lbl_text, bg=PALETTE.bg_panel, fg=PALETTE.text_secondary,
                     font=font(7, "bold"), anchor="w").pack(fill="x")
            var = tk.StringVar(value=default)
            setattr(self, var_attr, var)
            num_entry = dark_entry(col, textvariable=var)
            num_entry.pack(fill="x", ipady=3)
            add_tooltip(num_entry, f"{lbl_text}: {hint}.")
            tk.Label(col, text=hint, bg=PALETTE.bg_panel, fg=PALETTE.text_dim,
                     font=font(6), anchor="w").pack(fill="x")

        FancyButton(p, text="＋  ADD DIVISIONS", command=self._add_divisions,
                    bg="#26391f", fg=PALETTE.accent_good_bright, hover_bg="#314b29",
                    border_color=PALETTE.accent_good, height_px=40, font_size=10, min_width_px=200,
                    tooltip="Append this deployment batch to the OOB document."
                    ).pack(fill="x", padx=12, pady=(10, 0))

        # ── Division Deployment Chart ──────────────────────────────────
        tk.Frame(p, bg=PALETTE.border, height=1).pack(fill="x", padx=10, pady=(14, 0))
        SectionHeader(p, "Division Deployment Chart", bg=PALETTE.bg_panel
                      ).pack(fill="x", padx=10, pady=(4, 2))
        tk.Label(p, text="Deployed divisions grouped by template and spawn state.",
                 bg=PALETTE.bg_panel, fg=PALETTE.text_dim, font=font(7), anchor="w"
                 ).pack(fill="x", padx=12, pady=(0, 6))
        self._deploy_chart_frame = tk.Frame(p, bg=PALETTE.bg_panel)
        self._deploy_chart_frame.pack(fill="x", padx=10)
        self._refresh_deploy_chart()

        FancyButton(p, text="CLEAR ALL UNITS", command=self._clear_all_units,
                    bg="#4a2119", fg=PALETTE.accent_danger_bright, hover_bg="#5d2a1f",
                    border_color=PALETTE.accent_danger, height_px=28, font_size=8, min_width_px=150,
                    tooltip="Remove every deployed starting unit from this OOB document."
                    ).pack(anchor="w", padx=12, pady=(8, 0))

        # ── Country Setup ──────────────────────────────────────────────
        tk.Frame(p, bg=PALETTE.border, height=1).pack(fill="x", padx=10, pady=(16, 0))
        SectionHeader(p, "Country Setup", bg=PALETTE.bg_panel
                      ).pack(fill="x", padx=10, pady=(4, 4))

        # Manpower with quick-adjust buttons
        mp_sec = tk.Frame(p, bg=PALETTE.bg_panel)
        mp_sec.pack(fill="x", padx=12, pady=(4, 0))
        tk.Label(mp_sec, text="STARTING MANPOWER", bg=PALETTE.bg_panel,
                 fg=PALETTE.text_secondary, font=font(8, "bold"), anchor="w").pack(fill="x")
        mp_row = tk.Frame(mp_sec, bg=PALETTE.bg_panel)
        mp_row.pack(fill="x", pady=(2, 0))
        self._manpower_var = tk.StringVar(value=str(self.doc.manpower))
        self._manpower_var.trace_add("write", lambda *_: self._sync_manpower())
        mp_entry = dark_entry(mp_row, textvariable=self._manpower_var)
        mp_entry.pack(side="left", fill="x", expand=True, ipady=4)
        add_tooltip(mp_entry, "Starting manpower in raw men, not thousands.")
        for btn_lbl, delta in [("-50k", -50_000), ("+50k", 50_000)]:
            FancyButton(mp_row, text=btn_lbl,
                        command=lambda d=delta: self._adjust_manpower(d),
                        bg=PALETTE.bg_panel_alt, fg=PALETTE.text_primary,
                        hover_bg=PALETTE.border_bright, border_color=PALETTE.border_bright,
                        height_px=30, font_size=8, min_width_px=52
                        ).pack(side="left", padx=(4, 0))
        tk.Label(mp_sec, text="Raw units (not thousands). 500000 = 500k men.",
                 bg=PALETTE.bg_panel, fg=PALETTE.text_dim, font=font(7), anchor="w"
                 ).pack(fill="x", pady=(2, 0))

        # Stockpiles
        tk.Frame(p, bg=PALETTE.border, height=1).pack(fill="x", padx=10, pady=(14, 0))
        tk.Label(p, text="EQUIPMENT STOCKPILES", bg=PALETTE.bg_panel,
                 fg=PALETTE.text_secondary, font=font(9, "bold"), anchor="w"
                 ).pack(fill="x", padx=12, pady=(8, 2))
        tk.Label(p, text="Equipment added to the country's stockpile at game start.",
                 bg=PALETTE.bg_panel, fg=PALETTE.text_dim, font=font(7),
                 wraplength=360, anchor="w").pack(fill="x", padx=12, pady=(0, 6))
        self._stockpile_frame = tk.Frame(p, bg=PALETTE.bg_panel)
        self._stockpile_frame.pack(fill="x", padx=12)
        self._refresh_stockpile_list()
        FancyButton(p, text="＋ ADD STOCKPILE ENTRY", command=self._add_stockpile,
                    bg=PALETTE.bg_panel_alt, fg=PALETTE.text_primary, hover_bg=PALETTE.border_bright,
                    border_color=PALETTE.border_bright, height_px=32, font_size=8, min_width_px=190,
                    tooltip="Add equipment to this country's starting stockpile."
                    ).pack(anchor="w", padx=12, pady=(8, 20))
        self.after_idle(self._on_dp_body_configure)

    # ── deploy helpers ─────────────────────────────────────────────────

    def _refresh_deploy_template_combo(self):
        try:
            names = [t.name for t in self.doc.templates] or ["(no templates)"]
            self._deploy_tpl_combo.configure(values=names)
            if self._selected_tpl and self._selected_tpl.name in names:
                self._deploy_tpl_var.set(self._selected_tpl.name)
        except (AttributeError, tk.TclError):
            pass

    def _refresh_deploy_chart(self):
        for w in self._deploy_chart_frame.winfo_children():
            w.destroy()

        if not self.doc.units:
            tk.Label(self._deploy_chart_frame,
                     text="No divisions deployed yet.\nAdd some using the form above.",
                     bg=PALETTE.bg_panel, fg=PALETTE.text_dim, font=font(9),
                     justify="left", anchor="w").pack(anchor="w", pady=8)
            self.after_idle(self._on_dp_body_configure)
            return

        by_tpl: dict[str, list] = {}
        for u in self.doc.units:
            by_tpl.setdefault(u.template, []).append(u)
        tpl_map = {t.name: t for t in self.doc.templates}

        for tpl_name, units in by_tpl.items():
            by_state: dict[int, int] = {}
            for u in units:
                by_state[u.state_id] = by_state.get(u.state_id, 0) + 1
            state_parts = []
            for sid, cnt in sorted(by_state.items()):
                sname = next((s.name for s in self.summaries if s.state_id == sid), str(sid))
                state_parts.append(f"{sname} ×{cnt}")
            tpl_obj = tpl_map.get(tpl_name)

            card = tk.Frame(self._deploy_chart_frame, bg=PALETTE.bg_panel_alt)
            card.pack(fill="x", pady=(0, 6))
            tk.Frame(card, bg=PALETTE.accent_dim, height=2).pack(fill="x")

            hdr = tk.Frame(card, bg=PALETTE.bg_panel_alt, padx=8, pady=6)
            hdr.pack(fill="x")
            name_col = PALETTE.accent_good_bright if tpl_obj else PALETTE.accent_warn
            tk.Label(hdr, text=tpl_name, bg=PALETTE.bg_panel_alt, fg=name_col,
                     font=font(10, "bold"), anchor="w").pack(side="left", fill="x", expand=True)
            tk.Label(hdr, text=f"× {len(units)}", bg=PALETTE.bg_panel_alt,
                     fg=PALETTE.accent, font=font(11, "bold")).pack(side="right")

            body = tk.Frame(card, bg=PALETTE.bg_panel_alt, padx=8, pady=0)
            body.pack(fill="x", pady=(0, 6))

            if tpl_obj:
                mg = _MiniGrid(body, tpl_obj)
                mg.pack(side="left", padx=(0, 10), anchor="n")
                info = tk.Frame(body, bg=PALETTE.bg_panel_alt)
                info.pack(side="left", fill="x", expand=True, anchor="n")
                counts = tpl_obj.summary_counts()
                if counts:
                    parts = []
                    for ut, n in sorted(counts.items(), key=lambda x: -x[1]):
                        label = BATTALION_TYPES.get(ut, ut[:5].upper())
                        parts.append(f"{n}×{label}")
                    tk.Label(info, text="  ".join(parts),
                             bg=PALETTE.bg_panel_alt, fg=PALETTE.text_primary,
                             font=font(8, mono=True), anchor="w",
                             wraplength=210, justify="left").pack(fill="x")
                sups = [SUPPORT_TYPES.get(s.unit_type, s.unit_type)
                        for s in sorted(tpl_obj.support, key=lambda s: s.x)]
                if sups:
                    tk.Label(info, text="Support: " + ", ".join(sups),
                             bg=PALETTE.bg_panel_alt, fg=PALETTE.text_secondary,
                             font=font(7), anchor="w",
                             wraplength=210, justify="left").pack(fill="x", pady=(2, 0))
                tk.Label(
                    info,
                    text=f"Width ≈ {tpl_obj.combat_width():.0f}  ·  {len(tpl_obj.regiments)} regiments",
                    bg=PALETTE.bg_panel_alt, fg=PALETTE.text_dim,
                    font=font(7), anchor="w").pack(fill="x", pady=(2, 0))
            else:
                tk.Label(body, text=f'⚠  Template "{tpl_name}" deleted.',
                         bg=PALETTE.bg_panel_alt, fg=PALETTE.accent_warn,
                         font=font(8), anchor="w").pack(anchor="w")

            if state_parts:
                dep = tk.Frame(card, bg=PALETTE.code_bg, padx=8, pady=4)
                dep.pack(fill="x")
                tk.Label(dep, text="SPAWN LOCATIONS:", bg=PALETTE.code_bg,
                         fg=PALETTE.text_dim, font=font(7, "bold"), anchor="w").pack(anchor="w")
                tk.Label(dep, text="  ".join(state_parts),
                         bg=PALETTE.code_bg, fg=PALETTE.text_primary, font=font(8, mono=True),
                         anchor="w", wraplength=340, justify="left").pack(fill="x")

            bf = tk.Frame(card, bg=PALETTE.bg_panel_alt, padx=8, pady=4)
            bf.pack(fill="x", pady=(0, 2))
            tn = tpl_name
            FancyButton(bf, text="REMOVE BATCH",
                        command=lambda n=tn: self._remove_batch(n),
                        bg="#4a2119", fg=PALETTE.accent_danger_bright, hover_bg="#5d2a1f",
                        border_color=PALETTE.accent_danger, height_px=26, font_size=8,
                        min_width_px=140).pack(anchor="w")

        self.after_idle(self._on_dp_body_configure)

    def _remove_batch(self, tpl_name: str):
        count = sum(1 for u in self.doc.units if u.template == tpl_name)
        if not count:
            return
        if dialogs.show_yesno(
            self, "Remove Batch",
            f'Remove all {count} divisions using template "{tpl_name}"?',
            yes_label="REMOVE", no_label="CANCEL", yes_danger=True,
        ):
            self.doc.units = [u for u in self.doc.units if u.template != tpl_name]
            self._set_dirty()
            self._refresh_deploy_chart()

    def _add_divisions(self):
        tpl_name = self._deploy_tpl_var.get().strip()
        if not tpl_name or tpl_name == "(no templates)":
            dialogs.show_warning(self, "No Template", "Create a division template first before deploying units.")
            return
        if not any(t.name == tpl_name for t in self.doc.templates):
            dialogs.show_warning(self, "Template Not Found", f'Template "{tpl_name}" does not exist.')
            return
        state_str = self._deploy_state_var.get().strip()
        if not state_str:
            dialogs.show_warning(self, "No State", "Select a spawn state for these divisions.")
            return
        try:
            state_id = int(state_str.split(" ")[0])
        except (ValueError, IndexError):
            dialogs.show_warning(self, "Invalid State", "Could not parse state ID from selection.")
            return
        try:
            count = max(1, min(99, int(self._deploy_count_var.get())))
        except ValueError:
            count = 1
        try:
            exp = max(0.0, min(1.0, float(self._deploy_exp_var.get())))
        except ValueError:
            exp = 0.3
        try:
            eqp = max(0.0, min(1.0, float(self._deploy_eqp_var.get())))
        except ValueError:
            eqp = 1.0
        name_prefix = self._deploy_name_var.get().strip() or tpl_name
        # Compute next index for numbering
        existing = [u for u in self.doc.units if u.template == tpl_name]
        start_idx = len(existing) + 1
        for i in range(count):
            self.doc.units.append(OOBUnit(
                name=f"{start_idx + i}. {name_prefix}",
                template=tpl_name,
                state_id=state_id,
                experience=exp,
                equipment=eqp,
            ))
        self._set_dirty()
        self._refresh_deploy_chart()

    def _remove_unit(self, unit: OOBUnit):
        self.doc.units.remove(unit)
        self._set_dirty()
        self._refresh_deploy_chart()

    def _clear_all_units(self):
        if not self.doc.units:
            return
        if dialogs.show_yesno(self, "Clear All Units",
                               f"Remove all {len(self.doc.units)} deployed divisions?",
                               yes_label="CLEAR ALL", no_label="CANCEL", yes_danger=True):
            self.doc.units.clear()
            self._set_dirty()
            self._refresh_deploy_chart()

    # ── manpower + stockpile ───────────────────────────────────────────

    def _sync_manpower(self):
        try:
            self.doc.manpower = max(0, int(self._manpower_var.get()))
            self._set_dirty()
        except ValueError:
            pass

    def _adjust_manpower(self, delta: int):
        try:
            current = int(self._manpower_var.get())
        except ValueError:
            current = 0
        self._manpower_var.set(str(max(0, current + delta)))

    def _refresh_stockpile_list(self):
        for w in self._stockpile_frame.winfo_children():
            w.destroy()
        for i, s in enumerate(self.doc.stockpiles):
            row = tk.Frame(self._stockpile_frame, bg=PALETTE.bg_panel)
            row.pack(fill="x", pady=(0, 4))
            tk.Label(row, text=s.equipment_type, bg=PALETTE.bg_panel,
                     fg=PALETTE.accent, font=font(9, mono=True), anchor="w", width=30
                     ).pack(side="left")
            v = tk.StringVar(value=str(s.amount))
            ent = dark_entry(row, textvariable=v, width=8)
            ent.pack(side="left", ipady=3, padx=(4, 4))

            def _sync(val, idx=i, sv=v):
                try:
                    self.doc.stockpiles[idx].amount = max(0, int(sv.get()))
                    self._set_dirty()
                except (ValueError, IndexError):
                    pass

            v.trace_add("write", lambda *_, idx=i, sv=v: _sync(None, idx, sv))
            FancyButton(row, text="✕", command=lambda idx=i: self._remove_stockpile(idx),
                        bg="#4a2119", fg=PALETTE.accent_danger_bright, hover_bg="#5d2a1f",
                        border_color=PALETTE.accent_danger, height_px=24, font_size=8, min_width_px=28
                        ).pack(side="right")
        self.after_idle(self._on_dp_body_configure)

    def _add_stockpile(self):
        dlg = tk.Toplevel(self)
        dlg.configure(bg=PALETTE.bg_void)
        dlg.geometry("460x520")
        dlg.grab_set()
        try:
            apply_window_chrome(dlg, "ADD STOCKPILE ENTRY")
        except Exception:
            pass
        bring_to_front(dlg)

        tk.Frame(dlg, bg=PALETTE.accent, height=3).pack(fill="x")
        tk.Label(dlg, text="SELECT EQUIPMENT TYPE", bg=PALETTE.bg_void,
                 fg=PALETTE.text_primary, font=font(12, "bold"), padx=14, pady=10).pack(anchor="w")

        sv = tk.StringVar()
        dark_entry(dlg, textvariable=sv).pack(fill="x", padx=12, ipady=3)
        tk.Label(dlg, text="Search or type a custom equipment ID:", bg=PALETTE.bg_void,
                 fg=PALETTE.text_dim, font=font(8)).pack(anchor="w", padx=12)

        wrap = tk.Frame(dlg, bg=PALETTE.border)
        wrap.pack(fill="both", expand=True, padx=12, pady=(4, 4))
        lb = tk.Listbox(wrap, bg=PALETTE.bg_panel_alt, fg=PALETTE.text_primary,
                        selectbackground=PALETTE.accent_dim, activestyle="none",
                        relief="flat", highlightthickness=0, font=font(10), exportselection=False)
        sbr = ttk.Scrollbar(wrap, orient="vertical", command=lb.yview,
                            style="StateForge.Vertical.TScrollbar")
        lb.configure(yscrollcommand=sbr.set)
        lb.pack(side="left", fill="both", expand=True, padx=(1, 0), pady=1)
        sbr.pack(side="right", fill="y", padx=(0, 1), pady=1)

        shown: list[str] = []

        def refresh(*_):
            nonlocal shown
            q = sv.get().strip().lower()
            shown = [e for e in EQUIPMENT_TYPES if not q or q in e]
            lb.delete(0, "end")
            for e in shown:
                lb.insert("end", f"  {e}")

        sv.trace_add("write", refresh)
        refresh()

        amt_var = tk.StringVar(value="1000")
        amt_row = tk.Frame(dlg, bg=PALETTE.bg_panel, padx=12, pady=4)
        amt_row.pack(fill="x")
        tk.Label(amt_row, text="AMOUNT", bg=PALETTE.bg_panel, fg=PALETTE.text_secondary,
                 font=font(8, "bold")).pack(side="left")
        dark_entry(amt_row, textvariable=amt_var, width=10).pack(side="left", padx=(8, 0), ipady=3)

        def confirm():
            eq = sv.get().strip() or (shown[lb.curselection()[0]] if lb.curselection() else "")
            eq = eq.strip()
            if not eq:
                dialogs.show_warning(dlg, "No Equipment Type", "Type or select an equipment type first.")
                return
            try:
                amount = max(1, int(amt_var.get()))
            except ValueError:
                amount = 1000
            self.doc.stockpiles.append(OOBStockpile(eq, amount))
            self._set_dirty()
            self._refresh_stockpile_list()
            dlg.destroy()

        lb.bind("<<ListboxSelect>>", lambda _e: sv.set(shown[lb.curselection()[0]].strip() if lb.curselection() else ""))
        lb.bind("<Double-Button-1>", lambda _e: confirm())

        btn_row = tk.Frame(dlg, bg=PALETTE.bg_panel, padx=12, pady=8)
        btn_row.pack(fill="x")
        FancyButton(btn_row, text="CANCEL", command=dlg.destroy,
                    bg=PALETTE.bg_panel_alt, fg=PALETTE.text_primary, hover_bg=PALETTE.border_bright,
                    border_color=PALETTE.border_bright, height_px=32, font_size=9, min_width_px=90
                    ).pack(side="right", padx=(6, 0))
        FancyButton(btn_row, text="ADD STOCKPILE", command=confirm,
                    bg="#26391f", fg=PALETTE.accent_good_bright, hover_bg="#314b29",
                    border_color=PALETTE.accent_good, height_px=32, font_size=9, min_width_px=150
                    ).pack(side="right")

    def _remove_stockpile(self, idx: int):
        if 0 <= idx < len(self.doc.stockpiles):
            del self.doc.stockpiles[idx]
            self._set_dirty()
            self._refresh_stockpile_list()

    # ── template operations ────────────────────────────────────────────

    def _new_template(self):
        name = dialogs.ask_string(
            self, "New Template",
            "Enter a name for the new division template:",
            initial="New Division",
        )
        if not name or not name.strip():
            return
        tpl = OOBTemplate(name=name.strip())
        self.doc.templates.append(tpl)
        self._selected_tpl = tpl
        self._refresh_tpl_list()
        self._refresh_deploy_template_combo()
        self._grid.set_template(tpl)
        self._tpl_name_var.set(tpl.name)
        self._update_stats()
        self._set_dirty()

    def _rename_template(self):
        tpl = self._selected_tpl
        if not tpl:
            dialogs.show_warning(self, "No Template", "Select a template from the list first.")
            return
        name = dialogs.ask_string(self, "Rename Template",
                                   "Enter a new name for this division template:",
                                   initial=tpl.name)
        if name and name.strip():
            old = tpl.name
            tpl.name = name.strip()
            # Update references in deployed units
            for u in self.doc.units:
                if u.template == old:
                    u.template = tpl.name
            self._refresh_tpl_list()
            self._refresh_deploy_template_combo()
            self._refresh_deploy_chart()
            self._tpl_name_var.set(tpl.name)
            self._set_dirty()

    def _delete_template(self):
        tpl = self._selected_tpl
        if not tpl:
            return
        in_use = sum(1 for u in self.doc.units if u.template == tpl.name)
        msg = f'Delete template "{tpl.name}"?'
        if in_use:
            msg += f"\n\n⚠ {in_use} deployed division(s) use this template. They will remain in the list but reference a deleted template."
        if not dialogs.show_yesno(self, "Delete Template", msg,
                                   yes_label="DELETE", no_label="CANCEL", yes_danger=True):
            return
        self.doc.templates.remove(tpl)
        self._selected_tpl = self.doc.templates[0] if self.doc.templates else None
        self._refresh_tpl_list()
        self._refresh_deploy_template_combo()
        self._refresh_deploy_chart()
        self._grid.set_template(self._selected_tpl)
        if self._selected_tpl:
            self._tpl_name_var.set(self._selected_tpl.name)
        self._update_stats()
        self._set_dirty()

    # ── default OOB ────────────────────────────────────────────────────

    def _gen_default(self):
        if not dialogs.show_yesno(
            self, "Generate Default OOB",
            "Replace all templates and deployed units with a standard starting OOB?",
            detail=(
                "• 1 Infantry Division template (9 INF + 2 ART + Engineer + Recon)\n"
                "• 15 divisions deployed across owned states\n"
                "• 500,000 starting manpower\n"
                "• Basic equipment stockpiles\n\n"
                "Existing templates and units will be cleared."
            ),
            yes_label="GENERATE", no_label="CANCEL",
        ):
            return
        owned = sorted({s.state_id for s in self.summaries if (s.owner or "").upper() == self.tag})
        self.doc = generate_default_oob(self.tag, owned)
        self._selected_tpl = self.doc.templates[0] if self.doc.templates else None
        self._rebuild_deploy_panel()
        self._refresh_tpl_list()
        self._grid.set_template(self._selected_tpl)
        if self._selected_tpl:
            self._tpl_name_var.set(self._selected_tpl.name)
        self._update_stats()
        self._set_dirty()

    def _rebuild_deploy_panel(self):
        self._build_deploy_content()
        self.after(120, self._on_dp_body_configure)

    # ── save ───────────────────────────────────────────────────────────

    def _legacy_save(self):
        issues: list[str] = []
        if not self.doc.templates:
            issues.append("No division templates defined.")
        for tpl in self.doc.templates:
            if not tpl.regiments:
                issues.append(f'Template "{tpl.name}" has no regiments — add at least one battalion.')
        for u in self.doc.units:
            if not any(t.name == u.template for t in self.doc.templates):
                issues.append(f'Unit "{u.name}" references unknown template "{u.template}".')
            if u.state_id not in self.state_provinces and u.state_id not in {s.state_id for s in self.summaries}:
                issues.append(f'Unit "{u.name}" uses state {u.state_id} which has no known province — location may be wrong.')
        if issues:
            dialogs.show_warning(
                self, "Fix Before Saving",
                f"{len(issues)} issue(s) must be resolved before saving:",
                detail="\n".join(f"• {i}" for i in issues),
            )
            return

        def work(progress):
            progress("Writing OOB file…", 0.3)
            written = write_oob_files(self.doc, self.mod_root, self.game_root, self.state_provinces)
            progress("Done.", 1.0)
            return written

        holder = LoadingScreen.run_blocking(
            self, f"Writing OOB for {self.tag}", work,
            hint="StateForge writes only to the mod folder and backs up existing files.",
            cancellable=False,
        )
        if holder.error:
            log_exception("Writing OOB files", holder.error, holder.traceback_text)
            dialogs.show_error(self, "Save Failed",
                               f"{type(holder.error).__name__}: {holder.error}")
            return
        paths = holder.result or []
        self._dirty = False
        self._dirty_lbl.config(text="")
        dialogs.show_success(
            self, "OOB Saved",
            "Files written successfully. Reload your HOI4 mod to see changes.",
            detail="Files written:\n" + "\n".join(str(p) for p in paths),
        )

    # ── helpers ────────────────────────────────────────────────────────

    def _save(self):
        validation_issues = validate_oob_document(
            self.doc,
            self.state_provinces,
            self.summaries,
            include_generated_text=True,
        )
        errors = [issue for issue in validation_issues if issue.is_error]
        warnings = [issue for issue in validation_issues if issue.is_warning]
        if errors:
            dialogs.show_warning(
                self, "Fix Before Saving",
                f"{len(errors)} issue(s) must be resolved before saving:",
                detail=_format_validation_issues(errors),
            )
            return
        if warnings and not dialogs.show_yesno(
            self,
            "OOB Warnings",
            f"{len(warnings)} warning(s) were found. Save anyway?",
            detail=_format_validation_issues(warnings),
            yes_label="SAVE ANYWAY",
            no_label="REVIEW",
        ):
            return

        def work(progress):
            progress("Writing OOB file...", 0.3)
            written = write_oob_files(self.doc, self.mod_root, self.game_root, self.state_provinces)
            progress("Done.", 1.0)
            return written

        holder = LoadingScreen.run_blocking(
            self, f"Writing OOB for {self.tag}", work,
            hint="StateForge writes only to the mod folder and backs up existing files.",
            cancellable=False,
        )
        if holder.error:
            log_exception("Writing OOB files", holder.error, holder.traceback_text)
            dialogs.show_error(self, "Save Failed",
                               f"{type(holder.error).__name__}: {holder.error}")
            return
        paths = holder.result or []
        self._dirty = False
        self._dirty_lbl.config(text="")
        dialogs.show_success(
            self, "OOB Saved",
            "Files written successfully. Reload your HOI4 mod to see changes.",
            detail="Files written:\n" + "\n".join(str(p) for p in paths),
        )

    def _set_dirty(self):
        self._dirty = True
        self._dirty_lbl.config(text="● Unsaved changes")


# ── public entry point ────────────────────────────────────────────────────────

def open_oob_editor(parent, game_folder: str, mod_folder: str,
                    summaries: list[StateSummary]) -> OOBLauncher:
    return OOBLauncher(parent, game_folder, mod_folder, summaries)
