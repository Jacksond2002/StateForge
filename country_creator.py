"""
country_creator.py

Country creation dialog + file writer for StateForge.

Creates a usable HOI4 country scaffold in the MOD folder only:
    - common/country_tags/00_stateforge_countries.txt
    - common/countries/<CountryName>.txt
    - common/characters/<TAG>_characters.txt
    - history/countries/<TAG> - <CountryName>.txt
    - history/units/<TAG>_1936.txt with starter templates + divisions
    - localisation/english/stateforge_countries_l_english.yml
    - history/states/*.txt overrides for chosen starting states

A placeholder country flag IS generated here (gfx/flags/<TAG>.tga at all
three required sizes), because HOI4 hard-crashes when a defined country tag
has no flag. The placeholder uses the country's colour and is meant to be
replaced with a real flag later. No portrait/leader GFX is generated; the
created character is valid text content but uses no portrait by design.
"""

from __future__ import annotations

import re
import tkinter as tk
from tkinter import ttk, messagebox, colorchooser
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from mod_writer import ModWriter
from map_data import StateSummary
from flag_writer import ensure_country_flag
from mod_guard import guard_path
from government_editor import IDEOLOGY_GROUPS, write_government_state
from ui_theme import (
    PALETTE, font, FancyButton, SectionHeader, apply_window_chrome, bring_to_front,
    log_exception, style_stateforge_ttk, dark_entry, dark_listbox, HelpBox, add_tooltip,
)


COUNTRY_TAGS_REL = "common/country_tags/00_stateforge_countries.txt"
LEGACY_COUNTRY_TAGS_REL = "common/country_tags/zz_stateforge_countries.txt"
COUNTRIES_REL = "common/countries"
CHARACTERS_REL = "common/characters"
COUNTRY_HISTORY_REL = "history/countries"
HISTORY_UNITS_REL = "history/units"
LOCALISATION_REL = "localisation/english/stateforge_countries_l_english.yml"

# Each HOI4 ideology GROUP (democratic/fascism/communism/neutrality) needs a
# specific leader sub-ideology TYPE on `country_leader.ideology` -- the
# group itself is not a valid value there. Picking one consistent with the
# chosen ruling_party matters: a country whose ruling_party is `fascism`
# but whose only recruitable leader has `ideology = despotism` (a
# neutrality-group sub-ideology) is an inconsistency HOI4 does not resolve
# on its own. These are confirmed vanilla ideology types per group, from
# the HOI4 wiki's Character modding page (conservatism/marxism/despotism
# are base-game neutral defaults already used elsewhere in this file;
# fascism_ideology is the generic vanilla fascism-group type, distinct
# from the Germany-specific "nazism").
LEADER_IDEOLOGY_FOR_GROUP = {
    "democratic": "conservatism",
    "fascism": "fascism_ideology",
    "communism": "marxism",
    "neutrality": "despotism",
}


@dataclass
class CountryCreationResult:
    tag: str
    country_name: str
    leader_name: str
    selected_state_ids: list[int]
    written_files: list[Path] = field(default_factory=list)
    updated_states: list[Path] = field(default_factory=list)
    messages: list[str] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Small text/file helpers
# ---------------------------------------------------------------------------


def _safe_file_stem(name: str, fallback: str = "New_Country") -> str:
    stem = re.sub(r"[^A-Za-z0-9_\- ]+", "", name).strip()
    stem = re.sub(r"\s+", "_", stem)
    return stem or fallback


def _escape_loc(value: str) -> str:
    return value.replace('"', "'").strip()


def _hex_to_rgb(hex_color: str) -> tuple[int, int, int]:
    value = hex_color.strip()
    if not value.startswith("#"):
        value = "#" + value
    if not re.fullmatch(r"#[0-9A-Fa-f]{6}", value):
        raise ValueError("Color must be a hex value like #4a512f.")
    return int(value[1:3], 16), int(value[3:5], 16), int(value[5:7], 16)


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8-sig")
    except OSError:
        return ""


def _write_text(path: Path, text: str, bom: bool = False) -> Path:
    guard_path(path)  # hard-lock: never write generated country files into the game folder
    path.parent.mkdir(parents=True, exist_ok=True)
    encoding = "utf-8-sig" if bom else "utf-8"
    path.write_text(text, encoding=encoding)
    return path


def _collect_existing_tags(game_root: Path, mod_root: Path) -> set[str]:
    tags: set[str] = set()
    pattern = re.compile(r"^\s*([A-Za-z0-9_]{2,4})\s*=", re.MULTILINE)
    for root in (game_root, mod_root):
        tags_dir = root / "common/country_tags"
        if not tags_dir.exists():
            continue
        try:
            files = list(tags_dir.glob("*.txt"))
        except OSError:
            continue
        for path in files:
            for match in pattern.finditer(_read_text(path)):
                tags.add(match.group(1).upper())
    return tags


def suggest_country_tag(country_name: str, existing_tags: set[str]) -> str:
    words = re.findall(r"[A-Za-z0-9]+", country_name.upper())
    if len(words) >= 3:
        base = "".join(w[0] for w in words[:3])
    elif words:
        base = "".join(words)[:3]
    else:
        base = "NEW"
    base = (base + "XXX")[:3]
    if base not in existing_tags:
        return base

    prefix2 = base[:2]
    for i in range(10):
        candidate = f"{prefix2}{i}"
        if candidate not in existing_tags:
            return candidate
    prefix1 = base[:1]
    for i in range(100):
        candidate = f"{prefix1}{i:02d}"
        if candidate not in existing_tags:
            return candidate
    raise ValueError("Could not auto-generate a free 3-character country tag.")


def _upsert_tag_line(path: Path, tag: str, country_file_name: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = _read_text(path)
    line = f'{tag} = "countries/{country_file_name}"'
    pattern = re.compile(rf"^\s*{re.escape(tag)}\s*=\s*\"[^\"]+\"\s*$", re.MULTILINE)
    if pattern.search(text):
        text = pattern.sub(line, text)
    else:
        if text and not text.endswith("\n"):
            text += "\n"
        if not text.strip():
            text = "# StateForge generated country tags\n"
        text += line + "\n"
    return _write_text(path, text)


def _ensure_early_country_tags_file(mod_root: Path) -> Path:
    """Keep generated country tags in an early-loading file.

    HOI4 1.19 can hard-crash when a state history file assigns ownership to
    a newly generated tag that still lives in StateForge's old `zz_` tag file.
    Moving those tags to `00_` guarantees the tag database is ready before
    state ownership is applied.
    """
    target = mod_root / COUNTRY_TAGS_REL
    legacy = mod_root / LEGACY_COUNTRY_TAGS_REL
    if not legacy.exists() or legacy.resolve() == target.resolve():
        return target

    legacy_text = _read_text(legacy)
    if not target.exists():
        target.parent.mkdir(parents=True, exist_ok=True)
        legacy.rename(target)
        return target

    target_text = _read_text(target)
    if target_text and not target_text.endswith("\n"):
        target_text += "\n"
    if not target_text.strip():
        target_text = "# StateForge generated country tags\n"

    existing_tags = {
        m.group(1).upper()
        for m in re.finditer(r"^\s*([A-Za-z0-9_]{2,4})\s*=", target_text, re.MULTILINE)
    }
    for line in legacy_text.splitlines():
        match = re.match(r"^\s*([A-Za-z0-9_]{2,4})\s*=", line)
        if not match:
            continue
        tag = match.group(1).upper()
        if tag in existing_tags:
            continue
        target_text += line.rstrip() + "\n"
        existing_tags.add(tag)
    _write_text(target, target_text)

    backup = legacy.with_suffix(legacy.suffix + ".legacy_disabled")
    counter = 1
    while backup.exists():
        backup = legacy.with_name(f"{legacy.stem}.legacy_disabled_{counter}{legacy.suffix}")
        counter += 1
    legacy.rename(backup)
    return target


def _append_or_replace_localisation(path: Path, entries: dict[str, str]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = _read_text(path)
    if not text.strip():
        text = "l_english:\n"
    if "l_english:" not in text:
        text = "l_english:\n" + text

    for key, value in entries.items():
        loc_line = f' {key}:0 "{_escape_loc(value)}"'
        pattern = re.compile(rf"^\s*{re.escape(key)}:\d+\s*\"[^\"]*\"\s*$", re.MULTILINE)
        if pattern.search(text):
            text = pattern.sub(loc_line, text)
        else:
            if not text.endswith("\n"):
                text += "\n"
            text += loc_line + "\n"
    return _write_text(path, text, bom=True)


def _parse_int(value: str, field_name: str, minimum: int = 0, maximum: int | None = None) -> int:
    try:
        parsed = int(str(value).replace(",", "").strip() or "0")
    except ValueError as exc:
        raise ValueError(f"{field_name} must be a whole number.") from exc
    if parsed < minimum:
        raise ValueError(f"{field_name} cannot be below {minimum}.")
    if maximum is not None and parsed > maximum:
        raise ValueError(f"{field_name} cannot be above {maximum}.")
    return parsed


def _choose_spawn_province(parsed) -> int:
    province_ids = parsed.provinces
    if not province_ids:
        raise ValueError(f"State {parsed.state_id} has no provinces list, so no spawn province can be chosen.")
    for province_id, _vp in parsed.victory_points:
        if province_id in province_ids:
            return province_id
    return province_ids[0]


def _division_template_block(name: str, regiments: list[tuple[str, int, int]]) -> str:
    lines = [
        "division_template = {",
        f'\tname = "{name}"',
        "\tpriority = 1",
        "\tregiments = {",
    ]
    for unit_type, x, y in regiments:
        lines.append(f"\t\t{unit_type} = {{ x = {x} y = {y} }}")
    lines.extend([
        "\t}",
        "\tsupport = { }",
        "}",
        "",
    ])
    return "\n".join(lines)


def _create_oob_text(
    tag: str,
    country_name: str,
    spawn_province: int,
    infantry_divisions: int,
    cavalry_divisions: int,
    garrison_divisions: int,
) -> str:
    text = [
        f"# Generated by StateForge for {country_name} ({tag})",
        "# Starter army templates are intentionally vanilla-safe and do not need custom GFX.",
        "",
        _division_template_block(
            "Infantry Division",
            [("infantry", 0, 0), ("infantry", 0, 1), ("infantry", 0, 2),
             ("infantry", 1, 0), ("infantry", 1, 1), ("infantry", 1, 2)],
        ),
        _division_template_block(
            "Cavalry Brigade",
            [("cavalry", 0, 0), ("cavalry", 0, 1), ("cavalry", 1, 0), ("cavalry", 1, 1)],
        ),
        _division_template_block(
            "Garrison Brigade",
            [("infantry", 0, 0), ("infantry", 0, 1), ("infantry", 1, 0)],
        ),
        "units = {",
    ]

    counter = 1
    for i in range(infantry_divisions):
        text.extend([
            "\tdivision = {",
            f'\t\tname = "{counter}. Infantry Division"',
            f"\t\tlocation = {spawn_province}",
            '\t\tdivision_template = "Infantry Division"',
            "\t\tstart_experience_factor = 0.15",
            "\t\tstart_equipment_factor = 1.0",
            "\t}",
        ])
        counter += 1
    for i in range(cavalry_divisions):
        text.extend([
            "\tdivision = {",
            f'\t\tname = "{counter}. Cavalry Brigade"',
            f"\t\tlocation = {spawn_province}",
            '\t\tdivision_template = "Cavalry Brigade"',
            "\t\tstart_experience_factor = 0.15",
            "\t\tstart_equipment_factor = 1.0",
            "\t}",
        ])
        counter += 1
    for i in range(garrison_divisions):
        text.extend([
            "\tdivision = {",
            f'\t\tname = "{counter}. Garrison Brigade"',
            f"\t\tlocation = {spawn_province}",
            '\t\tdivision_template = "Garrison Brigade"',
            "\t\tstart_experience_factor = 0.05",
            "\t\tstart_equipment_factor = 1.0",
            "\t}",
        ])
        counter += 1

    text.append("}")
    text.append("")
    return "\n".join(text)


# ---------------------------------------------------------------------------
# File writer used by the dialog and testable without Tk
# ---------------------------------------------------------------------------


def create_country_files(
    game_folder: str,
    mod_folder: str,
    summaries: list[StateSummary],
    country_name: str,
    tag: str,
    leader_name: str,
    color_hex: str,
    selected_relpaths: list[str],
    political_power: int,
    command_power: int,
    army_xp: int,
    navy_xp: int,
    air_xp: int,
    research_slots: int = 3,
    remove_old_cores_claims: bool = False,
    create_starter_army: bool = True,
    infantry_divisions: int = 6,
    cavalry_divisions: int = 1,
    garrison_divisions: int = 2,
    ruling_party: str = "neutrality",
    popularities: dict[str, int] | None = None,
) -> CountryCreationResult:
    game_root = Path(game_folder)
    mod_root = Path(mod_folder)
    mw = ModWriter(game_folder, mod_folder)

    country_name = country_name.strip()
    leader_name = leader_name.strip()
    tag = tag.strip().upper()

    if not country_name:
        raise ValueError("Country name is required.")
    if not leader_name:
        raise ValueError("Character/leader name is required.")
    if not re.fullmatch(r"[A-Z0-9]{3}", tag):
        raise ValueError("Country tag must be exactly 3 letters/numbers, like FRA or N01.")
    if not selected_relpaths:
        raise ValueError("Select at least one starting province/state.")

    ruling_party = (ruling_party or "neutrality").strip().lower()
    valid_parties = {key for key, _label in IDEOLOGY_GROUPS}
    if ruling_party not in valid_parties:
        raise ValueError(
            f"'{ruling_party}' is not a valid ruling party. It must be one of: "
            f"{', '.join(sorted(valid_parties))}."
        )
    if popularities is None:
        popularities = {key: 0 for key, _label in IDEOLOGY_GROUPS}
        popularities[ruling_party] = 100
    pop_total = sum(int(v or 0) for v in popularities.values())
    if pop_total != 100:
        raise ValueError(
            f"Party popularities must add up to exactly 100 (currently {pop_total}). "
            f"HOI4 silently fails to apply set_popularities at all if the total is off."
        )
    if int(popularities.get(ruling_party, 0) or 0) <= 0:
        raise ValueError(
            f"The ruling party ({ruling_party}) currently has 0% popularity. "
            f"Give it at least some popularity, or pick a different ruling party."
        )

    infantry_divisions = max(0, int(infantry_divisions))
    cavalry_divisions = max(0, int(cavalry_divisions))
    garrison_divisions = max(0, int(garrison_divisions))

    rgb = _hex_to_rgb(color_hex)
    existing_tags = _collect_existing_tags(game_root, mod_root)
    tag_is_existing_in_mod_tool_file = False
    tool_tag_file = mod_root / COUNTRY_TAGS_REL
    if tool_tag_file.exists():
        tag_is_existing_in_mod_tool_file = bool(re.search(rf"^\s*{re.escape(tag)}\s*=", _read_text(tool_tag_file), re.MULTILINE))
    if tag in existing_tags and not tag_is_existing_in_mod_tool_file:
        raise ValueError(f"Tag {tag} already exists. Pick another tag so you do not overwrite a country.")

    summary_by_rel = {s.relative_path: s for s in summaries}
    selected_summaries = []
    for rel in selected_relpaths:
        summary = summary_by_rel.get(rel)
        if summary is None:
            raise ValueError(f"Selected state no longer exists: {rel}")
        selected_summaries.append(summary)

    country_file_name = f"{_safe_file_stem(country_name)}.txt"
    history_file_name = f"{tag} - {_safe_file_stem(country_name)}.txt"
    character_id = f"{tag}_leader"
    leader_loc_key = f"{tag}_LEADER_NAME"
    first_state_id = selected_summaries[0].state_id
    r, g, b = rgb

    first_parsed = mw.load_state(selected_summaries[0].relative_path)
    spawn_province = _choose_spawn_province(first_parsed)
    oob_name = f"{tag}_1936"

    result = CountryCreationResult(
        tag=tag,
        country_name=country_name,
        leader_name=leader_name,
        selected_state_ids=[s.state_id for s in selected_summaries],
    )

    # 1) common/country_tags
    country_tags_path = _ensure_early_country_tags_file(mod_root)
    result.written_files.append(_upsert_tag_line(country_tags_path, tag, country_file_name))

    # 2) common/countries/<Country>.txt
    country_file_text = (
        f"# Generated by StateForge\n"
        f"graphical_culture = western_european_gfx\n"
        f"graphical_culture_2d = western_european_2d\n\n"
        f"color = rgb {{ {r} {g} {b} }}\n"
    )
    result.written_files.append(_write_text(mod_root / COUNTRIES_REL / country_file_name, country_file_text))

    # 2b) gfx/flags/<TAG>.tga (+ medium/small) — REQUIRED.
    # HOI4 crashes with an access violation in the flag texture atlas if a
    # defined country tag has no flag, so every created country must ship one.
    # A placeholder in the country's colour is written when the user has not
    # already imported a real flag; this is the guardrail for the exact crash
    # a flagless StateForge country produced in the field.
    try:
        flag_files = ensure_country_flag(mod_root, tag, rgb)
        result.written_files.extend(flag_files)
        if flag_files:
            result.messages.append(
                f"Generated placeholder flag for {tag} at {len(flag_files)} size(s). "
                "Import a real flag later from the focus-tree editor to replace it."
            )
    except Exception as exc:  # noqa: BLE001 — flag generation must never abort country creation silently
        raise ValueError(
            f"Could not generate the required flag for {tag}: {exc}. "
            "HOI4 would crash without a flag, so country creation was stopped."
        ) from exc

    # 3) common/characters/<TAG>_characters.txt
    leader_ideology = LEADER_IDEOLOGY_FOR_GROUP.get(ruling_party, "despotism")
    character_text = (
        f"# Generated by StateForge\n"
        f"characters = {{\n"
        f"\t{character_id} = {{\n"
        f"\t\tname = {leader_loc_key}\n"
        f"\t\tcountry_leader = {{\n"
        f"\t\t\tideology = {leader_ideology}\n"
        f"\t\t\texpire = \"1965.1.1\"\n"
        f"\t\t\ttraits = {{ }}\n"
        f"\t\t}}\n"
        f"\t}}\n"
        f"}}\n"
    )
    result.written_files.append(_write_text(mod_root / CHARACTERS_REL / f"{tag}_characters.txt", character_text))

    # 5) history/units/<TAG>_1936.txt
    if create_starter_army and (infantry_divisions + cavalry_divisions + garrison_divisions) > 0:
        oob_text = _create_oob_text(tag, country_name, spawn_province, infantry_divisions, cavalry_divisions, garrison_divisions)
        result.written_files.append(_write_text(mod_root / HISTORY_UNITS_REL / f"{oob_name}.txt", oob_text))
        oob_line = f'oob = "{oob_name}"\n'
        starting_tech_block = (
            "set_technology = {\n"
            "\tinfantry_weapons = 1\n"
            "\tinfantry_weapons1 = 1\n"
            "}\n\n"
        )
    else:
        oob_line = ""
        starting_tech_block = ""

    # 6) history/countries/<TAG> - <Country>.txt
    pop_lines = "\n".join(f"\t{key} = {int(popularities.get(key, 0) or 0)}" for key, _label in IDEOLOGY_GROUPS)
    history_text = (
        f"# Generated by StateForge\n"
        f"capital = {first_state_id}\n"
        f"{oob_line}\n"
        f"set_politics = {{\n"
        f"\truling_party = {ruling_party}\n"
        f'\tlast_election = "1936.1.1"\n'
        f"\telection_frequency = 48\n"
        f"\telections_allowed = no\n"
        f"}}\n\n"
        f"set_popularities = {{\n"
        f"{pop_lines}\n"
        f"}}\n\n"
        f"{starting_tech_block}"
        f"recruit_character = {character_id}\n"
        f"set_research_slots = {research_slots}\n"
        f"set_political_power = {political_power}\n"
        f"add_command_power = {command_power}\n"
        f"army_experience = {army_xp}\n"
        f"navy_experience = {navy_xp}\n"
        f"air_experience = {air_xp}\n"
    )
    result.written_files.append(_write_text(mod_root / COUNTRY_HISTORY_REL / history_file_name, history_text))

    # 7) localisation
    adj = country_name
    loc_entries = {
        tag: country_name,
        f"{tag}_DEF": country_name,
        f"{tag}_ADJ": adj,
        f"{tag}_neutrality": country_name,
        f"{tag}_neutrality_DEF": country_name,
        f"{tag}_neutrality_ADJ": adj,
        f"{tag}_democratic": country_name,
        f"{tag}_democratic_DEF": country_name,
        f"{tag}_democratic_ADJ": adj,
        f"{tag}_fascism": country_name,
        f"{tag}_fascism_DEF": country_name,
        f"{tag}_fascism_ADJ": adj,
        f"{tag}_communism": country_name,
        f"{tag}_communism_DEF": country_name,
        f"{tag}_communism_ADJ": adj,
        leader_loc_key: leader_name,
    }
    result.written_files.append(_append_or_replace_localisation(mod_root / LOCALISATION_REL, loc_entries))

    # 8) starting state ownership/controller/core overrides
    for summary in selected_summaries:
        parsed = mw.load_state(summary.relative_path)
        parsed.owner = tag
        parsed.controller = tag
        if remove_old_cores_claims:
            parsed.clear_cores_and_claims()
        parsed.add_core(tag)  # always core the new country, even if old cores are retained
        written = mw.commit_state_edit(summary.relative_path, parsed)
        result.updated_states.append(written)

    result.messages.append(f"Created {tag} with {len(selected_summaries)} starting state(s).")
    if remove_old_cores_claims:
        result.messages.append("Old state cores and claims were removed from selected starting states.")
    if create_starter_army:
        result.messages.append(f"Starter army spawned in province {spawn_province} inside state {first_state_id}.")
    result.messages.append("Map ownership was updated by writing mod-safe state overrides.")
    return result


# ---------------------------------------------------------------------------
# Tk dialog
# ---------------------------------------------------------------------------


class CountryCreatorDialog:
    def __init__(
        self,
        parent_window: tk.Toplevel,
        game_folder: str,
        mod_folder: str,
        summaries: list[StateSummary],
        on_created: Callable[[CountryCreationResult], None] | None = None,
    ):
        self.parent_window = parent_window
        self.game_folder = game_folder
        self.mod_folder = mod_folder
        self.summaries = summaries
        self.on_created = on_created
        self.selected_relpaths: list[str] = []
        self._last_filter_results: list[str] = []
        self._asked_core_cleanup = False

        self.existing_tags = _collect_existing_tags(Path(game_folder), Path(mod_folder))

        self.window = tk.Toplevel(parent_window)
        apply_window_chrome(self.window, "STATEFORGE // CREATE COUNTRY")
        style_stateforge_ttk(self.window)
        self.window.geometry("860x820")
        self.window.minsize(760, 720)
        self.window.transient(parent_window)
        self.window.grab_set()
        self.window.configure(cursor="left_ptr")

        self.country_name_var = tk.StringVar()
        self.tag_var = tk.StringVar(value=suggest_country_tag("New Country", self.existing_tags))
        self.leader_name_var = tk.StringVar()
        self.color_var = tk.StringVar(value="#4a512f")
        self.pp_var = tk.StringVar(value="150")
        self.cp_var = tk.StringVar(value="50")
        self.army_xp_var = tk.StringVar(value="0")
        self.navy_xp_var = tk.StringVar(value="0")
        self.air_xp_var = tk.StringVar(value="0")
        self.research_slots_var = tk.StringVar(value="3")
        self.remove_old_cores_var = tk.BooleanVar(value=True)
        self.state_search_var = tk.StringVar()
        self.ruling_party_var = tk.StringVar(value="neutrality")
        self.pop_vars: dict[str, tk.StringVar] = {
            key: tk.StringVar(value="100" if key == "neutrality" else "0")
            for key, _label in IDEOLOGY_GROUPS
        }

        self._build_ui()
        self._refresh_state_values()
        self.country_name_var.trace_add("write", self._auto_tag_from_name)
        bring_to_front(self.window)

    def _build_ui(self):
        tk.Frame(self.window, bg=PALETTE.accent, height=3).pack(side="top", fill="x")

        outer = tk.Frame(self.window, bg=PALETTE.bg_void, padx=22, pady=18)
        outer.pack(fill="both", expand=True)

        SectionHeader(outer, "Create new country", bg=PALETTE.bg_void).pack(fill="x", pady=(0, 10))
        HelpBox(
            outer,
            "Country creation",
            "This writes a country tag, country file, character, history file, localisation, optional OOB, and selected state overrides into the mod folder only.",
            bg=PALETTE.bg_void,
            wraplength=760,
            compact=True,
        ).pack(fill="x", pady=(0, 12))

        scroll_wrap = tk.Frame(outer, bg=PALETTE.border)
        scroll_wrap.pack(fill="both", expand=True, pady=(0, 10))
        scroll_wrap.grid_rowconfigure(0, weight=1)
        scroll_wrap.grid_columnconfigure(0, weight=1)
        self.form_canvas = tk.Canvas(scroll_wrap, bg=PALETTE.bg_void, highlightthickness=0, bd=0)
        form_scroll = ttk.Scrollbar(scroll_wrap, orient="vertical", command=self.form_canvas.yview,
                                    style="StateForge.Vertical.TScrollbar")
        self.form_canvas.configure(yscrollcommand=form_scroll.set)
        self.form_canvas.grid(row=0, column=0, sticky="nsew", padx=(1, 0), pady=1)
        form_scroll.grid(row=0, column=1, sticky="ns", padx=(0, 1), pady=1)

        body = tk.Frame(self.form_canvas, bg=PALETTE.bg_void, padx=12, pady=12)
        self.form_body_id = self.form_canvas.create_window((0, 0), window=body, anchor="nw")
        body.bind("<Configure>", lambda _e: self.form_canvas.configure(scrollregion=self.form_canvas.bbox("all")))
        self.form_canvas.bind("<Configure>", lambda e: self.form_canvas.itemconfigure(self.form_body_id, width=e.width))
        self.form_canvas.bind("<MouseWheel>", self._on_form_mousewheel)
        body.bind("<MouseWheel>", self._on_form_mousewheel)
        self.form_canvas.bind("<Button-4>", lambda _e: self.form_canvas.yview_scroll(-3, "units"))
        self.form_canvas.bind("<Button-5>", lambda _e: self.form_canvas.yview_scroll(3, "units"))
        body.bind("<Button-4>", lambda _e: self.form_canvas.yview_scroll(-3, "units"))
        body.bind("<Button-5>", lambda _e: self.form_canvas.yview_scroll(3, "units"))

        form = tk.Frame(body, bg=PALETTE.bg_void)
        form.pack(fill="x")
        form.grid_columnconfigure(1, weight=1)
        form.grid_columnconfigure(3, weight=1)

        self._label(form, "Country Name", 0, 0)
        name_entry = self._entry(form, self.country_name_var, 0, 1)
        add_tooltip(name_entry, "Displayed country name used for localisation and suggested file names.")
        self._label(form, "Tag", 0, 2)
        tag_entry = self._entry(form, self.tag_var, 0, 3, width=8)
        add_tooltip(tag_entry, "Use a unique HOI4 tag such as PRE, UKR, or N01.")

        self._label(form, "Character Name", 1, 0)
        leader_entry = self._entry(form, self.leader_name_var, 1, 1)
        add_tooltip(leader_entry, "Leader name written into the generated character file.")
        self._label(form, "Color", 1, 2)
        color_row = tk.Frame(form, bg=PALETTE.bg_void)
        color_row.grid(row=1, column=3, sticky="ew", padx=(6, 0), pady=5)
        color_row.grid_columnconfigure(0, weight=1)
        color_entry = dark_entry(color_row, textvariable=self.color_var)
        color_entry.grid(row=0, column=0, sticky="ew", ipady=4)
        add_tooltip(color_entry, "Map color in hex format, written to common/countries.")
        FancyButton(color_row, text="PICK", command=self._pick_color, height_px=30,
                    font_size=8, bg=PALETTE.bg_panel_alt, fg=PALETTE.text_primary,
                    hover_bg=PALETTE.border_bright, border_color=PALETTE.border_bright,
                    min_width_px=72,
                    tooltip="Open the color picker for the country map color.").grid(row=0, column=1, padx=(6, 0))

        stats = tk.Frame(body, bg=PALETTE.bg_panel, padx=12, pady=10)
        stats.pack(fill="x", pady=(14, 10))
        SectionHeader(stats, "Starting stockpiles / points", bg=PALETTE.bg_panel).pack(fill="x", pady=(0, 8))
        stats_grid = tk.Frame(stats, bg=PALETTE.bg_panel)
        stats_grid.pack(fill="x")
        for i in range(6):
            stats_grid.grid_columnconfigure(i, weight=1)
        fields = [
            ("PP", self.pp_var), ("CP", self.cp_var), ("Army XP", self.army_xp_var),
            ("Navy XP", self.navy_xp_var), ("Air XP", self.air_xp_var), ("Research", self.research_slots_var),
        ]
        for col, (label, var) in enumerate(fields):
            tk.Label(stats_grid, text=label, bg=PALETTE.bg_panel, fg=PALETTE.text_secondary,
                     font=font(8, "bold")).grid(row=0, column=col, sticky="w", padx=4)
            dark_entry(stats_grid, textvariable=var, width=8).grid(row=1, column=col, sticky="ew", padx=4, ipady=4)

        gov_panel = tk.Frame(body, bg=PALETTE.bg_panel, padx=12, pady=10)
        gov_panel.pack(fill="x", pady=(0, 10))
        SectionHeader(gov_panel, "Government & politics", bg=PALETTE.bg_panel).pack(fill="x", pady=(0, 8))
        gov_row = tk.Frame(gov_panel, bg=PALETTE.bg_panel)
        gov_row.pack(fill="x", pady=(0, 8))
        tk.Label(gov_row, text="Ruling Party", bg=PALETTE.bg_panel, fg=PALETTE.text_secondary,
                 font=font(8, "bold"), width=14, anchor="w").pack(side="left")
        ttk.Combobox(
            gov_row, textvariable=self.ruling_party_var,
            values=[key for key, _label in IDEOLOGY_GROUPS],
            state="readonly", style="StateForge.TCombobox", width=14,
        ).pack(side="left", ipady=2)

        pop_grid = tk.Frame(gov_panel, bg=PALETTE.bg_panel)
        pop_grid.pack(fill="x")
        for i in range(4):
            pop_grid.grid_columnconfigure(i, weight=1)
        for col, (key, label) in enumerate(IDEOLOGY_GROUPS):
            tk.Label(pop_grid, text=f"{label} %", bg=PALETTE.bg_panel, fg=PALETTE.text_secondary,
                     font=font(8, "bold")).grid(row=0, column=col, sticky="w", padx=4)
            entry = dark_entry(pop_grid, textvariable=self.pop_vars[key], width=8)
            entry.grid(row=1, column=col, sticky="ew", padx=4, ipady=4)
            entry.bind("<KeyRelease>", lambda _e: self._update_pop_total())

        self.pop_total_lbl = tk.Label(gov_panel, text="", bg=PALETTE.bg_panel, fg=PALETTE.text_primary,
                                       font=font(8, "bold"), anchor="w")
        self.pop_total_lbl.pack(fill="x", pady=(6, 0))
        self._update_pop_total()

        selector_panel = tk.Frame(body, bg=PALETTE.bg_panel, padx=12, pady=10)
        selector_panel.pack(fill="x", pady=(0, 10))
        SectionHeader(selector_panel, "Starting province/state selector", bg=PALETTE.bg_panel).pack(fill="x", pady=(0, 6))
        HelpBox(
            selector_panel,
            "State ownership",
            "HOI4 ownership is written through state files, so selecting a province here assigns the whole containing state. The first selected state becomes the capital and army spawn state.",
            bg=PALETTE.bg_panel,
            wraplength=760,
            compact=True,
        ).pack(fill="x", pady=(0, 8))
        self._checkbutton(
            selector_panel,
            "Remove old cores and claims from selected starting states before adding the new country core",
            self.remove_old_cores_var,
        ).pack(anchor="w", pady=(0, 8))

        search_row = tk.Frame(selector_panel, bg=PALETTE.bg_panel)
        search_row.pack(fill="x", pady=(0, 8))
        search_row.grid_columnconfigure(0, weight=1)
        self.state_combo = ttk.Combobox(search_row, textvariable=self.state_search_var, values=[], state="normal", style="StateForge.TCombobox")
        self.state_combo.grid(row=0, column=0, sticky="ew", ipady=3)
        add_tooltip(self.state_combo, "Search/select loaded states to assign as starting territory.")
        self.state_combo.bind("<KeyRelease>", self._on_state_search_key)
        self.state_combo.bind("<<ComboboxSelected>>", lambda _e: self._add_selected_state())
        FancyButton(search_row, text="ADD STATE", command=self._add_selected_state, height_px=32,
                    bg="#26391f", fg=PALETTE.accent_good_bright, hover_bg="#314b29",
                    border_color=PALETTE.accent_good, font_size=9, min_width_px=110).grid(row=0, column=1, padx=(8, 0))
        FancyButton(search_row, text="REMOVE", command=self._remove_selected_state, height_px=32,
                    bg="#4a2119", fg=PALETTE.accent_danger_bright, hover_bg="#5d2a1f",
                    border_color=PALETTE.accent_danger, font_size=9, min_width_px=92).grid(row=0, column=2, padx=(8, 0))

        list_frame = tk.Frame(selector_panel, bg=PALETTE.border)
        list_frame.pack(fill="both", expand=True)
        list_inner = tk.Frame(list_frame, bg=PALETTE.bg_panel, padx=8, pady=8)
        list_inner.pack(fill="both", expand=True, padx=1, pady=1)

        top_list_row = tk.Frame(list_inner, bg=PALETTE.bg_panel)
        top_list_row.pack(fill="x", pady=(0, 4))
        tk.Label(top_list_row, text="AVAILABLE LOADED STATES", bg=PALETTE.bg_panel,
                 fg=PALETTE.text_secondary, font=font(8, "bold")).pack(side="left")
        self.state_count_label = tk.Label(top_list_row, text="", bg=PALETTE.bg_panel,
                                          fg=PALETTE.text_dim, font=font(8), anchor="e")
        self.state_count_label.pack(side="right")

        self.available_listbox = dark_listbox(list_inner, height=7)
        self.available_listbox.pack(fill="both", expand=True, pady=(0, 8))
        self.available_listbox.bind("<<ListboxSelect>>", self._on_available_state_selected)
        self.available_listbox.bind("<Double-Button-1>", lambda _e: self._add_selected_state())
        self.available_listbox.bind("<Return>", lambda _e: self._add_selected_state())

        tk.Label(list_inner, text="SELECTED STARTING STATES", bg=PALETTE.bg_panel,
                 fg=PALETTE.text_secondary, font=font(8, "bold")).pack(anchor="w", pady=(0, 4))
        self.selected_listbox = dark_listbox(list_inner, height=5)
        self.selected_listbox.pack(fill="both", expand=True)

        button_row = tk.Frame(outer, bg=PALETTE.bg_void)
        button_row.pack(fill="x", pady=(0, 10))
        button_row.grid_columnconfigure(0, weight=1)
        button_row.grid_columnconfigure(1, weight=1)
        FancyButton(button_row, text="CREATE COUNTRY", command=self._create_country,
                    bg="#26391f", fg=PALETTE.accent_good_bright, hover_bg="#314b29",
                    border_color=PALETTE.accent_good, height_px=42, min_width_px=190,
                    tooltip="Validate inputs and write the new country files into the mod folder.").grid(row=0, column=0, sticky="ew", padx=(0, 6))
        FancyButton(button_row, text="CANCEL", command=self.window.destroy,
                    bg=PALETTE.bg_panel_alt, fg=PALETTE.text_primary, hover_bg=PALETTE.border_bright,
                    border_color=PALETTE.border_bright, height_px=42, min_width_px=120).grid(row=0, column=1, sticky="ew", padx=(6, 0))

        self.status_box = tk.Text(
            outer, height=4, bg="#211d14", fg=PALETTE.text_secondary, insertbackground=PALETTE.accent,
            relief="flat", highlightthickness=1, highlightbackground=PALETTE.border,
            font=font(9), wrap="word",
        )
        self.status_box.pack(side="bottom", fill="x")
        self.status_box.configure(state="disabled")
        self._status("Ready. Pick a country name, color, leader, starting stats, politics, and at least one starting state.")

    def _on_form_mousewheel(self, event):
        delta = getattr(event, "delta", 0)
        if delta:
            self.form_canvas.yview_scroll(int(-1 * (delta / 120)), "units")

    def _checkbutton(self, parent, text: str, variable: tk.BooleanVar) -> tk.Checkbutton:
        return tk.Checkbutton(
            parent, text=text, variable=variable,
            bg=PALETTE.bg_panel, fg=PALETTE.text_secondary, selectcolor=PALETTE.bg_field,
            activebackground=PALETTE.bg_panel, activeforeground=PALETTE.text_primary,
            font=font(8), anchor="w", justify="left", relief="flat",
            cursor="hand2", wraplength=760,
        )

    def _label(self, parent, text: str, row: int, col: int):
        tk.Label(parent, text=text, bg=PALETTE.bg_void, fg=PALETTE.text_secondary,
                 font=font(9, "bold"), anchor="w").grid(row=row, column=col, sticky="w", pady=5, padx=(0, 4))

    def _entry(self, parent, var: tk.StringVar, row: int, col: int, width: int | None = None):
        entry = dark_entry(parent, textvariable=var, width=width)
        entry.grid(row=row, column=col, sticky="ew", padx=(6, 12), pady=5, ipady=4)
        return entry

    def _state_display(self, summary: StateSummary) -> str:
        name = summary.name.replace('"', "")
        return f"{summary.state_id} | {name} | owner {summary.owner} | {summary.relative_path}"

    def _refresh_state_values(self, filter_text: str = ""):
        query = filter_text.strip().lower()
        displays = []
        for summary in self.summaries:
            display = self._state_display(summary)
            if not query or query in display.lower():
                displays.append(display)
        self._last_filter_results = displays
        self.state_combo.configure(values=self._last_filter_results)
        if hasattr(self, "available_listbox"):
            self.available_listbox.delete(0, "end")
            for display in self._last_filter_results:
                self.available_listbox.insert("end", display)
        if hasattr(self, "state_count_label"):
            self.state_count_label.configure(text=f"Showing {len(self._last_filter_results)} of {len(self.summaries)}")

    def _on_state_search_key(self, _event=None):
        self._refresh_state_values(self.state_search_var.get())

    def _on_available_state_selected(self, _event=None):
        sel = getattr(self, "available_listbox", None).curselection() if hasattr(self, "available_listbox") else ()
        if not sel:
            return
        idx = sel[0]
        if 0 <= idx < len(self._last_filter_results):
            self.state_search_var.set(self._last_filter_results[idx])

    def _selected_available_display(self) -> str:
        if not hasattr(self, "available_listbox"):
            return ""
        sel = self.available_listbox.curselection()
        if not sel:
            return ""
        idx = sel[0]
        if 0 <= idx < len(self._last_filter_results):
            return self._last_filter_results[idx]
        return ""

    def _display_to_rel(self, display: str) -> str | None:
        display = display or self._selected_available_display()
        for summary in self.summaries:
            if self._state_display(summary) == display:
                return summary.relative_path
        query = display.strip().lower()
        for summary in self.summaries:
            if query and query in self._state_display(summary).lower():
                return summary.relative_path
        if self._last_filter_results:
            return self._display_to_rel(self._last_filter_results[0])
        return None

    def _summary_for_rel(self, rel: str) -> StateSummary | None:
        for summary in self.summaries:
            if summary.relative_path == rel:
                return summary
        return None

    def _add_selected_state(self):
        rel = self._display_to_rel(self._selected_available_display() or self.state_search_var.get())
        if not rel:
            self._status("No matching state/province found. Try typing a state ID, name, owner tag, or filename.", error=True)
            return
        if rel in self.selected_relpaths:
            self._status("That starting province/state is already selected.", error=True)
            return
        if not self.selected_relpaths and not self._asked_core_cleanup:
            self._asked_core_cleanup = True
            remove = messagebox.askyesno(
                "Starting State Cores / Claims",
                "Do you want StateForge to remove all old cores and claims from the selected starting states?\n\n"
                "Yes = clean new country start.\nNo = keep old cores/claims and only add the new country core."
            )
            self.remove_old_cores_var.set(remove)
        self.selected_relpaths.append(rel)
        self._redraw_selected_list()
        self._status(f"Added starting state: {rel}")

    def _remove_selected_state(self):
        idxs = list(self.selected_listbox.curselection())
        if not idxs:
            self._status("Select an item in the chosen list first, then press REMOVE.", error=True)
            return
        for idx in reversed(idxs):
            try:
                del self.selected_relpaths[idx]
            except IndexError:
                pass
        self._redraw_selected_list()
        self._status("Removed selected starting state.")

    def _redraw_selected_list(self):
        self.selected_listbox.delete(0, "end")
        for rel in self.selected_relpaths:
            summary = self._summary_for_rel(rel)
            if summary:
                self.selected_listbox.insert("end", self._state_display(summary))
            else:
                self.selected_listbox.insert("end", rel)

    def _pick_color(self):
        try:
            _rgb, hex_value = colorchooser.askcolor(color=self.color_var.get(), parent=self.window, title="Choose country color")
        except tk.TclError:
            hex_value = None
        if hex_value:
            self.color_var.set(hex_value.lower())

    def _current_popularities(self) -> dict[str, int]:
        result = {}
        for key, _label in IDEOLOGY_GROUPS:
            raw = self.pop_vars[key].get().strip() or "0"
            try:
                result[key] = int(float(raw))
            except ValueError:
                result[key] = 0
        return result

    def _update_pop_total(self):
        total = sum(self._current_popularities().values())
        if total == 100:
            self.pop_total_lbl.config(text=f"Total: {total}%  ✓", fg=PALETTE.accent_good_bright)
        else:
            self.pop_total_lbl.config(text=f"Total: {total}% (must be exactly 100)", fg=PALETTE.accent_warn)

    def _auto_tag_from_name(self, *_args):
        current = self.tag_var.get().strip().upper()
        try:
            suggestion = suggest_country_tag(self.country_name_var.get(), self.existing_tags)
        except ValueError:
            return
        if not current or current == "NEW" or current in self.existing_tags or len(current) != 3:
            self.tag_var.set(suggestion)

    def _status(self, message: str, error: bool = False):
        self.status_box.configure(state="normal")
        self.status_box.delete("1.0", "end")
        prefix = "ERROR: " if error else ""
        self.status_box.insert("end", prefix + message)
        self.status_box.configure(fg=PALETTE.accent_danger_bright if error else PALETTE.text_secondary)
        self.status_box.configure(state="disabled")

    def _create_country(self):
        try:
            pp = _parse_int(self.pp_var.get(), "Political power")
            cp = _parse_int(self.cp_var.get(), "Command power")
            army_xp = _parse_int(self.army_xp_var.get(), "Army XP")
            navy_xp = _parse_int(self.navy_xp_var.get(), "Navy XP")
            air_xp = _parse_int(self.air_xp_var.get(), "Air XP")
            research_slots = _parse_int(self.research_slots_var.get(), "Research slots", minimum=1, maximum=10)
            result = create_country_files(
                self.game_folder, self.mod_folder, self.summaries,
                country_name=self.country_name_var.get(), tag=self.tag_var.get(),
                leader_name=self.leader_name_var.get(), color_hex=self.color_var.get(),
                selected_relpaths=self.selected_relpaths,
                political_power=pp, command_power=cp, army_xp=army_xp,
                navy_xp=navy_xp, air_xp=air_xp, research_slots=research_slots,
                remove_old_cores_claims=self.remove_old_cores_var.get(),
                create_starter_army=False,
                infantry_divisions=0, cavalry_divisions=0, garrison_divisions=0,
                ruling_party=self.ruling_party_var.get(),
                popularities=self._current_popularities(),
            )
        except Exception as exc:  # noqa: BLE001 -- show the exact problem in the bottom box
            log_exception("Creating country", exc)
            self._status(f"{type(exc).__name__}: {exc}", error=True)
            return

        file_lines = "\n".join(f"• {p}" for p in result.written_files + result.updated_states)
        message_lines = "\n".join(result.messages)
        self._status(f"Created {result.tag} successfully.\n{message_lines}\n\n{file_lines}")
        if self.on_created:
            try:
                self.on_created(result)
            except Exception as exc:  # noqa: BLE001
                log_exception("Refreshing after country creation", exc)
                messagebox.showwarning("Created, Refresh Failed", f"Country was created, but refresh failed:\n\n{exc}")
                return
        messagebox.showinfo(
            "Country Created",
            f"{result.country_name} ({result.tag}) was created.\n\n"
            f"Updated {len(result.selected_state_ids)} starting state(s)."
        )
        self.window.destroy()
