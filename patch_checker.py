"""StateForge patch scanner and conservative auto-fixer.

This module is intentionally boring and careful:
- the game folder is read-only;
- generated fixes are written only after backups;
- broad validation reports issues, but auto-fixes only known safe patterns.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

try:
    from PIL import Image
except Exception:
    Image = None

from clausewitz_text import (
    DecisionValidator,
    EventValidator,
    FocusValidator,
    GlobalValidator,
    ensure_balanced,
    find_block,
    quarantine_live_backups,
    safe_backup_file,
)
from country_colors import repair_stateforge_partial_colors
from flag_writer import ensure_country_flag, has_base_flag
from mod_guard import guard_path, register_game_root, register_mod_root


Progress = Callable[[str, float | None], None]

STATEFORGE_OOB_BEGIN = "# >>> StateForge OOB Editor"
STATEFORGE_OOB_END = "# <<< StateForge OOB Editor"
SCRIPT_DIRS = {
    "common/national_focus": "focus",
    "events": "event",
    "common/decisions": "decision",
    "common/ideas": "global",
    "common/characters": "global",
    "history/countries": "global",
    "history/units": "global",
    "interface": "global",
}
FLAG_SIZES = {
    "gfx/flags": (82, 52),
    "gfx/flags/medium": (41, 26),
    "gfx/flags/small": (10, 7),
}
EVENT_PICTURE_SIZE = (210, 176)
SAFE_FOCUS_ICON = "GFX_goal_generic_construct_civilian"
SAFE_EVENT_PICTURE = "GFX_report_event_001"
SAFE_IDEA_ICON = "GFX_idea_generic_political_advisor_europe_1"
SAFE_GFX_REPLACEMENTS = {
    "GFX_report_event_generic_political": SAFE_EVENT_PICTURE,
    "GFX_idea_generic": SAFE_IDEA_ICON,
}
STATEFORGE_COUNTRY_TAGS_REL = "common/country_tags/00_stateforge_countries.txt"
LEGACY_STATEFORGE_COUNTRY_TAGS_REL = "common/country_tags/zz_stateforge_countries.txt"

# An event DEFINITION always writes its id on its own line (`id = namespace.N`).
# Inline references such as `country_event = { id = x.y hours = 1 }` carry
# trailing tokens, so this end-anchored match never mistakes a reference for a
# definition.
EVENT_DEFINITION_ID_RE = re.compile(
    r"^\s*id\s*=\s*([A-Za-z_][A-Za-z0-9_]*\.\d+)\s*(?:#.*)?$",
    re.MULTILINE,
)


@dataclass
class PatchFinding:
    severity: str
    message: str
    path: str = ""
    fixed: bool = False

    def line(self) -> str:
        state = "FIXED" if self.fixed else self.severity.upper()
        suffix = f" - {self.path}" if self.path else ""
        return f"{state}: {self.message}{suffix}"


@dataclass
class PatchReport:
    findings: list[PatchFinding] = field(default_factory=list)
    changed_paths: list[Path] = field(default_factory=list)

    @property
    def fixed_count(self) -> int:
        return sum(1 for f in self.findings if f.fixed)

    @property
    def error_count(self) -> int:
        return sum(1 for f in self.findings if f.severity == "error" and not f.fixed)

    @property
    def warning_count(self) -> int:
        return sum(1 for f in self.findings if f.severity == "warning" and not f.fixed)

    def add(self, severity: str, message: str, path: Path | str | None = None, *, fixed: bool = False):
        p = str(path) if path else ""
        self.findings.append(PatchFinding(severity, message, p, fixed=fixed))

    def mark_changed(self, path: Path):
        if path not in self.changed_paths:
            self.changed_paths.append(path)

    def summary(self, limit: int = 24) -> str:
        if not self.findings:
            return "No patch issues found."
        lines = [f.line() for f in self.findings[:limit]]
        if len(self.findings) > limit:
            lines.append(f"... {len(self.findings) - limit} more finding(s).")
        return "\n".join(lines)


def run_patch_check(
    game_root: str | Path,
    mod_root: str | Path,
    *,
    apply_fixes: bool = True,
    include_launcher_descriptors: bool = True,
    progress: Progress | None = None,
) -> PatchReport:
    game_root = Path(game_root)
    mod_root = Path(mod_root)
    # Hard-lock: protect the game install and permit only mod-folder writes.
    register_game_root(game_root)
    register_mod_root(mod_root)
    report = PatchReport()

    def step(message: str, amount: float | None = None):
        if progress:
            progress(message, amount)

    step("Checking selected game and mod paths...", 0.03)
    if not game_root.exists():
        report.add("error", "HOI4 game folder does not exist.", game_root)
        return report
    if not mod_root.exists():
        report.add("error", "Selected mod folder does not exist.", mod_root)
        return report

    step("Reading game patch version and launcher descriptors...", 0.10)
    patch_version = _game_major_minor_version(game_root)

    step("Repairing known StateForge whole-file override mistakes...", 0.20)
    _check_generated_colors(mod_root, report, apply_fixes)
    _fix_stateforge_country_tag_load_order(mod_root, report, apply_fixes)
    _quarantine_old_live_backups(mod_root, report, apply_fixes)
    _quarantine_identical_game_overrides(game_root, mod_root, report, apply_fixes)
    _fix_generated_ascii_text(mod_root, report, apply_fixes)

    step("Scanning country history patches...", 0.34)
    _fix_legacy_oob_manpower(mod_root, report, apply_fixes)
    _fix_stateforge_oob_support_coordinates(mod_root, report, apply_fixes)
    _fix_placeholder_focus_hooks(mod_root, report, apply_fixes)
    _quarantine_tiny_stateforge_focus_overrides(game_root, mod_root, report, apply_fixes)
    _prune_orphaned_focus_localisation(mod_root, report, apply_fixes)
    _fix_generated_focus_icons(game_root, mod_root, report, apply_fixes)
    _check_stateforge_localisation_collisions(game_root, mod_root, report)
    _check_duplicate_event_ids(mod_root, report)

    step("Checking generated images and sprite references...", 0.50)
    _check_country_flags(game_root, mod_root, report, apply_fixes)
    _check_generated_images(mod_root, report, apply_fixes)
    _check_mod_images_readable(mod_root, report)
    _check_gfx_texture_references(game_root, mod_root, report)
    _check_gfx_sprite_references(game_root, mod_root, report, apply_fixes)

    if include_launcher_descriptors:
        step("Checking launcher mod descriptors...", 0.66)
        _fix_launcher_descriptors(mod_root, patch_version, report, apply_fixes)

    step("Running Clausewitz validators...", 0.82)
    _validate_live_scripts(mod_root, report)

    step("Patch check complete.", 1.0)
    return report


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8-sig", errors="replace")
    except UnicodeError:
        return path.read_text(encoding="cp1252", errors="replace")


def _write_text(path: Path, text: str, mod_root: Path, label: str) -> None:
    guard_path(path)  # hard-lock: never write into the game folder
    if not ensure_balanced(text):
        raise ValueError(f"Refusing to write {path}: braces are not balanced.")
    safe_backup_file(path, mod_root, label=label)
    path.write_text(text, encoding="utf-8")


def _game_major_minor_version(game_root: Path) -> str:
    settings = game_root / "launcher-settings.json"
    try:
        data = json.loads(settings.read_text(encoding="utf-8-sig"))
        raw = str(data.get("rawVersion") or data.get("version") or "")
    except Exception:
        raw = ""
    match = re.search(r"(\d+)\.(\d+)", raw)
    return f"{match.group(1)}.{match.group(2)}" if match else "1.19"


def _check_generated_colors(mod_root: Path, report: PatchReport, apply_fixes: bool) -> None:
    path = mod_root / "common/countries/colors.txt"
    if not path.exists():
        return
    text = _read_text(path)
    if "# StateForge generated country colors" not in text:
        return
    if apply_fixes:
        backup = repair_stateforge_partial_colors(mod_root)
        report.add("error", "Removed old StateForge partial colors.txt override.", path, fixed=True)
        if backup:
            report.mark_changed(backup)
    else:
        report.add("error", "Old StateForge partial colors.txt override is present.", path)


def _fix_stateforge_country_tag_load_order(mod_root: Path, report: PatchReport, apply_fixes: bool) -> None:
    legacy = mod_root / LEGACY_STATEFORGE_COUNTRY_TAGS_REL
    target = mod_root / STATEFORGE_COUNTRY_TAGS_REL
    if not legacy.exists():
        return
    if not apply_fixes:
        report.add(
            "error",
            "StateForge country tags are in a late-loading zz_ file; generated-owned states can crash HOI4 1.19.",
            legacy,
        )
        return

    legacy_text = _read_text(legacy)
    if target.exists():
        target_text = _read_text(target)
        if target_text and not target_text.endswith("\n"):
            target_text += "\n"
        if not target_text.strip():
            target_text = "# StateForge generated country tags\n"
        existing_tags = {
            m.group(1).upper()
            for m in re.finditer(r"^\s*([A-Za-z0-9_]{2,4})\s*=", target_text, re.MULTILINE)
        }
        changed = False
        for line in legacy_text.splitlines():
            match = re.match(r"^\s*([A-Za-z0-9_]{2,4})\s*=", line)
            if not match:
                continue
            tag = match.group(1).upper()
            if tag in existing_tags:
                continue
            target_text += line.rstrip() + "\n"
            existing_tags.add(tag)
            changed = True
        if changed:
            _write_plain_text(target, target_text, mod_root, "patch_country_tag_load_order")
            report.mark_changed(target)
        backup = safe_backup_file(legacy, mod_root, label="patch_country_tag_load_order")
        guard_path(legacy)
        legacy.unlink()
        if backup:
            report.mark_changed(backup)
    else:
        guard_path(target)
        target.parent.mkdir(parents=True, exist_ok=True)
        backup = safe_backup_file(legacy, mod_root, label="patch_country_tag_load_order")
        legacy.replace(target)
        report.mark_changed(target)
        if backup:
            report.mark_changed(backup)

    report.add(
        "error",
        "Moved StateForge country tags from zz_ to 00_ so generated state ownership resolves before world setup.",
        target,
        fixed=True,
    )


def _quarantine_old_live_backups(mod_root: Path, report: PatchReport, apply_fixes: bool) -> None:
    if not apply_fixes:
        return
    moved = quarantine_live_backups(mod_root)
    for old, new in moved:
        report.add("warning", f"Quarantined live backup file to {new}.", old, fixed=True)
        report.mark_changed(new)


def _unique_target(path: Path) -> Path:
    if not path.exists():
        return path
    for idx in range(1, 1000):
        candidate = path.with_name(f"{path.stem}_{idx}{path.suffix}")
        if not candidate.exists():
            return candidate
    raise FileExistsError(f"Could not find a free backup name for {path}.")


def _quarantine_identical_game_overrides(game_root: Path, mod_root: Path, report: PatchReport, apply_fixes: bool) -> None:
    rel_dirs = [
        "common/national_focus",
        "history/countries",
        "history/states",
        "common/characters",
        "common/ideas",
        "events",
        "interface",
    ]
    for rel_dir in rel_dirs:
        folder = mod_root / rel_dir
        if not folder.exists():
            continue
        for path in sorted(folder.glob("*")):
            if not path.is_file() or ".stateforge_backup_" in path.name:
                continue
            game_path = game_root / rel_dir / path.name
            if not game_path.exists() or not game_path.is_file():
                continue
            try:
                identical = path.read_bytes() == game_path.read_bytes()
            except OSError:
                continue
            if not identical:
                continue
            if apply_fixes:
                target = _unique_target(mod_root / ".stateforge_backups" / "identical_overrides" / rel_dir / path.name)
                target.parent.mkdir(parents=True, exist_ok=True)
                path.replace(target)
                report.add("warning", "Quarantined redundant identical game-file override; vanilla file will load directly.", path, fixed=True)
                report.mark_changed(target)
            else:
                report.add("warning", "Redundant identical game-file override is active in the mod.", path)


def _fix_generated_ascii_text(mod_root: Path, report: PatchReport, apply_fixes: bool) -> None:
    replacements = {
        "\u2013": "-",
        "\u2014": "-",
        "\u2018": "'",
        "\u2019": "'",
        "\u201c": '"',
        "\u201d": '"',
    }
    mojibake_pairs = [
        (b"\xe2\x80\x93", "-"),
        (b"\xe2\x80\x94", "-"),
        (b"\xe2\x80\x98", "'"),
        (b"\xe2\x80\x99", "'"),
        (b"\xe2\x80\x9c", '"'),
        (b"\xe2\x80\x9d", '"'),
    ]
    for raw, replacement in mojibake_pairs:
        for encoding in ("cp1252", "cp1251"):
            replacements[raw.decode(encoding, errors="replace")] = replacement
    rel_dirs = [
        "events",
        "common/decisions",
        "common/ideas",
        "common/characters",
        "common/national_focus",
        "history/countries",
        "history/units",
        "interface",
    ]
    for rel_dir in rel_dirs:
        folder = mod_root / rel_dir
        if not folder.exists():
            continue
        for path in sorted(folder.glob("*.txt" if rel_dir != "interface" else "*.gfx")):
            if ".stateforge_backups" in path.parts or ".stateforge_backup_" in path.name:
                continue
            if not _is_stateforge_generated_file(path):
                continue
            text = _read_text(path)
            new_text = text
            for old, new in replacements.items():
                new_text = new_text.replace(old, new)
            if new_text == text:
                continue
            if apply_fixes:
                _write_text(path, new_text, mod_root, "patch_ascii_text")
                report.add("warning", "Replaced smart/mojibake punctuation in generated StateForge script text.", path, fixed=True)
                report.mark_changed(path)
            else:
                report.add("warning", "Generated StateForge script text contains smart/mojibake punctuation.", path)


def _fix_legacy_oob_manpower(mod_root: Path, report: PatchReport, apply_fixes: bool) -> None:
    folder = mod_root / "history/countries"
    if not folder.exists():
        return
    for path in sorted(folder.glob("*.txt")):
        if ".stateforge_backup_" in path.name:
            continue
        text = _read_text(path)
        new_text = _replace_stateforge_oob_manpower(text)
        if new_text != text:
            if apply_fixes:
                _write_text(path, new_text, mod_root, "patch_oob_manpower")
                report.add("error", "Replaced legacy StateForge 'manpower =' with valid 'add_manpower ='.", path, fixed=True)
                report.mark_changed(path)
            else:
                report.add("error", "Legacy StateForge OOB block contains invalid 'manpower ='.", path)
            text = new_text
        stockpile_text = _replace_stateforge_oob_archetypes(text)
        if stockpile_text != text:
            if apply_fixes:
                _write_text(path, stockpile_text, mod_root, "patch_oob_stockpile")
                report.add("error", "Replaced archetype stockpile equipment IDs with valid equipment IDs.", path, fixed=True)
                report.mark_changed(path)
            else:
                report.add("error", "StateForge OOB block contains archetype stockpile equipment IDs.", path)
            text = stockpile_text
        for line_no, line in enumerate(text.splitlines(), start=1):
            if re.match(r"^\s*manpower\s*=", line):
                report.add("error", f"Country history still contains invalid top-level 'manpower =' on line {line_no}.", path)


def _fix_stateforge_oob_support_coordinates(mod_root: Path, report: PatchReport, apply_fixes: bool) -> None:
    folder = mod_root / "history/units"
    if not folder.exists():
        return
    for path in sorted(folder.glob("*.txt")):
        if ".stateforge_backup_" in path.name:
            continue
        text = _read_text(path)
        if "StateForge OOB" not in text:
            continue
        new_text = _rewrite_support_coordinates_to_vanilla(text)
        if new_text == text:
            continue
        if apply_fixes:
            _write_text(path, new_text, mod_root, "patch_oob_support_coordinates")
            report.add("error", "Rewrote StateForge OOB support-company coordinates to vanilla x=0, y=slot format.", path, fixed=True)
            report.mark_changed(path)
        else:
            report.add("error", "StateForge OOB file uses old support-company coordinates; run the fixer.", path)


def _fix_placeholder_focus_hooks(mod_root: Path, report: PatchReport, apply_fixes: bool) -> None:
    folder = mod_root / "common/national_focus"
    if not folder.exists():
        return
    placeholder_line = re.compile(
        r"^\s*(?:country_event|news_event)\s*=\s*\{\s*id\s*=\s*(?:event_id_here|news_event_id_here)\b[^}]*\}\s*(?:#.*)?$",
        re.MULTILINE,
    )
    for path in sorted(folder.glob("*.txt")):
        if ".stateforge_backup_" in path.name:
            continue
        text = _read_text(path)
        if not placeholder_line.search(text):
            continue
        new_text = placeholder_line.sub("", text)
        new_text = re.sub(r"\n{3,}", "\n\n", new_text)
        if apply_fixes:
            _write_text(path, new_text, mod_root, "patch_placeholder_focus_hook")
            report.add("error", "Removed placeholder event hook from focus completion_reward.", path, fixed=True)
            report.mark_changed(path)
        else:
            report.add("error", "Focus file contains placeholder event hook ID.", path)


def _check_duplicate_event_ids(mod_root: Path, report: PatchReport) -> None:
    """Flag event ids defined more than once anywhere under events/.

    HOI4 turns ``namespace + number`` into a single numeric id. When two event
    blocks share it the engine logs
    ``Failed to create id ... Already exists in game. This might crash the
    game.`` and routinely crashes to desktop while loading databases. This is a
    detect-only check: it never deletes an event, because picking which copy to
    keep needs a human (the two copies are usually different in content).
    """
    folder = mod_root / "events"
    if not folder.exists():
        return
    occurrences: dict[str, list[str]] = {}
    for path in sorted(folder.glob("*.txt")):
        if ".stateforge_backup_" in path.name or path.name.endswith(".bak"):
            continue
        text = _read_text(path)
        for match in EVENT_DEFINITION_ID_RE.finditer(text):
            occurrences.setdefault(match.group(1), []).append(path.name)
    for event_id, files in sorted(occurrences.items()):
        if len(files) <= 1:
            continue
        where = ", ".join(sorted(set(files)))
        report.add(
            "error",
            f"Duplicate event id '{event_id}' is defined {len(files)} times "
            f"({where}). HOI4 logs this as 'Failed to create id ... This might "
            f"crash the game' and it can crash on load. Keep one definition and "
            f"remove the duplicate(s).",
            folder / "",
        )


def _quarantine_tiny_stateforge_focus_overrides(game_root: Path, mod_root: Path, report: PatchReport, apply_fixes: bool) -> None:
    folder = mod_root / "common/national_focus"
    if not folder.exists():
        return
    for path in sorted(folder.glob("*.txt")):
        if ".stateforge_backup_" in path.name:
            continue
        rel = path.relative_to(mod_root)
        game_path = game_root / rel
        if not game_path.exists():
            continue
        text = _read_text(path)
        if not text.lstrip().startswith("# Generated by StateForge"):
            continue
        mod_focus_count = _focus_count(text)
        game_focus_count = _focus_count(_read_text(game_path))
        if game_focus_count < 8 or mod_focus_count >= max(3, game_focus_count // 3):
            continue
        if apply_fixes:
            backup = safe_backup_file(path, mod_root, label="patch_focus_override")
            path.unlink()
            report.add(
                "error",
                f"Quarantined tiny StateForge focus override ({mod_focus_count} focus vs vanilla {game_focus_count}); vanilla file will load again.",
                path,
                fixed=True,
            )
            if backup:
                report.mark_changed(backup)
        else:
            report.add(
                "error",
                f"Tiny StateForge focus override hides vanilla file ({mod_focus_count} focus vs vanilla {game_focus_count}).",
                path,
            )


def _focus_count(text: str) -> int:
    return len(re.findall(r"^\s*focus\s*=\s*\{", text, flags=re.MULTILINE))


def _focus_ids_in_mod(mod_root: Path) -> set[str]:
    folder = mod_root / "common/national_focus"
    ids: set[str] = set()
    if not folder.exists():
        return ids
    for path in sorted(folder.glob("*.txt")):
        if ".stateforge_backup_" in path.name:
            continue
        text = _read_text(path)
        for block in re.finditer(r"\bfocus\s*=\s*\{", text):
            brace = text.find("{", block.start())
            focus_block = _brace_block(text, brace)
            focus_id = _first_value(r"\bid\s*=\s*([A-Za-z0-9_.\-]+)", focus_block)
            if focus_id:
                ids.add(focus_id)
    return ids


def _brace_block(text: str, start_brace: int) -> str:
    if start_brace < 0:
        return ""
    depth = 0
    in_string = False
    escape = False
    for i in range(start_brace, len(text)):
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
                return text[start_brace + 1:i]
    return ""


def _first_value(pattern: str, text: str) -> str:
    m = re.search(pattern, text, re.IGNORECASE | re.MULTILINE)
    return m.group(1).strip().strip('"') if m else ""


def _write_plain_text(path: Path, text: str, mod_root: Path, label: str, *, bom: bool = False) -> None:
    guard_path(path)  # hard-lock: never write into the game folder
    safe_backup_file(path, mod_root, label=label)
    path.write_text(text, encoding="utf-8-sig" if bom else "utf-8")


def _prune_orphaned_focus_localisation(mod_root: Path, report: PatchReport, apply_fixes: bool) -> None:
    path = mod_root / "localisation/english/stateforge_focus_trees_l_english.yml"
    if not path.exists():
        return
    text = _read_text(path)
    if not text.strip():
        return
    active_focus_ids = _focus_ids_in_mod(mod_root)
    if not active_focus_ids:
        return
    keep_keys = active_focus_ids | {f"{fid}_desc" for fid in active_focus_ids}
    lines = text.splitlines()
    out: list[str] = []
    removed: list[str] = []
    for line in lines:
        m = re.match(r"\s*([A-Za-z0-9_.\-]+):(?:\d+)?\s*\"", line)
        if not m:
            out.append(line)
            continue
        key = m.group(1)
        if key in keep_keys:
            out.append(line)
        else:
            removed.append(key)
    if not removed:
        return
    new_text = "\n".join(out).rstrip() + "\n"
    if apply_fixes:
        _write_plain_text(path, new_text, mod_root, "patch_focus_localisation", bom=True)
        report.add("error", f"Removed {len(removed)} orphaned StateForge focus localisation key(s) that could collide with game/DLC keys.", path, fixed=True)
        report.mark_changed(path)
    else:
        report.add("error", f"{len(removed)} orphaned StateForge focus localisation key(s) are present and may collide with game/DLC keys.", path)


def _collect_sprite_names(root: Path) -> set[str]:
    names: set[str] = set()
    if not root.exists():
        return names
    try:
        files = sorted(root.rglob("*.gfx"))
    except OSError:
        return names
    for path in files:
        if ".stateforge_backups" in path.parts:
            continue
        text = _read_text(path)
        for m in re.finditer(r'\bname\s*=\s*"?([A-Za-z0-9_:\.\-]+)"?', text):
            names.add(m.group(1))
    return names


def _fix_generated_focus_icons(game_root: Path, mod_root: Path, report: PatchReport, apply_fixes: bool) -> None:
    folder = mod_root / "common/national_focus"
    if not folder.exists():
        return
    sprites = _collect_sprite_names(game_root) | _collect_sprite_names(mod_root)
    safe_has_shine = f"{SAFE_FOCUS_ICON}_shine" in sprites
    if not safe_has_shine:
        report.add("warning", f"Could not verify safe focus icon shine sprite '{SAFE_FOCUS_ICON}_shine'.")
        return
    for path in sorted(folder.glob("*.txt")):
        if ".stateforge_backup_" in path.name:
            continue
        text = _read_text(path)
        if not text.lstrip().startswith("# Generated by StateForge"):
            continue
        replacements: list[tuple[str, str]] = []

        def fix_icon(match: re.Match) -> str:
            raw = match.group(1).strip()
            icon = raw[:-6] if raw.endswith("_shine") else raw
            if f"{icon}_shine" in sprites:
                replacement = icon
            else:
                replacement = SAFE_FOCUS_ICON
            if replacement != raw:
                replacements.append((raw, replacement))
            return f"{match.group(1)[:0]}icon = {replacement}"

        new_text = re.sub(r"\bicon\s*=\s*([A-Za-z0-9_.\-]+)", fix_icon, text)
        if not replacements:
            continue
        if apply_fixes:
            _write_text(path, new_text, mod_root, "patch_focus_icons")
            unique = ", ".join(f"{a}->{b}" for a, b in sorted(set(replacements))[:4])
            report.add("error", f"Replaced focus icon(s) without valid shine sprites: {unique}.", path, fixed=True)
            report.mark_changed(path)
        else:
            unique = ", ".join(f"{a}->{b}" for a, b in sorted(set(replacements))[:4])
            report.add("error", f"StateForge focus file uses icon(s) without valid shine sprites: {unique}.", path)


def _localisation_keys(root: Path) -> dict[str, Path]:
    keys: dict[str, Path] = {}
    loc_dir = root / "localisation/english"
    if not loc_dir.exists():
        return keys
    try:
        files = sorted(loc_dir.glob("*.yml")) + sorted(loc_dir.glob("*.yaml"))
    except OSError:
        return keys
    for path in files:
        text = _read_text(path)
        for line in text.splitlines():
            m = re.match(r'\s*([A-Za-z0-9_.\-]+):(?:\d+)?\s*"', line)
            if m:
                keys.setdefault(m.group(1), path)
    return keys


def _check_stateforge_localisation_collisions(game_root: Path, mod_root: Path, report: PatchReport) -> None:
    game_keys = _localisation_keys(game_root)
    mod_keys = _localisation_keys(mod_root)
    for key, path in sorted(mod_keys.items()):
        if key in game_keys and path.name.startswith("stateforge_"):
            report.add("error", f"StateForge localisation key collides with game/DLC key: {key}", path)


def _replace_stateforge_oob_manpower(text: str) -> str:
    def fix_block(match: re.Match) -> str:
        block = match.group(0)
        return re.sub(r"^(\s*)manpower\s*=\s*([0-9]+)\s*$", r"\1add_manpower = \2", block, flags=re.MULTILINE)

    text = re.sub(
        rf"{re.escape(STATEFORGE_OOB_BEGIN)}.*?{re.escape(STATEFORGE_OOB_END)}",
        fix_block,
        text,
        flags=re.DOTALL,
    )

    lines = text.splitlines(keepends=True)
    out: list[str] = []
    stateforge_recent = 0
    for line in lines:
        if "StateForge OOB Editor" in line:
            stateforge_recent = 8
        if stateforge_recent > 0 and re.match(r"^\s*manpower\s*=\s*[0-9]+\s*$", line):
            line = re.sub(r"^(\s*)manpower\s*=\s*([0-9]+)(\s*)$", r"\1add_manpower = \2\3", line)
        out.append(line)
        stateforge_recent = max(0, stateforge_recent - 1)
    return "".join(out)


def _replace_stateforge_oob_archetypes(text: str) -> str:
    replacements = {
        "support_equipment": "support_equipment_1",
    }

    def fix_block(match: re.Match) -> str:
        block = match.group(0)
        for old, new in replacements.items():
            block = re.sub(rf"^(\s*type\s*=\s*){re.escape(old)}(\s*)$", rf"\1{new}\2", block, flags=re.MULTILINE)
        return block

    return re.sub(
        rf"{re.escape(STATEFORGE_OOB_BEGIN)}.*?{re.escape(STATEFORGE_OOB_END)}",
        fix_block,
        text,
        flags=re.DOTALL,
    )


def _rewrite_support_coordinates_to_vanilla(text: str) -> str:
    out: list[str] = []
    pos = 0
    changed = False

    def fix_line(match: re.Match) -> str:
        nonlocal changed
        prefix, sx_raw, sy_raw = match.groups()
        sx = int(sx_raw)
        sy = int(sy_raw)
        if sx > 0 and sy == 0:
            changed = True
            return f"{prefix}x = 0 y = {sx}"
        return match.group(0)

    while True:
        span = find_block(text, "support", pos)
        if span is None:
            out.append(text[pos:])
            break
        out.append(text[pos:span.inner_start])
        inner = text[span.inner_start:span.inner_end]
        inner = re.sub(
            r"(\b[A-Za-z0-9_]+\s*=\s*\{\s*)x\s*=\s*(\d+)\s+y\s*=\s*(\d+)",
            fix_line,
            inner,
        )
        out.append(inner)
        pos = span.inner_end
    return "".join(out) if changed else text
    text = re.sub(
        rf"\n?{re.escape(STATEFORGE_OOB_BEGIN)}.*?{re.escape(STATEFORGE_OOB_END)}\n?",
        "\n",
        text,
        flags=re.DOTALL,
    )
    return text.rstrip() + "\n" if text else text


def _mod_country_tags(mod_root: Path) -> dict[str, str]:
    """Map every TAG defined in mod common/country_tags/*.txt to the
    countries/<file>.txt it points at. These are the tags HOI4 will treat as
    real countries and therefore demand a flag for."""
    tags: dict[str, str] = {}
    folder = mod_root / "common/country_tags"
    if not folder.exists():
        return tags
    for path in sorted(folder.glob("*.txt")):
        if ".stateforge_backup_" in path.name:
            continue
        for m in re.finditer(
            r'^\s*([A-Z0-9]{3})\s*=\s*"?([^"\n]+\.txt)"?', _read_text(path), re.MULTILINE
        ):
            tags[m.group(1).upper()] = m.group(2).strip().strip('"')
    return tags


def _country_color_rgb(mod_root: Path, country_relpath: str) -> tuple[int, int, int] | None:
    """Read `color = rgb { r g b }` from a common/countries/<file>.txt so a
    generated placeholder flag can use the country's real colour."""
    rel = country_relpath.replace("\\", "/").lstrip("/")
    candidates = [mod_root / "common" / rel, mod_root / "common" / "countries" / Path(rel).name]
    for path in candidates:
        if not path.exists():
            continue
        text = _read_text(path)
        m = re.search(r"color\s*=\s*(?:rgb\s*)?\{\s*(\d+)\s+(\d+)\s+(\d+)\s*\}", text, re.IGNORECASE)
        if m:
            r, g, b = (max(0, min(255, int(v))) for v in m.groups())
            return (r, g, b)
        break
    return None


def _check_country_flags(game_root: Path, mod_root: Path, report: PatchReport, apply_fixes: bool) -> None:
    """Guarantee every mod-defined country tag has a flag.

    A defined country tag with no flag makes HOI4 hard-crash (access violation
    in the flag texture atlas) the moment the game world loads. This is the
    most destructive class of StateForge output, so the patch checker both
    reports it and, when fixing, writes a placeholder flag in the country's
    colour at all three required sizes.
    """
    tags = _mod_country_tags(mod_root)
    for tag, country_rel in sorted(tags.items()):
        if has_base_flag(mod_root, tag) or has_base_flag(game_root, tag):
            continue
        if apply_fixes:
            rgb = _country_color_rgb(mod_root, country_rel)
            try:
                written = ensure_country_flag(mod_root, tag, rgb)
            except Exception as exc:  # noqa: BLE001
                report.add("error", f"Country {tag} has no flag and a placeholder could not be generated: {exc}", mod_root / "gfx/flags")
                continue
            report.add(
                "error",
                f"Country {tag} had no flag (a guaranteed HOI4 crash); wrote a placeholder flag "
                f"at {len(written)} size(s). Import a real flag to replace it.",
                mod_root / "gfx/flags" / f"{tag}.tga",
                fixed=True,
            )
            for p in written:
                report.mark_changed(p)
        else:
            report.add(
                "error",
                f"Country {tag} is defined but has no flag in the mod or game. "
                "HOI4 will crash on load. Run the fixer to generate a placeholder flag.",
                mod_root / "common/country_tags",
            )


def _check_generated_images(mod_root: Path, report: PatchReport, apply_fixes: bool) -> None:
    if Image is None:
        report.add("warning", "Pillow is unavailable; image dimensions were not checked.")
        return
    for rel, size in FLAG_SIZES.items():
        folder = mod_root / rel
        if not folder.exists():
            continue
        for path in sorted(folder.glob("*")):
            if path.suffix.lower() not in {".tga", ".png", ".jpg", ".jpeg"}:
                continue
            _ensure_image_size(path, size, mod_root, report, apply_fixes, "flag")
    event_dir = mod_root / "gfx/event_pictures"
    if event_dir.exists():
        for path in sorted(event_dir.glob("*")):
            if path.suffix.lower() not in {".tga", ".png", ".jpg", ".jpeg"}:
                continue
            _ensure_image_size(path, EVENT_PICTURE_SIZE, mod_root, report, apply_fixes, "event picture")


def _check_mod_images_readable(mod_root: Path, report: PatchReport) -> None:
    if Image is None:
        return
    for path in sorted(mod_root.rglob("*")):
        if path.suffix.lower() not in {".tga", ".png", ".jpg", ".jpeg", ".dds", ".bmp"}:
            continue
        try:
            with Image.open(path) as im:
                width, height = im.size
        except Exception as exc:
            report.add("error", f"Image cannot be opened by Pillow: {type(exc).__name__}: {exc}", path)
            continue
        if width <= 0 or height <= 0:
            report.add("error", f"Image has invalid dimensions: {width}x{height}", path)
        elif width > 4096 or height > 4096:
            report.add("warning", f"Image is unusually large for HOI4 UI content: {width}x{height}", path)


def _ensure_image_size(path: Path, size: tuple[int, int], mod_root: Path, report: PatchReport, apply_fixes: bool, label: str) -> None:
    try:
        with Image.open(path) as im:
            current = im.size
            if current == size:
                return
            if not apply_fixes:
                report.add("warning", f"{label.title()} image is {current[0]}x{current[1]}, expected {size[0]}x{size[1]}.", path)
                return
            guard_path(path)  # hard-lock: never rewrite an image into the game folder
            fixed = _center_crop_to_aspect(im.convert("RGBA"), size[0] / size[1]).resize(size, Image.LANCZOS)
            safe_backup_file(path, mod_root, label=f"patch_{label.replace(' ', '_')}")
            fmt = {".tga": "TGA", ".png": "PNG", ".jpg": "JPEG", ".jpeg": "JPEG"}.get(path.suffix.lower())
            if fmt == "JPEG":
                fixed = fixed.convert("RGB")
            fixed.save(path, format=fmt)
            report.add("warning", f"Resized {label} image to {size[0]}x{size[1]}.", path, fixed=True)
            report.mark_changed(path)
    except Exception as exc:
        report.add("warning", f"Could not inspect {label} image: {type(exc).__name__}: {exc}", path)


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


def _check_gfx_texture_references(game_root: Path, mod_root: Path, report: PatchReport) -> None:
    folders = [mod_root / "interface"]
    for folder in folders:
        if not folder.exists():
            continue
        for path in sorted(folder.glob("*.gfx")):
            text = _read_text(path)
            if not ensure_balanced(text):
                report.add("error", "Interface .gfx file has mismatched braces.", path)
                continue
            for texture in re.findall(r"\btexturefile\s*=\s*\"([^\"]+)\"", text):
                rel = texture.replace("\\", "/").lstrip("/")
                if not (mod_root / rel).exists() and not (game_root / rel).exists():
                    report.add("error", f"Sprite texturefile is missing: {texture}", path)


def _is_stateforge_generated_file(path: Path) -> bool:
    lowered = path.name.lower()
    if lowered.startswith("stateforge_") or lowered.startswith("zz_stateforge_"):
        return True
    try:
        head = "\n".join(_read_text(path).splitlines()[:6])
    except Exception:
        return False
    return "StateForge" in head


def _check_gfx_sprite_references(game_root: Path, mod_root: Path, report: PatchReport, apply_fixes: bool) -> None:
    sprites = _collect_sprite_names(game_root) | _collect_sprite_names(mod_root)
    if not sprites:
        report.add("warning", "Could not collect installed GFX sprite names; script sprite references were not checked.")
        return

    ref_pattern = re.compile(
        r'\b(?P<key>icon|picture|large|small|spriteType|quadTextureSprite)\s*=\s*"?(?P<gfx>GFX_[A-Za-z0-9_:\.\-]+)"?'
    )
    folders = [
        mod_root / "events",
        mod_root / "common/ideas",
        mod_root / "common/characters",
        mod_root / "common/national_focus",
        mod_root / "common/decisions",
        mod_root / "interface",
    ]
    for folder in folders:
        if not folder.exists():
            continue
        for path in sorted(folder.glob("*.txt" if folder.name != "interface" else "*.gfx")):
            if ".stateforge_backups" in path.parts or ".stateforge_backup_" in path.name:
                continue
            text = _read_text(path)
            generated = _is_stateforge_generated_file(path)
            replacements: dict[str, str] = {}
            for match in ref_pattern.finditer(text):
                key = match.group("key")
                ref = match.group("gfx")
                if ref in sprites or (key == "icon" and f"{ref}_shine" in sprites):
                    continue
                replacement = SAFE_GFX_REPLACEMENTS.get(ref, "")
                if not replacement and generated:
                    rel = path.relative_to(mod_root).as_posix()
                    if key == "picture" and rel.startswith("events/"):
                        replacement = SAFE_EVENT_PICTURE
                    elif key == "picture" and rel.startswith("common/ideas/"):
                        replacement = SAFE_IDEA_ICON
                if replacement and replacement in sprites:
                    replacements[ref] = replacement
                else:
                    report.add("error", f"Missing installed GFX sprite reference: {ref}", path)
            if not replacements:
                continue
            unique = ", ".join(f"{old}->{new}" for old, new in sorted(replacements.items())[:4])
            if apply_fixes:
                new_text = text
                for old, new in replacements.items():
                    new_text = re.sub(rf"\b{re.escape(old)}\b", new, new_text)
                _write_text(path, new_text, mod_root, "patch_gfx_sprites")
                report.add("error", f"Replaced missing generated GFX sprite reference(s): {unique}.", path, fixed=True)
                report.mark_changed(path)
            else:
                report.add("error", f"Generated file has missing GFX sprite reference(s): {unique}.", path)


def _fix_launcher_descriptors(mod_root: Path, game_major_minor: str, report: PatchReport, apply_fixes: bool) -> None:
    descriptor_dir = mod_root.parent
    if not descriptor_dir.exists():
        return
    target_supported = f"{game_major_minor}.*"
    seen: set[Path] = set()

    def normalize_descriptor(path: Path, *, source: str) -> str | None:
        try:
            resolved = path.resolve()
        except OSError:
            resolved = path
        if resolved in seen or not path.exists():
            return None
        seen.add(resolved)
        text = _read_text(path)
        new_text = re.sub(
            r"picture\s*=\s*\{\s*\"([^\"]+)\"\s*\}",
            r'picture="\1"',
            text,
            flags=re.DOTALL,
        )

        def fix_supported(match: re.Match) -> str:
            value = match.group(1).strip()
            if value in {"*", "1.*", "1.*.*"} or re.fullmatch(r"\d+\.\*", value) or re.fullmatch(r"\d+\.\*\.\*", value):
                return f'supported_version="{target_supported}"'
            return match.group(0)

        new_text = re.sub(r"supported_version\s*=\s*\"([^\"]+)\"", fix_supported, new_text)
        if new_text == text:
            return None
        if apply_fixes:
            guard_path(path)  # hard-lock: descriptors live in mod/workshop dirs, never the game
            safe_backup_file(path, mod_root, label="patch_descriptor")
            path.write_text(new_text, encoding="utf-8")
            report.add("warning", f"Fixed {source} descriptor syntax/version compatibility.", path, fixed=True)
            report.mark_changed(path)
        else:
            report.add("warning", f"{source.title()} descriptor has old syntax or unsupported wildcard version.", path)
        return new_text

    for path in sorted(descriptor_dir.glob("*.mod")):
        text_after = normalize_descriptor(path, source="launcher")
        text_for_source = text_after if text_after is not None else _read_text(path)
        source_match = re.search(r'^\s*path\s*=\s*"([^"]+)"', text_for_source, flags=re.MULTILINE)
        if not source_match:
            continue
        source_descriptor = Path(source_match.group(1)) / "descriptor.mod"
        normalize_descriptor(source_descriptor, source="workshop source")


def _validate_live_scripts(mod_root: Path, report: PatchReport) -> None:
    for rel, kind in SCRIPT_DIRS.items():
        folder = mod_root / rel
        if not folder.exists():
            continue
        for path in sorted(folder.glob("*.txt" if rel != "interface" else "*.gfx")):
            if ".stateforge_backup_" in path.name or ".stateforge_backups" in path.parts:
                continue
            text = _read_text(path)
            validator = _validator_for(kind)
            issues = validator.validate(text, label=str(path.relative_to(mod_root)))
            for issue in issues:
                if issue.severity == "info":
                    continue
                report.add(issue.severity, str(issue), path)


def _validator_for(kind: str):
    if kind == "focus":
        return FocusValidator()
    if kind == "event":
        return EventValidator()
    if kind == "decision":
        return DecisionValidator()
    return GlobalValidator()
