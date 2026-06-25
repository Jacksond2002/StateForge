"""Small country-info helpers used by StateForge's map right-click panel.

This module is intentionally read-only. It gathers a useful preview of the
country that owns a clicked state without mutating any HOI4 files.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

from mod_writer import ModWriter
from map_data import StateSummary
from state_parser import ParseError
from clausewitz_text import is_backup_file


COUNTRY_HISTORY_REL = "history/countries"
LOCALISATION_REL = "localisation/english"


@dataclass
class CountryInfo:
    tag: str
    name: str
    ideology: str = "unknown"
    political_power: int = 0
    command_power: int = 0
    army_xp: int = 0
    navy_xp: int = 0
    air_xp: int = 0
    owned_states: int = 0
    total_state_manpower: int = 0
    flag_status: str = "flag file not checked"
    source_path: str = ""


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8-sig", errors="ignore")
    except OSError:
        return ""


def _first_int(pattern: str, text: str, default: int = 0) -> int:
    match = re.search(pattern, text, re.IGNORECASE | re.MULTILINE)
    if not match:
        return default
    try:
        return int(float(match.group(1)))
    except (TypeError, ValueError):
        return default


def _first_word(pattern: str, text: str, default: str = "unknown") -> str:
    match = re.search(pattern, text, re.IGNORECASE | re.MULTILINE)
    return match.group(1).strip() if match else default


def _country_history_candidates(root: Path, tag: str) -> list[Path]:
    folder = root / COUNTRY_HISTORY_REL
    if not folder.exists():
        return []
    tag = tag.upper()
    try:
        exactish = sorted(p for p in folder.glob(f"{tag}*.txt") if not is_backup_file(p))
        fallback = sorted(p for p in folder.glob("*.txt") if p.name.upper().startswith(tag) and not is_backup_file(p))
        seen = set()
        result = []
        for p in exactish + fallback:
            if p not in seen:
                seen.add(p)
                result.append(p)
        return result
    except OSError:
        return []


def _name_from_history_file(path: Path, tag: str) -> str:
    stem = path.stem
    if " - " in stem:
        return stem.split(" - ", 1)[1].replace("_", " ").strip() or tag
    stripped = re.sub(rf"^{re.escape(tag)}[\s_\-]*", "", stem, flags=re.IGNORECASE).strip()
    return stripped.replace("_", " ") or tag


def _localised_country_name(root: Path, tag: str) -> str | None:
    loc_dir = root / LOCALISATION_REL
    if not loc_dir.exists():
        return None
    patterns = [
        re.compile(rf"^\s*{re.escape(tag)}:\d+\s*\"([^\"]+)\"", re.MULTILINE),
        re.compile(rf"^\s*{re.escape(tag)}_(democratic|fascism|communism|neutrality):\d+\s*\"([^\"]+)\"", re.MULTILINE),
    ]
    try:
        files = list(loc_dir.glob("*.yml")) + list(loc_dir.glob("*.yaml"))
    except OSError:
        return None
    for path in files:
        text = _read_text(path)
        if not text:
            continue
        m = patterns[0].search(text)
        if m:
            return m.group(1)
        m = patterns[1].search(text)
        if m:
            return m.group(2)
    return None


def _flag_status(game_root: Path, mod_root: Path, tag: str) -> str:
    tag = tag.upper()
    rels = [
        f"gfx/flags/{tag}.tga", f"gfx/flags/{tag}.png", f"gfx/flags/{tag}.dds",
        f"gfx/flags/medium/{tag}.tga", f"gfx/flags/small/{tag}.tga",
    ]
    found = []
    for root in (mod_root, game_root):
        for rel in rels:
            if (root / rel).exists():
                found.append(rel)
    return "found: " + found[0] if found else "missing/no custom flag"


def load_country_info(
    game_folder: str,
    mod_folder: str,
    tag: str,
    summaries: Iterable[StateSummary],
    mw: ModWriter | None = None,
) -> CountryInfo:
    """Build a safe preview of the country owning a state.

    The total manpower is calculated from every currently loaded owned state.
    That can take a moment on giant mods, but it only runs when the user opens
    the right-click info panel.
    """
    tag = (tag or "---").strip().upper()
    game_root = Path(game_folder)
    mod_root = Path(mod_folder)
    mw = mw or ModWriter(game_folder, mod_folder)

    history_path: Path | None = None
    # Mod wins, then game baseline.
    for root in (mod_root, game_root):
        candidates = _country_history_candidates(root, tag)
        if candidates:
            history_path = candidates[0]
            break

    text = _read_text(history_path) if history_path else ""
    display_name = tag
    for root in (mod_root, game_root):
        loc_name = _localised_country_name(root, tag)
        if loc_name:
            display_name = loc_name
            break
    if display_name == tag and history_path:
        display_name = _name_from_history_file(history_path, tag)

    ideology = _first_word(r"ruling_party\s*=\s*([A-Za-z0-9_\-]+)", text, "unknown")
    pp = _first_int(r"political_power\s*=\s*([-+]?\d+(?:\.\d+)?)", text, 0)
    cp = _first_int(r"command_power\s*=\s*([-+]?\d+(?:\.\d+)?)", text, 0)
    army_xp = _first_int(r"army_experience\s*=\s*([-+]?\d+(?:\.\d+)?)", text, 0)
    navy_xp = _first_int(r"navy_experience\s*=\s*([-+]?\d+(?:\.\d+)?)", text, 0)
    air_xp = _first_int(r"air_experience\s*=\s*([-+]?\d+(?:\.\d+)?)", text, 0)

    owned = [s for s in summaries if (s.owner or "").upper() == tag]
    total_manpower = 0
    for summary in owned:
        try:
            total_manpower += int(mw.load_state(summary.relative_path).manpower or 0)
        except Exception:
            # A single bad state should not break the right-click panel.
            continue

    return CountryInfo(
        tag=tag,
        name=display_name,
        ideology=ideology,
        political_power=pp,
        command_power=cp,
        army_xp=army_xp,
        navy_xp=navy_xp,
        air_xp=air_xp,
        owned_states=len(owned),
        total_state_manpower=total_manpower,
        flag_status=_flag_status(game_root, mod_root, tag),
        source_path=str(history_path) if history_path else "no history/countries file found",
    )
