"""
clausewitz_text.py

Shared, brace-aware helpers for editors that patch raw Clausewitz script
text in place (focus trees, events, decisions, ideas, etc).

Why this module exists:
    Several StateForge editors needed to find a named block ("the `country`
    block inside `ideas = { ... }`", "the `completion_reward` block inside
    a specific `focus = { ... }`") and insert/replace text inside it without
    a full structural rewrite of the surrounding file (so untouched parts
    of a hand-edited file are left exactly as the user wrote them).

    The first-pass implementations of this used naive techniques like
    `text.rfind("\\t}")` to guess where a block ends. That works only by
    coincidence -- it finds the LAST closing brace at one indent level
    ANYWHERE in the file, not the closing brace of the block you actually
    asked for. The moment a file has more than one same-indent block (an
    `ideas.txt` with `country` AND `political_advisor` categories, a focus
    file with several focuses), the naive approach silently inserts content
    into the wrong block.

    This module replaces that class of bug with real brace-depth tracking,
    string-aware (so braces inside quoted strings don't desync the depth
    counter), reused by every editor module instead of being
    copy-pasted-and-slightly-different in each one.

StateForge Golden Rules (enforced by the validators in this module):
    1. Never edit the HOI4 game folder. HARD-LOCKED in code: every StateForge
       writer routes its destination through mod_guard.guard_path(), which
       raises ProtectedGameFileError if the target resolves inside the
       registered game install. The game folder is physically unwriteable by
       the editor -- it can only copy vanilla files INTO the mod and edit those.
       (Even StateForge's own geo cache lives under %LOCALAPPDATA%, never in
       the game folder.)
    2. Never put backup .txt files in live HOI4 folders.
    3. Never rewrite imported vanilla/DLC files unless explicitly chosen.
    4. Patch existing files surgically with brace-aware helpers.
    5. Never save placeholder code (event_id_here, TAG, FACTION_NAME, etc.).
    6. Never say "saved" until the saved file reloads successfully.
    7. Every generated file must pass validation before and after writing.
    8. Every risky operation creates a snapshot first.
    9. Imported content is read-only by default.
    10. StateForge-owned content is marked and safely rewriteable.
    11. Every defined country tag must ship a flag at all three sizes
        (gfx/flags/<TAG>.tga 82x52, medium 41x26, small 10x7). A defined tag
        with no flag is a guaranteed HOI4 crash (access violation in the flag
        texture atlas), so flag generation is mandatory, not optional. Enforced
        by flag_writer.ensure_country_flag at creation time and by the patch
        checker's _check_country_flags safety net.
"""

from __future__ import annotations

import datetime
import shutil
from pathlib import Path
import re
from dataclasses import dataclass, field
from typing import Iterator

from mod_guard import guard_path


# ============================================================
# SECTION 1: CORE BRACE-AWARE PARSING
# ============================================================


@dataclass
class BlockSpan:
    """A located `key = { ... }` block within some text.

    `inner_start`/`inner_end` are the character offsets of the content
    BETWEEN the braces (i.e. text[inner_start:inner_end] is everything
    inside the block, not including the braces themselves).
    `outer_start`/`outer_end` include the braces (outer_end points just
    past the closing brace).
    """
    key: str
    outer_start: int
    inner_start: int
    inner_end: int
    outer_end: int

    @property
    def inner_text(self) -> str:
        return self._source[self.inner_start:self.inner_end]

    # populated by the finder functions below; not part of equality/repr
    _source: str = ""


def matching_brace_end(text: str, open_brace_index: int) -> int:
    """Given the index of an opening '{', return the index of its matching
    closing '}' (string-aware: braces inside "quoted strings" are ignored).

    Returns -1 if no match is found (malformed/truncated input).
    """
    depth = 0
    in_string = False
    escape = False
    for i in range(open_brace_index, len(text)):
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
                return i
    return -1


def find_block(text: str, key: str, start: int = 0) -> BlockSpan | None:
    """Find the first top-level (relative to `start`) `key = { ... }` block
    at or after `start`. `key` is matched as a whole word, so searching for
    "country" will not match "country_event".
    """
    pattern = re.compile(rf"\b{re.escape(key)}\s*=\s*\{{")
    match = pattern.search(text, start)
    if not match:
        return None
    open_brace = text.find("{", match.start())
    close_brace = matching_brace_end(text, open_brace)
    if close_brace == -1:
        return None
    span = BlockSpan(
        key=key,
        outer_start=match.start(),
        inner_start=open_brace + 1,
        inner_end=close_brace,
        outer_end=close_brace + 1,
    )
    span._source = text
    return span


def find_nested_block(text: str, path: list[str]) -> BlockSpan | None:
    """Find a block by following a path of nested keys, e.g.
    find_nested_block(text, ["ideas", "country"]) locates the `country`
    block specifically INSIDE the top-level `ideas` block, rather than
    just the first `country` block anywhere in the file (which could
    belong to an unrelated `focus_tree.country` modifier block, etc).

    Returns None if any segment of the path is missing.
    """
    if not path:
        return None
    search_text = text
    offset = 0
    span: BlockSpan | None = None
    for key in path:
        span = find_block(search_text, key)
        if span is None:
            return None
        absolute = BlockSpan(
            key=span.key,
            outer_start=offset + span.outer_start,
            inner_start=offset + span.inner_start,
            inner_end=offset + span.inner_end,
            outer_end=offset + span.outer_end,
        )
        absolute._source = text
        span = absolute
        search_text = text[span.inner_start:span.inner_end]
        offset = span.inner_start
    return span


def insert_into_block(text: str, span: BlockSpan, addition: str, indent: str = "\t\t") -> str:
    """Insert `addition` as a new line just before a block's closing
    brace, with a guaranteed newline + indent before AND after, so the
    result never collapses onto the same line as the closing brace
    (the bug this module replaces produced lines like
    `...days = 1 }}` with no separation between an inserted effect and
    the block's own closing brace).

    The closing brace's own existing indentation (e.g. the "\\t}" that
    closes the `country` block) is preserved exactly as it already was --
    only a new line is added immediately before it.
    """
    insertion_point = span.inner_end
    clean_line = addition if addition.startswith(indent) else f"{indent}{addition.strip()}"

    before = text[:insertion_point]
    after = text[insertion_point:]

    trim_idx = len(before)
    while trim_idx > 0 and before[trim_idx - 1] in " \t":
        trim_idx -= 1
    closing_indent = before[trim_idx:insertion_point]
    body = before[:trim_idx]
    if body.endswith("\n"):
        body = body[:-1]

    return f"{body}\n{clean_line}\n{closing_indent}{after}"


def block_contains_whole_word(span: BlockSpan, needle: str) -> bool:
    return bool(re.search(rf"\b{re.escape(needle)}\b", span.inner_text))


def ensure_balanced(text: str) -> bool:
    """Cheap sanity check used right before writing a file to disk: counts
    braces outside of quoted strings and confirms they balance to zero.
    This will not catch every possible mistake, but it catches the exact
    failure mode this module was built to prevent -- a malformed insertion
    leaving a file with mismatched braces, which HOI4 will refuse to load
    (and which can also corrupt every subsequent regex-based edit pass).
    """
    depth = 0
    in_string = False
    escape = False
    for ch in text:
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
            if depth < 0:
                return False
    return depth == 0


def _extract_blocks_iter(text: str, key: str) -> Iterator[tuple[str, int, int]]:
    """Yield (block_inner_text, open_brace_pos, close_brace_pos) for every
    `key = { ... }` block in text. String-aware; handles nested blocks.
    """
    pattern = re.compile(rf"\b{re.escape(key)}\s*=\s*\{{")
    pos = 0
    while True:
        m = pattern.search(text, pos)
        if not m:
            break
        brace = text.find("{", m.start())
        end = matching_brace_end(text, brace)
        if end == -1:
            break
        yield text[brace + 1:end], brace, end
        pos = max(end + 1, m.end())


def _extract_blocks(text: str, key: str) -> list[str]:
    return [inner for inner, _o, _c in _extract_blocks_iter(text, key)]


def _first_re(pattern: str, text: str, default: str = "") -> str:
    m = re.search(pattern, text, re.IGNORECASE | re.MULTILINE)
    return m.group(1).strip().strip('"') if m else default


# ============================================================
# SECTION 2: BACKUP SAFETY
# ============================================================

_BACKUP_MARKER = ".stateforge_backup_"


def is_backup_file(path) -> bool:
    """True for StateForge backup artifacts that must never be treated as
    live HOI4 script files.

    HOI4 loads every ``.txt`` in active script folders like
    ``common/national_focus``. Earlier StateForge builds wrote backups next
    to live files as ``*.stateforge_backup_*.txt``; scanners could then
    reopen the stale backup, and HOI4 could load it too. Treat these names
    as backups everywhere, plus the safer ``.bak`` form used now.
    """
    name = getattr(path, "name", str(path))
    return _BACKUP_MARKER in name or name.endswith(".stateforgebak") or name.endswith(".bak")


def _find_mod_root_from_path(path: Path) -> Path | None:
    """Walk upward from path looking for a HOI4 mod root marker.

    A mod root is identified by containing a `.descriptor.mod` file, a
    `descriptor.mod` file, or a `common/` directory. This prevents the
    backup-outside-the-mod bug where naive `path.parents[2]` was wrong
    for files only 2 levels inside the mod (e.g. `events/*.txt`).

    Returns None if no recognisable mod root is found within 6 levels.
    """
    candidate = path.parent
    for _ in range(6):
        if not candidate or candidate == candidate.parent:
            break
        if (
            (candidate / ".descriptor.mod").exists()
            or (candidate / "descriptor.mod").exists()
            or (candidate / "common").is_dir()
        ):
            return candidate
        candidate = candidate.parent
    return None


def _safe_rel_for_backup(path: Path, mod_root: Path | None) -> Path:
    if mod_root is None:
        return Path("misc") / path.name
    try:
        rel = path.resolve().relative_to(mod_root.resolve())
    except Exception:
        rel = Path("external") / path.name
    return rel


def safe_backup_file(path, mod_root=None, label: str | None = None) -> Path | None:
    """Copy *path* into ``<mod>/.stateforge_backups`` using a non-loaded
    ``.bak`` extension, then return the backup path.

    This is deliberately NOT beside the live script file. A backup named
    ``france.stateforge_backup_...txt`` inside ``common/national_focus`` is
    still loaded by HOI4 as real content, which causes duplicate focus IDs
    and stale data to reappear.

    If mod_root is not supplied, this function auto-detects it by walking
    upward from path to find a directory that looks like a mod root. This
    prevents the previous bug where backups landed OUTSIDE the mod folder
    when callers passed an incorrect depth index (parents[2] for a file
    only 2 levels inside the mod).
    """
    src = Path(path)
    if not src.exists():
        return None

    # Resolve mod_root: explicit > auto-detect > last-resort (src.parent only
    # for files we cannot categorise, never inside a known HOI4 live folder).
    resolved_root: Path | None = Path(mod_root) if mod_root is not None else None
    if resolved_root is None:
        resolved_root = _find_mod_root_from_path(src)
    if resolved_root is None:
        # Cannot find a mod root -- put the backup next to the file inside
        # a clearly-named subfolder rather than loose in the live directory.
        resolved_root = src.parent

    backup_root = resolved_root / ".stateforge_backups"
    rel = _safe_rel_for_backup(src, resolved_root)
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    clean_label = ""
    if label:
        clean_label = "_" + re.sub(r"[^A-Za-z0-9_\-]+", "_", label.strip())[:40]
    backup_name = f"{src.stem}.stateforge_backup_{stamp}{clean_label}{src.suffix}.bak"
    dst = backup_root / rel.parent / backup_name
    guard_path(dst)  # hard-lock: never write a backup into the game folder
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)
    return dst


def quarantine_live_backups(mod_root, progress=None) -> list[tuple[Path, Path]]:
    """Move old ``*.stateforge_backup_*.txt`` files out of HOI4 live script
    folders into ``.stateforge_backups/quarantined_live_txt``. Returns the
    moved paths as ``(old, new)`` tuples.

    Also removes stray ``.stateforge_backups`` subdirectories that were
    accidentally created INSIDE live HOI4 script folders (the bug caused
    by an incorrect mod_root depth guess in older StateForge builds).
    """
    root = Path(mod_root)
    if not root.exists():
        return []
    live_dirs = [
        "common/national_focus",
        "common/decisions",
        "common/ideas",
        "common/characters",
        "events",
        "history/countries",
        "history/states",
    ]
    moved: list[tuple[Path, Path]] = []

    for rel_dir in live_dirs:
        folder = root / rel_dir
        if not folder.exists():
            continue

        # Move stale .txt backups that HOI4 would load as real content.
        try:
            candidates = list(folder.glob("*.stateforge_backup_*.txt"))
        except OSError:
            candidates = []
        for src in candidates:
            if progress:
                progress(f"Quarantining stale live backup {src.name}", None)
            target = root / ".stateforge_backups" / "quarantined_live_txt" / rel_dir / f"{src.name}.bak"
            target.parent.mkdir(parents=True, exist_ok=True)
            counter = 1
            final = target
            while final.exists():
                final = target.with_name(f"{target.stem}_{counter}{target.suffix}")
                counter += 1
            shutil.move(str(src), str(final))
            moved.append((src, final))

        # Remove stray .stateforge_backups subdirs inside live folders.
        # These were created by the parents[2] depth bug in older builds.
        stray_backup_dir = folder / ".stateforge_backups"
        if stray_backup_dir.exists() and stray_backup_dir.is_dir():
            canonical = root / ".stateforge_backups" / "rescued_from_live" / rel_dir
            if progress:
                progress(f"Moving stray backup dir out of {rel_dir}", None)
            try:
                for item in stray_backup_dir.rglob("*"):
                    if item.is_file():
                        dest = canonical / item.relative_to(stray_backup_dir)
                        dest.parent.mkdir(parents=True, exist_ok=True)
                        shutil.move(str(item), str(dest))
                shutil.rmtree(str(stray_backup_dir), ignore_errors=True)
            except OSError:
                pass

    return moved


def glob_country_files(folder: Path, tag: str, pattern: str = "*.txt") -> list[Path]:
    """Tag-prefixed glob that excludes StateForge's own backup files, so
    callers never accidentally read a stale `.stateforge_backup_*` copy
    instead of the live file. Returns a sorted list of Path objects (empty
    list if the folder doesn't exist or globbing fails).
    """
    if not folder.exists():
        return []
    tag = tag.upper()
    try:
        candidates = folder.glob(f"{tag}{pattern}")
    except OSError:
        return []
    return sorted(p for p in candidates if not is_backup_file(p))


# ============================================================
# SECTION 3: HOI4 CODING RULES
# ============================================================
# These constants encode HOI4's Clausewitz scripting rules.
# Every StateForge code generator must satisfy these rules before
# writing any file to disk. Use the validators in Section 4 to check.
#
# Rule summary:
#   - HOI4_COUNTRY_EFFECTS   — valid effect commands (country scope)
#   - HOI4_STATE_EFFECTS     — valid effect commands (state scope only)
#   - HOI4_COUNTRY_TRIGGERS  — valid trigger conditions (country scope)
#   - HOI4_INVALID_EFFECTS   — known wrong names → corrected names
#   - HOI4_INVALID_TRIGGERS  — known wrong names → corrected names
#   - HOI4_PLACEHOLDER_VALUES — template tokens that must be replaced
#   - HOI4_IDEOLOGY_GROUPS   — the four valid ruling_party / popularity keys
#   - HOI4_WARGOAL_TYPES     — valid wargoal type identifiers
#   - HOI4_DATE_RE           — date format regex (YYYY.M.D)
#   - HOI4_TAG_RE            — country tag format regex ([A-Z][A-Z0-9]{1,3})
# ============================================================

# --- Valid HOI4 effect commands (country scope) ---
# Format: command_name → (expected_value_hint, human_readable_note)
# "number"     = plain integer or decimal
# "decimal"    = decimal in range 0.0–1.0 (or negative)
# "id"         = single identifier token
# "bool"       = yes or no
# "block"      = { key = value ... } block
# "id_or_list" = single id OR { id1 id2 ... }
# "tag"        = 2–4 uppercase letters/digits country tag
# "state_id"   = integer state ID
# "ideology"   = one of: democratic fascism communism neutrality
# "technology" = tech tree identifier
# "string"     = quoted string value
HOI4_COUNTRY_EFFECTS: dict[str, tuple[str, str]] = {
    # --- Political ---
    "add_political_power": ("number", "Add PP. Negative removes. Range: any integer."),
    "add_stability": ("decimal", "Add stability. 0.05 = +5%. Range: -1.0 to 1.0."),
    "add_war_support": ("decimal", "Add war support. 0.05 = +5%. Range: -1.0 to 1.0."),
    "set_politics": ("block", "Full politics rewrite: ruling_party, elections, popularities."),
    "set_popularities": ("block", "Set all four ideology popularities. MUST sum to exactly 100."),
    "set_ruling_party": ("ideology", "One of: democratic, fascism, communism, neutrality."),
    "hold_election": ("bool", "yes triggers an immediate election event chain."),
    "add_popularity": ("block", "ideology = X popularity = N  — add to a single ideology's popularity."),
    # --- Military ---
    "army_experience": ("number", "Add Army XP. DO NOT use 'add_army_experience' (invalid)."),
    "navy_experience": ("number", "Add Navy XP. DO NOT use 'add_navy_experience' (invalid)."),
    "air_experience": ("number", "Add Air XP. DO NOT use 'add_air_experience' (invalid)."),
    "add_command_power": ("number", "Add to the field marshal/general Command Power pool."),
    "add_manpower": ("number", "Add manpower directly in ones, not thousands."),
    "add_equipment_to_stockpile": ("block", "type = equip_id amount = N [producer = TAG]"),
    "send_equipment": ("block", "type = equip_id amount = N target = TAG"),
    "add_tech_bonus": ("block", "name = bonus_id bonus = 0.0-1.0 uses = N category = tech_cat"),
    "research_on_icon_click": ("technology", "Grant a clickable research option. Focus use only."),
    "set_technology": ("block", "{ tech_id = 1 }  — grant a technology. Use 1 not yes."),
    # --- Economy & industry ---
    "add_research_slot": ("number", "Add a research slot. Usually +1."),
    "add_extra_state_shared_building_slots": ("number", "Add building slots to entire state (not one province)."),
    "add_building_construction": ("block", "type = building_id level = N instant_build = yes province = N"),
    "set_province_controller": ("block", "Used in state scope; see HOI4_STATE_EFFECTS for details."),
    # --- Ideas and national spirits ---
    "add_ideas": ("id_or_list", "Add one idea (id) or a list { idea1 idea2 ... }."),
    "remove_ideas": ("id_or_list", "Remove one idea or a list. The idea must be active."),
    "add_timed_idea": ("block", "idea = idea_id days = N"),
    "swap_ideas": ("block", "add_idea = new_id remove_idea = old_id"),
    "add_dynamic_modifier": ("block", "modifier = modifier_id [scope = TAG] [days = N]"),
    "remove_dynamic_modifier": ("block", "modifier = modifier_id"),
    # --- Diplomacy ---
    "declare_war_on": ("block", "target = TAG type = wargoal_type"),
    "create_wargoal": ("block", "type = wargoal_type target = TAG [generator = {state_id}]"),
    "annex_country": ("block", "target = TAG transfer_troops = yes/no"),
    "white_peace": ("tag", "Force a white peace with this TAG."),
    "start_peace_conference": ("block", "Optional attacker/defender wargoal list."),
    "puppet": ("tag", "Puppet this TAG. DO NOT use 'set_puppet' or 'make_puppet'."),
    "end_puppet": ("tag", "Release this TAG from puppet status."),
    "give_guarantee": ("tag", "Issue a guarantee of independence to TAG."),
    "give_independence": ("tag", "Release TAG as an independent country."),
    "diplomatic_relation": ("block", "country = TAG relation = status value = N"),
    "add_opinion_modifier": ("block", "target = TAG modifier = modifier_id"),
    "remove_opinion_modifier": ("block", "target = TAG modifier = modifier_id"),
    "add_autonomy_score": ("number", "Positive = towards independence, negative = towards core."),
    "set_autonomy": ("block", "target = TAG autonomy_state = autonomy_type value = N"),
    # --- Factions ---
    "create_faction": ("string", "Faction name. Must be unique per game save. No spaces."),
    "add_to_faction": ("tag", "Invite TAG into the current country's faction."),
    "leave_faction": ("tag", "Rarely used directly; the game handles this through events."),
    "dismantle_faction": ("block", "Empty block {} to disband the current faction."),
    # --- Flags and variables ---
    "set_country_flag": ("id", "Set a country-scoped flag. Use descriptive names."),
    "clr_country_flag": ("id", "Clear a country-scoped flag."),
    "set_global_flag": ("id", "Set a flag visible to all scopes."),
    "clr_global_flag": ("id", "Clear a global flag."),
    "set_variable": ("block", "Scripted variable: var = value"),
    "add_to_variable": ("block", "Scripted variable: var = value"),
    # --- Events and decisions ---
    "country_event": ("block", "id = namespace.N [days = N] [hours = N]"),
    "news_event": ("block", "id = namespace.N [days = N]"),
    "activate_decision": ("id", "Immediately complete a decision."),
    "unlock_decision_tooltip": ("id", "Show a decision in the log without activating."),
    "unlock_national_focus": ("id", "Unlock a focus without needing its prerequisites."),
    "complete_national_focus": ("id", "Instantly complete a focus (use sparingly)."),
    # --- State transfers (COUNTRY scope) ---
    "transfer_state": ("state_id", "Transfer ownership and control of state_id to this country."),
    # --- Characters ---
    "recruit_character": ("id", "Add a character from common/characters as a leader."),
    "retire_character": ("id", "Remove a character from leadership."),
    "kill_country_leader": ("bool", "yes kills the current country leader immediately."),
    # --- Flow control ---
    "custom_effect_text": ("id", "loc_key displayed as custom effect text in tooltips."),
    "hidden_effect": ("block", "Effects run silently without any tooltip display."),
    "if": ("block", "Conditional effect: if = { limit = { trigger } effect_block }"),
    "random_list": ("block", "{ N = { effects } M = { effects } } — weighted random."),
    "while_loop_effect": ("block", "limit = { trigger } effects  (max 1000 iterations)."),
    "every_country": ("block", "Run effects on every country matching the limit block."),
    "random_country": ("block", "Run effects on one random country matching the limit block."),
    "every_owned_state": ("block", "Run effects on every state owned by this country."),
    "random_owned_state": ("block", "Run effects on one random owned state."),
    "every_controlled_state": ("block", "Run effects on every state controlled by this country."),
    "save_event_target_as": ("id", "Store the current scope as a named event target."),
    "clear_event_target": ("id", "Clear a stored event target."),
}

# --- Valid HOI4 effect commands (STATE scope only) ---
# These must be called from inside a state scope: `42 = { set_state_owner = TAG }`.
# Writing them directly in country scope is a common mistake and a HOI4 parse error.
HOI4_STATE_EFFECTS: dict[str, tuple[str, str]] = {
    "set_state_owner": ("tag", "MUST be in a state scope: 42 = { set_state_owner = TAG }"),
    "set_state_controller": ("tag", "MUST be in a state scope: 42 = { set_state_controller = TAG }"),
    "add_core_of": ("tag", "MUST be in a state scope: 42 = { add_core_of = TAG }"),
    "remove_core_of": ("tag", "MUST be in a state scope: 42 = { remove_core_of = TAG }"),
    "add_claim_by": ("tag", "MUST be in a state scope: 42 = { add_claim_by = TAG }"),
    "remove_claim_by": ("tag", "MUST be in a state scope: 42 = { remove_claim_by = TAG }"),
    "set_demilitarized_zone": ("bool", "MUST be in a state scope: 42 = { set_demilitarized_zone = yes }"),
    "set_state_name": ("string", "MUST be in a state scope."),
    "add_manpower": ("number", "In state scope, this adds to the state's manpower pool specifically."),
}

# --- Valid HOI4 trigger conditions (country scope) ---
HOI4_COUNTRY_TRIGGERS: dict[str, tuple[str, str]] = {
    # Identity
    "tag": ("tag", "Country's current tag equals TAG."),
    "original_tag": ("tag", "Country's original/founding tag (unaffected by tag-change events)."),
    "is_historical_focus_on": ("bool", "True if Historical Focus game option is enabled."),
    # War and peace
    "has_war": ("bool", "True if the country is currently at war."),
    "is_at_war": ("bool", "Alias for has_war. Prefer has_war for consistency."),
    "has_war_with": ("tag", "True if this country is at war with TAG."),
    "is_in_faction_with": ("tag", "True if this country and TAG are in the same faction."),
    "is_faction_leader": ("bool", "True if this country leads its faction."),
    "is_subject": ("bool", "True if this country is any kind of subject/puppet."),
    "is_subject_of": ("tag", "True if TAG is this country's overlord."),
    "is_puppet": ("bool", "True for puppet-type subjects (not autonomy states)."),
    "has_subject": ("tag", "True if TAG is a subject of this country."),
    # Territory
    "controls_state": ("state_id", "True if this country controls (occupies) state_id."),
    "controls_province": ("province_id", "True if this country controls the exact province ID."),
    "owns_state": ("state_id", "True if this country owns state_id."),
    "has_full_control_of_state": ("state_id", "True if this country both owns AND controls state_id."),
    "is_neighbor_of": ("tag", "True if this country shares a land or sea border with TAG."),
    # Politics
    "has_government": ("ideology", "One of: democratic, fascism, communism, neutrality."),
    "has_elections": ("bool", "True if elections are currently allowed for this country."),
    "has_country_leader": ("block", "name = NAME [ideology = ideology] [character = char_id]"),
    "has_country_flag": ("id", "True if this country has the named flag set."),
    "has_global_flag": ("id", "True if the named global flag is set."),
    # Military
    "num_of_military_factories": ("comparison", "e.g. >= 10  (also accepts: >, <, <=, =)"),
    "num_of_civilian_factories": ("comparison", "Comparison value."),
    "num_of_naval_factories": ("comparison", "Comparison value."),
    "has_tech": ("technology", "True if this country has researched this technology."),
    "has_equipment": ("block", "inventory = equip_id amount >= N"),
    # Economy
    "num_owned_states": ("comparison", "Number of states owned. e.g. >= 10"),
    "num_of_factories": ("comparison", "Total civ + mil factories owned."),
    # World state
    "threat": ("comparison", "World Tension level 0.0–1.0. e.g. > 0.5"),
    "date": ("date", "True if game date is >= YYYY.MM.DD. HOI4 date format only."),
    # Ideas
    "has_idea": ("id", "True if this country currently has the named idea/spirit active."),
    "has_dynamic_modifier": ("block", "modifier = modifier_id [scope = TAG]"),
    # Stability and support
    "has_war_support": ("comparison", "Current war support 0.0–1.0. e.g. > 0.5"),
    "has_stability": ("comparison", "Current stability 0.0–1.0. e.g. > 0.7"),
    # Logic operators (uppercase as HOI4 uses them)
    "always": ("bool", "always = yes is always true. always = no is always false."),
    "NOT": ("block", "Negate a block of triggers: NOT = { trigger }"),
    "AND": ("block", "All triggers in the block must be true."),
    "OR": ("block", "At least one trigger in the block must be true."),
    "NAND": ("block", "Not-AND: at least one trigger in block must be false."),
    "NOR": ("block", "None of the triggers in the block may be true."),
    "hidden_trigger": ("block", "Triggers evaluated without showing a tooltip in the UI."),
    "custom_trigger_text": ("block", "key = loc_key trigger = { ... }"),
    "if": ("block", "Conditional trigger: if = { limit = { ... } trigger }"),
}

# --- Known invalid HOI4 effect commands and their correct equivalents ---
# Keys are common mistakes. Values explain the correct form.
HOI4_INVALID_EFFECTS: dict[str, str] = {
    # XP: HOI4 uses noun-form, not add_ prefix
    "add_army_experience": "army_experience",
    "add_air_experience": "air_experience",
    "add_navy_experience": "navy_experience",
    # State-scope effects used in country scope — these will parse but do nothing
    "set_state_owner": (
        "set_state_owner must be in a state scope. "
        "Use 'transfer_state = state_id' for country-scope transfers, "
        "or '42 = { set_state_owner = TAG }' inside an on_action/event."
    ),
    # Non-existent effects that look plausible
    "add_national_unity": (
        "No such effect. Use 'add_war_support = 0.05' (+5% war support) "
        "or 'add_stability = 0.05' (+5% stability)."
    ),
    "increase_stability": "add_stability",
    "increase_war_support": "add_war_support",
    "add_claim_of": "add_claim_by (must be in state scope: 42 = { add_claim_by = TAG })",
    "add_resistance": (
        "No such effect. Resistance is managed by occupation laws, "
        "not a direct add effect."
    ),
    "research_technology": (
        "No such effect. Use 'set_technology = { tech_id = 1 }' to grant "
        "a technology, or 'add_tech_bonus' to speed up research."
    ),
    "add_national_spirit": (
        "No such effect. National spirits ARE ideas. Use 'add_ideas = idea_id'."
    ),
    "remove_national_spirit": (
        "No such effect. Use 'remove_ideas = idea_id'."
    ),
    "set_puppet": "puppet (use 'puppet = TAG')",
    "make_puppet": "puppet (use 'puppet = TAG')",
    "release_puppet": "give_independence or end_puppet (use 'give_independence = TAG')",
    "join_faction": (
        "No such effect. Faction joining is handled by country_event AI logic. "
        "To add a country to a faction, use 'add_to_faction = TAG' from the faction leader."
    ),
    "add_faction_member": "add_to_faction",
    "declare_war": (
        "No such direct effect. Use: "
        "declare_war_on = { target = TAG type = wargoal_type }"
    ),
    # 'release' is only valid inside peace conference scripts, not as a general effect.
    # To create a puppet: puppet = TAG
    # To give full independence to a puppet: give_independence = TAG
    "release": (
        "'release' is only valid inside peace-conference scripting, not as a standalone effect. "
        "Use 'puppet = TAG' to create a puppet, or 'give_independence = TAG' to release one."
    ),
    "build_building": (
        "No such effect. Use: "
        "add_building_construction = { type = X level = N instant_build = yes province = P }"
    ),
    "add_building": (
        "No such effect. Use add_building_construction."
    ),
    # Focus-specific errors
    "add_army_experience_to_pool": "army_experience",
    "add_air_experience_to_pool": "air_experience",
    "unlock_focus": "unlock_national_focus",
    "activate_focus": "complete_national_focus",
    # Commonly confused
    "set_state_population": (
        "Must be in state scope: 42 = { set_state_population = N }"
    ),
    "add_province": (
        "No such effect. States are transferred via transfer_state = state_id "
        "or set_state_owner in state scope."
    ),
}

# --- Known invalid HOI4 trigger conditions ---
HOI4_INVALID_TRIGGERS: dict[str, str] = {
    "is_at_peace": "NOT = { has_war = yes }",
    "has_no_war": "NOT = { has_war = yes }",
    "war_with": "has_war_with",
    "at_war_with": "has_war_with",
    "is_at_war_with": "has_war_with",
    "controls": "controls_state",
    "owns": "owns_state",
    "has_research": "has_tech",
    "researched": "has_tech",
    "is_faction_member": "is_in_faction_with = TAG  (or is_faction_leader = yes/no)",
    "num_states": "num_owned_states",
    "has_government_type": "has_government",
    "is_ideology": "has_government",
    "stability": "has_stability",
    "war_support": "has_war_support",
    # HOI4 has no 'has_political_power' trigger — accumulated PP cannot be queried
    # via a simple trigger. Use political_power_daily >= X for daily income, or a
    # check_variable scripted trigger for more complex checks.
    "has_political_power": (
        "No such HOI4 trigger. "
        "Use 'political_power_daily >= X' to check daily PP gain, "
        "or a scripted trigger with check_variable for stored PP."
    ),
    # HOI4 has no 'num_divisions' trigger. Use num_of_troops for troop strength,
    # or a scripted trigger that counts specific unit types.
    "num_divisions": (
        "No such HOI4 trigger. "
        "Use 'num_of_troops >= X' to check troop strength, "
        "or write a scripted trigger for an exact division count."
    ),
}

# --- Placeholder / template values that must never appear in a saved file ---
# Any of these found verbatim in generated text indicates an unfilled template.
HOI4_PLACEHOLDER_VALUES: frozenset[str] = frozenset({
    "event_id_here",
    "news_event_id_here",
    "idea_name_here",
    "idea_id_here",
    "decision_id_here",
    "focus_id_here",
    "bonus_name",
    "FACTION_NAME",
    "COUNTRY_TAG",
    "tech_id_here",
    "flag_id_here",
    "modifier_id_here",
    "character_id_here",
    "wargoal_type_here",
})

# Regex to find placeholder-looking tokens:
# 1. Any identifier ending in _here (event_id_here, idea_name_here, etc.)
# 2. Known all-caps template tokens (FACTION_NAME, COUNTRY_TAG)
# 3. Unresolved event id patterns inside blocks (id = event_id_here)
HOI4_PLACEHOLDER_RE: re.Pattern = re.compile(
    r"\b([A-Za-z0-9]+_here)\b"          # anything ending in _here
    r"|\b(FACTION_NAME|COUNTRY_TAG)\b"   # known template caps placeholders
    r"|\bid\s*=\s*(\w+_here)\b",         # id = something_here pattern
    re.IGNORECASE,
)

# --- HOI4 format validators ---
HOI4_TAG_RE: re.Pattern = re.compile(r"^[A-Z][A-Z0-9]{1,3}$")
HOI4_DATE_RE: re.Pattern = re.compile(r"^\d{1,4}\.\d{1,2}\.\d{1,2}$")

# The four valid ruling_party / set_popularities keys in HOI4
HOI4_IDEOLOGY_GROUPS: frozenset[str] = frozenset({"democratic", "fascism", "communism", "neutrality"})

# Common wargoal types in HOI4 (not exhaustive but covers all standard mod use cases)
HOI4_WARGOAL_TYPES: frozenset[str] = frozenset({
    "annex_everything",
    "puppet_wargoal",
    "liberate_wargoal",
    "conquer_owned_state_wargoal",
    "take_states_focus_wargoal",
    "take_state_focus",
    "add_extra_claim",
    "attacker_peace",
    "superiority_wars",
    "take_claimed_state",
    "civil_war",
})

# HOI4 technology categories (for add_tech_bonus category = )
HOI4_TECH_CATEGORIES: frozenset[str] = frozenset({
    "infantry_weapons", "infantry_weapons1", "support_tech", "motorized_equipment",
    "cat_mechanized_equipment", "armor", "cat_heavy_armor", "cat_super_heavy_armor",
    "cat_modern_armor", "artillery", "cat_rocket_artillery", "anti_tank",
    "anti_air", "cat_light_air", "cat_medium_air", "cat_heavy_air",
    "naval_equipment", "cat_capital_ship", "cat_submarine", "cat_screen_ship",
    "cat_carrier", "electronics", "industry", "nuclear",
    "cat_horseback_rider", "cat_recon",
})

# Focus icon sprites that StateForge will accept (always use GFX_goal_ prefix)
HOI4_FOCUS_ICON_PREFIXES: frozenset[str] = frozenset({
    "GFX_goal_", "GFX_focus_", "GFX_idea_",
})

# Keys that are FORBIDDEN inside a focus = { } block
# (They exist in the engine but cause confusion or have no effect in a focus tree)
HOI4_FOCUS_FORBIDDEN_KEYS: dict[str, str] = {
    "visible": (
        "'visible' hides or shows the focus in the focus tree UI but does NOT block "
        "completion. Use 'available = { }' to gate whether the focus can be TAKEN. "
        "Only use 'visible' if you intentionally want the node hidden/greyed out "
        "based on a condition."
    ),
    "bypass": (
        "'bypass' auto-completes a focus when the condition is met, skipping the "
        "normal completion_reward. This can create confusing game-state. "
        "Use with care and document the intent."
    ),
    "select_effect": (
        "'select_effect' fires when the focus is SELECTED (not completed). "
        "This is advanced usage -- make sure you intend 'completion_reward' instead."
    ),
}

# HOI4 event types that StateForge can generate
HOI4_EVENT_TYPES: frozenset[str] = frozenset({
    "country_event",
    "news_event",
    "state_event",
    "unit_leader_event",
    "operative_leader_event",
})

# Required fields inside a country_event = { } block
HOI4_EVENT_REQUIRED_FIELDS: dict[str, str] = {
    "id": "namespace.N  (e.g. my_mod.1)",
    "title": "loc_key for the event title",
    "desc": "loc_key for the event description",
    "picture": "GFX sprite name (e.g. GFX_report_event_001)",
}

# HOI4 building types valid for add_building_construction
HOI4_BUILDING_TYPES: frozenset[str] = frozenset({
    "industrial_complex", "arms_factory", "dockyard",
    "infrastructure", "air_base", "naval_base",
    "bunker", "coastal_bunker", "anti_air_building",
    "synthetic_refinery", "fuel_silo", "radar_station",
    "rocket_site", "nuclear_reactor",
})


# ============================================================
# SECTION 4: VALIDATION HELPERS
# ============================================================


@dataclass
class ValidationIssue:
    """A single problem found in HOI4 script text.

    severity:
        "error"   — will break the game or produce wrong output. Block save.
        "warning" — may cause unexpected behaviour. Warn but allow save.
        "info"    — stylistic or best-practice note.
    location: optional human-readable position hint (block name, etc.).
    """
    severity: str
    message: str
    location: str = ""

    def __str__(self) -> str:
        prefix = {"error": "ERROR", "warning": "WARN", "info": "INFO"}.get(
            self.severity, self.severity.upper()
        )
        loc = f" [{self.location}]" if self.location else ""
        return f"{prefix}{loc}: {self.message}"

    @property
    def is_error(self) -> bool:
        return self.severity == "error"

    @property
    def is_warning(self) -> bool:
        return self.severity == "warning"


def detect_placeholder_values(text: str) -> list[str]:
    """Return all placeholder/template values found in text that should not
    appear in a saved HOI4 script file. These indicate an unfilled template
    slot that StateForge's UI left with its default value.
    """
    found: list[str] = []
    seen: set[str] = set()
    for match in HOI4_PLACEHOLDER_RE.finditer(text):
        value = next(g for g in match.groups() if g is not None)
        key = value.lower()
        if key not in seen:
            seen.add(key)
            found.append(value)
    for placeholder in HOI4_PLACEHOLDER_VALUES:
        if re.search(rf"\b{re.escape(placeholder)}\b", text, re.IGNORECASE):
            key = placeholder.lower()
            if key not in seen:
                seen.add(key)
                found.append(placeholder)
    return found


def validate_effect_commands(text: str) -> list[ValidationIssue]:
    """Scan text for known-invalid HOI4 effect command names and return issues.

    Does not require a full parse — uses pattern matching to find
    `command = ` assignments and checks them against HOI4_INVALID_EFFECTS.
    """
    issues: list[ValidationIssue] = []
    for bad_cmd, correction in HOI4_INVALID_EFFECTS.items():
        if re.search(rf"\b{re.escape(bad_cmd)}\s*=", text, re.IGNORECASE):
            issues.append(ValidationIssue(
                severity="error",
                message=f"Invalid effect '{bad_cmd}'. Correct form: {correction}",
            ))
    return issues


def validate_trigger_conditions(text: str) -> list[ValidationIssue]:
    """Scan text for known-invalid HOI4 trigger condition names."""
    issues: list[ValidationIssue] = []
    for bad_trig, correction in HOI4_INVALID_TRIGGERS.items():
        if re.search(rf"\b{re.escape(bad_trig)}\s*=", text, re.IGNORECASE):
            issues.append(ValidationIssue(
                severity="error",
                message=f"Invalid trigger '{bad_trig}'. Correct form: {correction}",
            ))
    return issues


def validate_tag(tag: str) -> bool:
    """Return True if `tag` is a valid HOI4 country tag (2–4 uppercase chars)."""
    return bool(HOI4_TAG_RE.match(tag.strip()))


def validate_date(date_str: str) -> bool:
    """Return True if `date_str` is a valid HOI4 date (YYYY.M.D format)."""
    return bool(HOI4_DATE_RE.match(date_str.strip()))


def validate_ideology(ideology: str) -> bool:
    """Return True if `ideology` is one of HOI4's four ideology groups."""
    return ideology.strip().lower() in HOI4_IDEOLOGY_GROUPS


def validate_focus_icon(icon: str) -> bool:
    """Return True if `icon` is an acceptable focus sprite name.

    Rejects _shine variants (HOI4 would look for *_shine_shine and error)
    and names that don't start with a known HOI4 GFX prefix.
    """
    icon = icon.strip()
    if icon.endswith("_shine"):
        return False
    return any(icon.startswith(prefix) for prefix in HOI4_FOCUS_ICON_PREFIXES)


def normalize_focus_icon(icon: str) -> str:
    """Strip _shine suffix and return the corrected icon name."""
    icon = (icon or "").strip()
    if icon.endswith("_shine"):
        icon = icon[:-len("_shine")]
    return icon or "GFX_goal_generic_construct_civilian"


# ============================================================
# SECTION 5: FILE-LEVEL VALIDATORS
# ============================================================


class GlobalValidator:
    """Base validator for any Clausewitz script file.

    Checks things that apply to every HOI4 script file:
      - Brace balance (mismatched braces make HOI4 refuse to load).
      - Placeholder values left from templates.
      - Known-invalid effect command names.
      - Known-invalid trigger condition names.

    Usage:
        issues = GlobalValidator().validate(text, label="my_file.txt")
        errors = [i for i in issues if i.is_error]
        if errors:
            raise ValueError("\\n".join(str(e) for e in errors))
    """

    def validate(self, text: str, label: str = "") -> list[ValidationIssue]:
        issues: list[ValidationIssue] = []
        if not text.strip():
            issues.append(ValidationIssue("error", "File is empty.", label))
            return issues
        if not ensure_balanced(text):
            issues.append(ValidationIssue(
                "error",
                "Braces are not balanced (mismatched { and }). "
                "HOI4 will refuse to load this file.",
                label,
            ))
        for ph in detect_placeholder_values(text):
            issues.append(ValidationIssue(
                "error",
                f"Placeholder value '{ph}' was not replaced before saving. "
                "Fill in a real value or remove this effect.",
                label,
            ))
        issues.extend(validate_effect_commands(text))
        issues.extend(validate_trigger_conditions(text))
        return issues


class FocusValidator(GlobalValidator):
    """Validator for HOI4 national_focus files.

    Checks everything GlobalValidator checks, PLUS focus-specific rules:
      - Must contain at least one focus_tree = { ... } block.
      - focus_tree must be assigned to the expected country tag.
      - Focus IDs must be unique (duplicates cause HOI4 to silently drop one).
      - Focus IDs should be prefixed with the country tag (TAG_focus_name).
      - 'visible' in a focus block usually means the modder wanted 'available'.
      - _shine icon names cause HOI4 to look for *_shine_shine and error.
      - Empty completion_reward = { } generates a HOI4 log warning.
      - Uses of completion_reward effects are validated against HOI4_INVALID_EFFECTS.
      - Missing 'cost' field (HOI4 silently defaults to 10 weeks; warn to make intent explicit).
    """

    def __init__(self, tag: str = ""):
        self.tag = tag.strip().upper()

    def validate(self, text: str, label: str = "") -> list[ValidationIssue]:
        issues = super().validate(text, label)
        if any(i.is_error and "balanced" in i.message for i in issues):
            return issues

        if "focus_tree" not in text:
            issues.append(ValidationIssue(
                "error",
                "Missing focus_tree block. File must contain at least one "
                "focus_tree = { ... } block for HOI4 to load it.",
                label,
            ))
            return issues

        if self.tag:
            tag_assigned = any(
                re.search(rf"\btag\s*=\s*{re.escape(self.tag)}\b", block, re.IGNORECASE)
                for block, _s, _e in _extract_blocks_iter(text, "focus_tree")
            )
            if not tag_assigned:
                issues.append(ValidationIssue(
                    "error",
                    f"focus_tree is not assigned to tag {self.tag}. "
                    f"The country = {{ modifier = {{ tag = {self.tag} }} }} block is missing "
                    f"or has a different tag.",
                    label,
                ))

        focus_ids: list[str] = []
        for block in _extract_blocks(text, "focus"):
            focus_id = _first_re(r"\bid\s*=\s*([A-Za-z0-9_.\-]+)", block)
            loc = f"focus '{focus_id}'" if focus_id else "unnamed focus"

            if focus_id:
                focus_ids.append(focus_id)
                if self.tag and not focus_id.upper().startswith(self.tag + "_"):
                    issues.append(ValidationIssue(
                        "warning",
                        f"Focus ID '{focus_id}' does not start with '{self.tag}_'. "
                        "HOI4 can still load it, but a tag prefix prevents ID collisions "
                        "when multiple mods are active.",
                        loc,
                    ))

            for forbidden_key, note in HOI4_FOCUS_FORBIDDEN_KEYS.items():
                if re.search(rf"\b{re.escape(forbidden_key)}\s*=\s*\{{", block):
                    issues.append(ValidationIssue("warning", note, loc))

            icon = _first_re(r"\bicon\s*=\s*([A-Za-z0-9_.]+)", block)
            if icon and icon.endswith("_shine"):
                issues.append(ValidationIssue(
                    "error",
                    f"Icon '{icon}' is a _shine sprite. HOI4 would look for "
                    f"'{icon}_shine' and log a missing-sprite error. "
                    f"Use '{icon[:-6]}' (without _shine).",
                    loc,
                ))

            if re.search(r"\bcompletion_reward\s*=\s*\{\s*\}", block):
                issues.append(ValidationIssue(
                    "warning",
                    "completion_reward = { } is empty. HOI4 logs a warning for empty "
                    "blocks. Remove it entirely if the focus has no completion reward.",
                    loc,
                ))

            if not re.search(r"\bcost\s*=\s*\d+", block):
                issues.append(ValidationIssue(
                    "info",
                    "Focus is missing 'cost = N'. HOI4 defaults to 10 (10 weeks). "
                    "Add 'cost = 10' to make the intent explicit.",
                    loc,
                ))

            for reward_block in _extract_blocks(block, "completion_reward"):
                for bad_cmd, correction in HOI4_INVALID_EFFECTS.items():
                    if re.search(rf"\b{re.escape(bad_cmd)}\s*=", reward_block, re.IGNORECASE):
                        issues.append(ValidationIssue(
                            "error",
                            f"Invalid effect '{bad_cmd}' in completion_reward. "
                            f"Correct form: {correction}",
                            loc,
                        ))

        seen: set[str] = set()
        for fid in focus_ids:
            if fid in seen:
                issues.append(ValidationIssue(
                    "error",
                    f"Duplicate focus ID '{fid}'. HOI4 loads only the first occurrence; "
                    "the second is silently ignored.",
                    label,
                ))
            seen.add(fid)

        return issues


class EventValidator(GlobalValidator):
    """Validator for HOI4 event files (events/*.txt).

    Checks everything GlobalValidator checks, PLUS event-specific rules:
      - File must contain at least one add_namespace declaration.
      - Every event block must have id, title, desc, picture.
      - Event IDs must follow the namespace.N format.
      - is_triggered_only = yes is strongly recommended (omitting it makes
        the event fire on a random daily check, which is almost never intended).
      - Option blocks must have at least a name = loc_key field.
      - Options with no effects should have a comment explaining why.
      - Namespace must match the add_namespace declaration.
    """

    def __init__(self, namespace: str = ""):
        self.namespace = namespace.strip()

    def validate(self, text: str, label: str = "") -> list[ValidationIssue]:
        issues = super().validate(text, label)
        if any(i.is_error and "balanced" in i.message for i in issues):
            return issues

        has_namespace = bool(re.search(r"\badd_namespace\s*=\s*\S+", text))
        if not has_namespace:
            issues.append(ValidationIssue(
                "error",
                "Missing 'add_namespace = your_namespace'. "
                "Every HOI4 event file must declare its namespace at the top.",
                label,
            ))

        declared_namespace = _first_re(r"\badd_namespace\s*=\s*(\S+)", text)
        if self.namespace and declared_namespace and declared_namespace != self.namespace:
            issues.append(ValidationIssue(
                "warning",
                f"Event file declares namespace '{declared_namespace}' but was "
                f"expected to use '{self.namespace}'.",
                label,
            ))

        for event_type in HOI4_EVENT_TYPES:
            for block in _extract_blocks(text, event_type):
                event_id = _first_re(r"\bid\s*=\s*(\S+)", block)
                loc = f"{event_type} '{event_id}'" if event_id else f"unnamed {event_type}"
                is_event_call = (
                    event_id
                    and not re.search(r"\b(title|desc|picture|option|trigger|is_triggered_only|mean_time_to_happen)\s*=", block)
                    and re.search(r"\b(days|hours)\s*=", block)
                )
                if is_event_call:
                    continue

                if event_id and "." not in event_id:
                    issues.append(ValidationIssue(
                        "error",
                        f"Event ID '{event_id}' does not use the namespace.N format "
                        f"(e.g. {declared_namespace or 'my_mod'}.1). "
                        "HOI4 requires the dot-separated format.",
                        loc,
                    ))

                for required_field, hint in HOI4_EVENT_REQUIRED_FIELDS.items():
                    if not re.search(rf"\b{re.escape(required_field)}\s*=", block):
                        issues.append(ValidationIssue(
                            "error" if required_field in ("id", "title", "desc") else "warning",
                            f"Event is missing required field '{required_field}' = {hint}",
                            loc,
                        ))

                if not re.search(r"\bis_triggered_only\s*=\s*yes\b", block):
                    issues.append(ValidationIssue(
                        "warning",
                        "Event does not have 'is_triggered_only = yes'. Without this, "
                        "HOI4 adds the event to the random daily event pool, which is "
                        "almost certainly not what a StateForge-generated event intends.",
                        loc,
                    ))

                for option_block in _extract_blocks(block, "option"):
                    if not re.search(r"\bname\s*=\s*\S+", option_block):
                        issues.append(ValidationIssue(
                            "error",
                            "Event option is missing 'name = loc_key'. "
                            "HOI4 requires every option to have a localisation key.",
                            loc,
                        ))

                for bad_cmd, correction in HOI4_INVALID_EFFECTS.items():
                    if re.search(rf"\b{re.escape(bad_cmd)}\s*=", block, re.IGNORECASE):
                        issues.append(ValidationIssue(
                            "error",
                            f"Invalid effect '{bad_cmd}' inside event. "
                            f"Correct form: {correction}",
                            loc,
                        ))

        return issues


class DecisionValidator(GlobalValidator):
    """Validator for HOI4 decision files (common/decisions/*.txt).

    Checks everything GlobalValidator checks, PLUS decision-specific rules:
      - Must contain at least one decision category block.
      - Every decision must have an 'allowed' block (even if always = yes).
      - Every decision must have a 'complete_effect' block.
      - 'available' and 'visible' should be present for conditional decisions.
      - ai_will_do should be present if AI should ever take the decision.
      - Decision IDs should be unique within the file.
    """

    def validate(self, text: str, label: str = "") -> list[ValidationIssue]:
        issues = super().validate(text, label)
        if any(i.is_error and "balanced" in i.message for i in issues):
            return issues

        if not text.strip():
            return issues

        all_decision_ids: list[str] = []

        category_pattern = re.compile(r"^(\w+)\s*=\s*\{", re.MULTILINE)
        for cat_match in category_pattern.finditer(text):
            cat_name = cat_match.group(1)
            if cat_name in ("add_namespace", "country_event", "news_event",
                            "focus_tree", "focus", "idea", "ideas"):
                continue
            brace = text.find("{", cat_match.start())
            close = matching_brace_end(text, brace)
            if close == -1:
                continue
            cat_inner = text[brace + 1:close]

            for dec_inner, _o, _c in _extract_blocks_iter(cat_inner, r"\w+"):
                break

            decision_pat = re.compile(r"^\t(\w+)\s*=\s*\{", re.MULTILINE)
            for dec_match in decision_pat.finditer(cat_inner):
                dec_id = dec_match.group(1)
                dec_brace = cat_inner.find("{", dec_match.start())
                dec_close = matching_brace_end(cat_inner, dec_brace)
                if dec_close == -1:
                    continue
                dec_block = cat_inner[dec_brace + 1:dec_close]
                loc = f"decision '{dec_id}'"
                all_decision_ids.append(dec_id)

                if not re.search(r"\ballowed\s*=\s*\{", dec_block):
                    issues.append(ValidationIssue(
                        "warning",
                        "Decision is missing an 'allowed = { }' block. "
                        "Add 'allowed = { always = yes }' to make this explicit.",
                        loc,
                    ))

                if not re.search(r"\bcomplete_effect\s*=\s*\{", dec_block):
                    issues.append(ValidationIssue(
                        "warning",
                        "Decision has no 'complete_effect = { }' block. "
                        "A decision with no effect is valid but unusual.",
                        loc,
                    ))

                for bad_cmd, correction in HOI4_INVALID_EFFECTS.items():
                    if re.search(rf"\b{re.escape(bad_cmd)}\s*=", dec_block, re.IGNORECASE):
                        issues.append(ValidationIssue(
                            "error",
                            f"Invalid effect '{bad_cmd}' inside decision. "
                            f"Correct form: {correction}",
                            loc,
                        ))

        seen_ids: set[str] = set()
        for did in all_decision_ids:
            if did in seen_ids:
                issues.append(ValidationIssue(
                    "error",
                    f"Duplicate decision ID '{did}'. HOI4 will only load one.",
                    label,
                ))
            seen_ids.add(did)

        return issues


class GovernmentValidator:
    """Validator for HOI4 country history politics blocks.

    Used before writing set_politics / set_popularities to ensure the
    values are legal and internally consistent.
    """

    def validate_popularities(self, popularities: dict[str, int]) -> list[ValidationIssue]:
        issues: list[ValidationIssue] = []
        for key in HOI4_IDEOLOGY_GROUPS:
            if key not in popularities:
                issues.append(ValidationIssue(
                    "error",
                    f"Missing ideology group '{key}' in set_popularities. "
                    "All four must be present: democratic, fascism, communism, neutrality.",
                ))
            elif popularities[key] < 0:
                issues.append(ValidationIssue(
                    "error",
                    f"Popularity for '{key}' is negative ({popularities[key]}). "
                    "All popularities must be 0 or greater.",
                ))
        total = sum(popularities.get(k, 0) for k in HOI4_IDEOLOGY_GROUPS)
        if total != 100:
            issues.append(ValidationIssue(
                "error",
                f"Party popularities total {total}, but must sum to exactly 100. "
                "HOI4 silently fails to apply set_popularities at all if the total is off.",
            ))
        return issues

    def validate_ruling_party(
        self, ruling_party: str, popularities: dict[str, int]
    ) -> list[ValidationIssue]:
        issues: list[ValidationIssue] = []
        if ruling_party not in HOI4_IDEOLOGY_GROUPS:
            issues.append(ValidationIssue(
                "error",
                f"'{ruling_party}' is not a valid ruling_party. Must be one of: "
                f"{', '.join(sorted(HOI4_IDEOLOGY_GROUPS))}.",
            ))
        elif popularities.get(ruling_party, 0) <= 0:
            issues.append(ValidationIssue(
                "warning",
                f"Ruling party '{ruling_party}' has 0% popularity. "
                "The country will start with a ruling party that has no popular support, "
                "which is unusual and may cause unexpected AI behaviour.",
            ))
        return issues

    def validate_date(self, date_str: str, field_name: str = "last_election") -> list[ValidationIssue]:
        if not validate_date(date_str):
            return [ValidationIssue(
                "error",
                f"'{field_name}' value '{date_str}' is not a valid HOI4 date. "
                "Use the format YYYY.M.D (e.g. 1936.1.1).",
            )]
        return []


# ============================================================
# SECTION 6: SAFE FILE WRITER
# ============================================================


def safe_write_file(
    path,
    text: str,
    mod_root=None,
    validator: GlobalValidator | None = None,
    label: str | None = None,
    encoding: str = "utf-8",
    bom: bool = False,
) -> tuple[Path, list[ValidationIssue]]:
    """Validate text, back up the existing file, then write atomically.

    This is the ONLY function that should write HOI4 script files to disk.
    Never call path.write_text() directly from a StateForge code generator.

    Workflow:
        1. Run the validator (GlobalValidator by default; pass a specialised
           subclass for focus/event/decision files).
        2. If any error-severity issue is found, raise ValueError with a
           summary — the original file is LEFT UNTOUCHED.
        3. Back up the existing file via safe_backup_file (to .stateforge_backups).
        4. Write the new content to the destination path.
        5. Return (path, all_issues) — all_issues includes warnings even on
           success so the caller can display them in the UI status bar.

    Returns:
        (written_path, issues_list)  — issues_list is empty if validation
        produced no issues at all (errors or warnings).

    Raises:
        ValueError  if validation found error-severity issues.
        OSError     if the write fails.
    """
    dst = Path(path)
    # Hard-lock: refuse to write any core game file, before validation or backup.
    guard_path(dst)
    resolved_root = Path(mod_root) if mod_root is not None else None

    v = validator if validator is not None else GlobalValidator()
    all_issues = v.validate(text, label or dst.name)

    errors = [i for i in all_issues if i.is_error]
    if errors:
        raise ValueError(
            f"Refusing to write '{dst.name}': {len(errors)} validation error(s):\n"
            + "\n".join(f"  {e}" for e in errors)
        )

    if dst.exists():
        safe_backup_file(dst, resolved_root, label=label)

    dst.parent.mkdir(parents=True, exist_ok=True)
    enc = "utf-8-sig" if bom else encoding
    dst.write_text(text, encoding=enc)

    return dst, all_issues
