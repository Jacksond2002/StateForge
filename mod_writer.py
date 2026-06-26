"""
mod_writer.py

Implements HOI4's "mod override" file resolution and copy-on-write logic.

HOI4 mods work by mirroring the game's folder structure. If a file exists
at the same relative path inside the mod folder, the mod's copy is used
INSTEAD of the game's copy for that file (whole-file override, not a merge,
for history/states/*.txt specifically).

StateForge's editing model:
    1. To find a state's *current* data, check MOD folder first
       (mod/history/states/64-Brandenburg.txt). If present, that's the
       active version -- load it.
    2. If not present in MOD folder, fall back to GAME folder
       (game/history/states/64-Brandenburg.txt) and load that as the
       "vanilla" baseline.
    3. The instant the user commits an edit (e.g. types a new owner tag and
       confirms), StateForge:
         a. Ensures mod/history/states/ exists (creates any missing
            directories).
         b. If the mod override file does NOT exist yet, copies the
            resolved source file (the one currently being viewed --
            whichever was active) into the mod path FIRST, preserving the
            exact original filename, before applying the edit.
         c. Writes the edited content to the mod override path.
    4. The GAME folder is never written to. It is treated as strictly
       read-only ground truth.

This file also contains the "what's missing" mod-folder validation used on
the setup screen (game/mod selection), per StateForge's lightweight check:
we look for the existence of `history/states` and `map` since those are
what the editor actually needs to function, and report anything missing so
the user can let StateForge scaffold it.
"""

from __future__ import annotations
import shutil
from dataclasses import dataclass
from pathlib import Path

from state_parser import ParsedState, load_state_file, save_state_file
from clausewitz_text import safe_backup_file
from mod_guard import register_game_root, register_mod_root, guard_path


# Relative paths (from either game root or mod root) that StateForge cares
# about for its own operation. Used both for validation messaging and for
# scaffolding empty mods.
REQUIRED_RELATIVE_DIRS = [
    "history/states",
    "history/countries",
    "map",
    "common/country_tags",
]

# A bare-minimum mod descriptor, written only if the mod folder is missing
# a .mod file entirely (i.e. it's a brand new empty folder, not yet a
# real HOI4 mod). This lets StateForge "create" a mod folder from scratch
# per the user's request, without clobbering an existing real mod's
# descriptor.
DESCRIPTOR_TEMPLATE = """\
name="{mod_name}"
path="mod/{mod_folder_name}"
supported_version="*.*.*"
"""


@dataclass
class OverrideResolution:
    """Result of resolving where a given relative path's active version
    currently lives.
    """
    relative_path: str
    active_path: Path          # the file StateForge should READ
    is_mod_override: bool      # True if active_path is inside the mod folder
    game_path: Path | None     # vanilla source path, if it exists
    mod_path: Path             # where an override WOULD live / does live


class ModWriter:
    def __init__(self, game_root: str, mod_root: str):
        self.game_root = Path(game_root)
        self.mod_root = Path(mod_root)
        # Hard-lock: register the game install as protected and the mod folder
        # as the only permitted write root for the rest of this session.
        register_game_root(game_root)
        register_mod_root(mod_root)

    # -- resolution ----------------------------------------------------------

    def resolve(self, relative_path: str) -> OverrideResolution:
        """Given a path like 'history/states/64-Brandenburg.txt', determine
        whether the mod already overrides it, and what the read/write
        targets are.
        """
        rel = Path(relative_path)
        game_path = self.game_root / rel
        mod_path = self.mod_root / rel

        game_exists = game_path.exists()
        mod_exists = mod_path.exists()

        if mod_exists:
            active = mod_path
            is_override = True
        elif game_exists:
            active = game_path
            is_override = False
        else:
            # Neither exists -- caller will likely be creating a brand new
            # state file. Default the "active" target to the mod path since
            # that's the only place we're allowed to write.
            active = mod_path
            is_override = False

        return OverrideResolution(
            relative_path=relative_path,
            active_path=active,
            is_mod_override=is_override,
            game_path=game_path if game_exists else None,
            mod_path=mod_path,
        )

    # -- state file loading ----------------------------------------------------

    def load_state(self, relative_path: str, active_history_date: str | None = None) -> ParsedState:
        """Load whichever version of a state file is currently active
        (mod override if present, otherwise game baseline).
        """
        res = self.resolve(relative_path)
        parsed = load_state_file(
            str(res.active_path),
            is_override=res.is_mod_override,
            active_history_date=active_history_date,
        )
        return parsed

    def commit_state_edit(self, relative_path: str, parsed: ParsedState) -> Path:
        """Write an edited ParsedState to the mod override location,
        copy-on-write style:
            - If the mod file doesn't exist yet, create any missing parent
              directories.
            - Always write the EDITED content (not a raw copy) to the mod
              path -- the "copy" step is implicit because `parsed` was
              loaded from whichever file was active (game or mod), and we
              always persist to the mod path. This guarantees the mod file
              ends up containing the full original content plus the edit,
              exactly matching the "duplicate then edit" behavior requested.

        Returns the path that was written.
        """
        mod_path = self.mod_root / Path(relative_path)
        guard_path(mod_path)
        mod_path.parent.mkdir(parents=True, exist_ok=True)
        if mod_path.exists():
            safe_backup_file(mod_path, self.mod_root, label="state")
        save_state_file(parsed, str(mod_path))
        return mod_path

    def revert_override(self, relative_path: str) -> bool:
        """Delete a mod override file, reverting that state back to the
        game's vanilla version. Returns True if a file was deleted.
        """
        mod_path = self.mod_root / Path(relative_path)
        guard_path(mod_path)
        if mod_path.exists():
            mod_path.unlink()
            return True
        return False

    # -- raw passthrough copy (used for non-state assets if ever needed) -------

    def copy_to_mod(self, relative_path: str) -> Path:
        """Straight byte-for-byte copy of a game file into the mod folder
        at the same relative path, creating directories as needed. Used for
        any non-text asset that StateForge might need to duplicate without
        parsing (kept here for completeness / future file types).
        """
        rel = Path(relative_path)
        src = self.game_root / rel
        dst = self.mod_root / rel
        guard_path(dst)
        dst.parent.mkdir(parents=True, exist_ok=True)
        if not dst.exists() and src.exists():
            shutil.copy2(src, dst)
        return dst


# ---------------------------------------------------------------------------
# Validation / scaffolding for the setup screen
# ---------------------------------------------------------------------------

@dataclass
class FolderValidationIssue:
    """Folder-level setup check result (distinct from clausewitz_text.ValidationIssue)."""
    relative_dir: str
    exists_in_game: bool
    exists_in_mod: bool
    severity: str  # "missing_in_mod" (normal, expected) or "missing_everywhere" (bad)


def validate_mod_setup(game_root: str, mod_root: str) -> list[FolderValidationIssue]:
    """Check the folders StateForge needs to function. A mod folder is NOT
    expected to already contain history/states/map content (that's the
    whole point -- it gets populated as the user makes edits), so
    'missing_in_mod' is normal/info-level. We only flag real problems:
    directories missing from BOTH game and mod (which would mean the game
    install itself is broken/incomplete).
    """
    game = Path(game_root)
    mod = Path(mod_root)
    issues = []

    for rel in REQUIRED_RELATIVE_DIRS:
        game_exists = (game / rel).exists()
        mod_exists = (mod / rel).exists()

        if not game_exists and not mod_exists:
            severity = "missing_everywhere"
        elif not mod_exists:
            severity = "missing_in_mod"
        else:
            continue  # both exist, nothing to report

        issues.append(FolderValidationIssue(
            relative_dir=rel,
            exists_in_game=game_exists,
            exists_in_mod=mod_exists,
            severity=severity,
        ))

    return issues


def scaffold_mod_structure(mod_root: str, mod_name: str = "MyMod") -> list[str]:
    """Create the directory skeleton StateForge needs inside the mod
    folder, and a minimal .mod descriptor if one doesn't already exist.
    Returns a list of human-readable actions taken, for display to the user.
    """
    mod = Path(mod_root)
    actions = []

    for rel in REQUIRED_RELATIVE_DIRS:
        target = mod / rel
        if not target.exists():
            target.mkdir(parents=True, exist_ok=True)
            actions.append(f"Created folder: {rel}")

    # .mod descriptor -- only write one if none exists at all, so we never
    # clobber a real existing mod's metadata.
    existing_mod_files = list(mod.parent.glob(f"{mod.name}.mod")) if mod.parent.exists() else []
    descriptor_path = mod.parent / f"{mod.name}.mod"
    if not descriptor_path.exists():
        try:
            guard_path(descriptor_path)
            descriptor_path.write_text(
                DESCRIPTOR_TEMPLATE.format(mod_name=mod_name, mod_folder_name=mod.name),
                encoding="utf-8",
            )
            actions.append(f"Created descriptor: {descriptor_path.name}")
        except OSError:
            # Non-fatal -- mod root might be nested oddly; skip silently,
            # folder scaffolding is the important part.
            pass

    return actions
