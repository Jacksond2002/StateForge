"""
mod_guard.py

HARD LOCK: StateForge must NEVER write into the Hearts of Iron IV game
installation. It may only ever create or edit files inside the selected MOD
folder (the copy-on-write model: copy a vanilla file into the mod, then edit
the copy). The game folder is strictly read-only ground truth.

Why this module exists (and why it is a runtime guard, not just a rule):
    A documented "don't touch the game folder" convention is only as strong as
    the next code path that forgets it. This module makes the rule physically
    unbypassable: every StateForge function that writes, copies, moves, or
    deletes a file routes its destination through ``guard_path()`` before
    touching the disk. If the resolved destination lands anywhere inside a
    registered game-install root (and is not inside the mod folder), the guard
    raises :class:`ProtectedGameFileError` and the operation never happens.

    The path is fully resolved (``..`` traversal collapsed, symlinks followed)
    and case-normalised before comparison, so the lock cannot be defeated by a
    relative path, a sneaky join, a symlink, or Windows case differences.

Design rule enforced:
    BLOCK a write if the target is inside a registered GAME root
    AND not inside a registered MOD root.
    (The mod-root exception only matters for the unusual setup where a user
    keeps their mod folder *inside* the game's ``mod/`` directory; writing the
    mod there is still fine -- writing core game content never is.)

This module imports nothing from the rest of StateForge, so it can be used
from any writer without risk of a circular import.
"""

from __future__ import annotations

import os
from pathlib import Path
from threading import RLock

__all__ = [
    "ProtectedGameFileError",
    "register_game_root",
    "register_mod_root",
    "guard_path",
    "is_protected_game_path",
    "registered_game_roots",
    "registered_mod_roots",
]


class ProtectedGameFileError(PermissionError):
    """Raised when StateForge attempts to write inside the HOI4 game folder.

    Subclasses PermissionError so existing ``except OSError`` handlers still
    catch it, but it is a distinct type so callers can recognise the hard lock.
    """


_lock = RLock()
_game_roots: set[str] = set()
_mod_roots: set[str] = set()


def _norm(path) -> str:
    """Fully resolve and case-normalise a path for safe prefix comparison.

    resolve() collapses ``..`` segments and follows symlinks; on a missing
    path it still resolves the existing prefix and appends the remainder.
    os.path.normcase lowercases and unifies separators on Windows.
    """
    try:
        resolved = Path(path).resolve()
    except Exception:
        resolved = Path(os.path.abspath(str(path)))
    return os.path.normcase(str(resolved))


def _is_within(target_norm: str, root_norm: str) -> bool:
    if not root_norm:
        return False
    return target_norm == root_norm or target_norm.startswith(root_norm + os.sep)


def register_game_root(path) -> None:
    """Register a HOI4 game-install root as read-only / protected.

    Safe to call repeatedly and with placeholder/empty values (ignored).
    """
    if not path:
        return
    s = str(path).strip()
    if not s or s.lower().startswith("no hoi4") or s.lower().startswith("no game"):
        return
    with _lock:
        _game_roots.add(_norm(s))


def register_mod_root(path) -> None:
    """Register the active mod folder as a permitted write root."""
    if not path:
        return
    s = str(path).strip()
    if not s or s.lower().startswith("no mod"):
        return
    with _lock:
        _mod_roots.add(_norm(s))


def registered_game_roots() -> list[str]:
    with _lock:
        return sorted(_game_roots)


def registered_mod_roots() -> list[str]:
    with _lock:
        return sorted(_mod_roots)


def is_protected_game_path(path) -> bool:
    """Return True if *path* resolves inside a protected game root and is not
    inside a registered mod root. Does not raise -- use for read-only checks."""
    target = _norm(path)
    with _lock:
        game_roots = list(_game_roots)
        mod_roots = list(_mod_roots)
    if not any(_is_within(target, g) for g in game_roots):
        return False
    # Inside a game root: only allowed if it is also inside the mod folder.
    if any(_is_within(target, m) for m in mod_roots):
        return False
    return True


def guard_path(path):
    """The single chokepoint every StateForge writer calls before touching the
    filesystem. Returns *path* unchanged when the write is permitted; raises
    :class:`ProtectedGameFileError` when the target is a core game file.
    """
    if is_protected_game_path(path):
        roots = registered_game_roots()
        raise ProtectedGameFileError(
            "BLOCKED: StateForge is hard-locked from writing inside the HOI4 game folder.\n"
            f"  Refused target : {path}\n"
            f"  Protected root : {roots[0] if roots else '(game folder)'}\n"
            "StateForge only ever edits copies inside your mod folder. "
            "This write was refused to protect your core game files."
        )
    return path
