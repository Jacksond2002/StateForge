"""Shared HOI4 GFX sprite indexing helpers for StateForge.

The game exposes most UI art through interface/*.gfx sprite definitions.
Editors should not show every sprite everywhere: focuses need focus sprites
with matching shine sprites, events need event picture sprites, and national
spirits need idea sprites. This module scans the installed game and current
mod once, then hands each editor a category-safe picker list.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

try:
    from PIL import Image, ImageTk
except Exception:
    Image = None
    ImageTk = None


@dataclass(frozen=True)
class GfxSprite:
    name: str
    texture: Path | None
    source_root: Path
    gfx_file: Path


_SPRITE_CACHE: dict[tuple[str, str], dict[str, GfxSprite]] = {}
_CATEGORY_CACHE: dict[tuple[str, str, str], tuple[list[str], dict[str, Path]]] = {}

FOCUS_FALLBACK = "GFX_goal_generic_construct_civilian"
IDEA_FALLBACK = "GFX_idea_generic_political_advisor_europe_1"
EVENT_FALLBACK = "GFX_report_event_001"


def root_key(game_root: Path, mod_root: Path) -> tuple[str, str]:
    return (
        str(game_root.resolve()) if game_root.exists() else str(game_root),
        str(mod_root.resolve()) if mod_root.exists() else str(mod_root),
    )


def normalise_gfx_name(value: str, fallback: str = "") -> str:
    value = (value or "").strip().strip('"')
    return re.sub(r"[^A-Za-z0-9_.:\-]", "_", value) or fallback


def normalise_focus_icon(value: str) -> str:
    name = normalise_gfx_name(value, FOCUS_FALLBACK)
    if name.endswith("_shine"):
        name = name[: -len("_shine")]
    return name or FOCUS_FALLBACK


def normalise_texture_path(root: Path, raw: str) -> Path:
    value = (raw or "").strip().strip('"').replace("\\", "/").lstrip("/")
    return root / value


def _read_text(path: Path) -> str:
    for enc in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
        try:
            return path.read_text(encoding=enc)
        except UnicodeDecodeError:
            continue
        except OSError:
            return ""
    return ""


def _matching_brace_block(text: str, start_brace_index: int) -> tuple[str, int]:
    depth = 0
    in_string = False
    escape = False
    for idx in range(start_brace_index, len(text)):
        ch = text[idx]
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
                return text[start_brace_index + 1:idx], idx
    return "", start_brace_index


def _scan_sprite_blocks(text: str) -> list[str]:
    pattern = re.compile(
        r"\b(?:spriteType|corneredTileSpriteType|maskedShieldType|frameAnimatedSpriteType)\s*=\s*\{",
        re.IGNORECASE,
    )
    blocks: list[str] = []
    pos = 0
    while True:
        match = pattern.search(text, pos)
        if not match:
            return blocks
        brace = text.find("{", match.start())
        if brace == -1:
            return blocks
        block, end = _matching_brace_block(text, brace)
        pos = max(end + 1, match.end())
        if block:
            blocks.append(block)


def scan_gfx_sprites(
    game_root: Path,
    mod_root: Path,
    progress: Callable[[str, float | None], None] | None = None,
) -> dict[str, GfxSprite]:
    key = root_key(game_root, mod_root)
    if key in _SPRITE_CACHE:
        if progress:
            progress("Using cached GFX sprite index...", 0.9)
        return _SPRITE_CACHE[key]

    files: list[tuple[Path, Path]] = []
    for root in (game_root, mod_root):
        interface = root / "interface"
        if not interface.exists():
            continue
        try:
            files.extend((root, p) for p in sorted(interface.glob("*.gfx")))
        except OSError:
            continue

    name_re = re.compile(r'\bname\s*=\s*"([^"]+)"')
    tex_re = re.compile(r'\btexturefile\s*=\s*"([^"]+)"', re.IGNORECASE)
    sprites: dict[str, GfxSprite] = {}
    total = max(1, len(files))
    for idx, (root, path) in enumerate(files, start=1):
        if progress and (idx == 1 or idx % 12 == 0 or idx == total):
            progress(f"Scanning GFX sprites... {idx}/{total} ({path.name})", min(0.88, idx / total * 0.88))
        text = _read_text(path)
        if not text:
            continue
        for block in _scan_sprite_blocks(text):
            name_m = name_re.search(block)
            if not name_m:
                continue
            name = normalise_gfx_name(name_m.group(1))
            if not name.startswith("GFX_"):
                continue
            tex_path: Path | None = None
            tex_m = tex_re.search(block)
            if tex_m:
                candidate = normalise_texture_path(root, tex_m.group(1))
                if candidate.exists():
                    tex_path = candidate
            # Later roots are the mod folder, which should override game sprites.
            sprites[name] = GfxSprite(name=name, texture=tex_path, source_root=root, gfx_file=path)

    _SPRITE_CACHE[key] = sprites
    if progress:
        progress(f"Indexed {len(sprites)} GFX sprites.", 0.9)
    return sprites


def _paths_for(names: list[str], sprites: dict[str, GfxSprite]) -> dict[str, Path]:
    paths: dict[str, Path] = {}
    for name in names:
        sprite = sprites.get(name)
        if sprite and sprite.texture:
            paths[name] = sprite.texture
    return paths


def is_focus_icon_name(name: str, all_names: set[str]) -> bool:
    base = normalise_focus_icon(name)
    if base != name:
        return False
    if not base.startswith(("GFX_goal_", "GFX_focus_")):
        return False
    return f"{base}_shine" in all_names


def scan_focus_icon_assets(
    game_root: Path,
    mod_root: Path,
    progress: Callable[[str, float | None], None] | None = None,
) -> tuple[list[str], dict[str, Path]]:
    key = (*root_key(game_root, mod_root), "focus")
    if key in _CATEGORY_CACHE:
        if progress:
            progress("Using cached focus icon index...", 0.9)
        return _CATEGORY_CACHE[key]
    sprites = scan_gfx_sprites(game_root, mod_root, progress)
    all_names = set(sprites)
    names = sorted(name for name in sprites if is_focus_icon_name(name, all_names))
    if not names:
        names = [FOCUS_FALLBACK]
    result = (names, _paths_for(names, sprites))
    _CATEGORY_CACHE[key] = result
    return result


def is_idea_icon_name(name: str) -> bool:
    return name.startswith("GFX_idea_") and not name.endswith("_shine")


def scan_idea_icon_assets(
    game_root: Path,
    mod_root: Path,
    progress: Callable[[str, float | None], None] | None = None,
) -> tuple[list[str], dict[str, Path]]:
    key = (*root_key(game_root, mod_root), "idea")
    if key in _CATEGORY_CACHE:
        if progress:
            progress("Using cached idea icon index...", 0.9)
        return _CATEGORY_CACHE[key]
    sprites = scan_gfx_sprites(game_root, mod_root, progress)
    names = sorted(name for name in sprites if is_idea_icon_name(name))
    if not names:
        names = [IDEA_FALLBACK]
    result = (names, _paths_for(names, sprites))
    _CATEGORY_CACHE[key] = result
    return result


def is_event_picture_name(name: str, sprite: GfxSprite | None = None) -> bool:
    if not name.startswith("GFX_") or name.endswith("_shine"):
        return False
    lowered = name.lower()
    texture = str(sprite.texture).replace("\\", "/").lower() if sprite and sprite.texture else ""
    if "/gfx/event_pictures/" in texture or texture.endswith("/gfx/event_pictures"):
        return True
    return lowered.startswith(("gfx_report_event_", "gfx_news_event_", "gfx_event_"))


def scan_event_picture_assets(
    game_root: Path,
    mod_root: Path,
    progress: Callable[[str, float | None], None] | None = None,
) -> tuple[list[str], dict[str, Path]]:
    key = (*root_key(game_root, mod_root), "event")
    if key in _CATEGORY_CACHE:
        if progress:
            progress("Using cached event picture index...", 0.9)
        return _CATEGORY_CACHE[key]
    sprites = scan_gfx_sprites(game_root, mod_root, progress)
    names = sorted(name for name, sprite in sprites.items() if is_event_picture_name(name, sprite))
    if not names:
        names = [EVENT_FALLBACK]
    result = (names, _paths_for(names, sprites))
    _CATEGORY_CACHE[key] = result
    return result


def load_gfx_photo(sprite_name: str, sprite_paths: dict[str, Path], size: tuple[int, int]):
    if Image is None or ImageTk is None:
        return None
    name = normalise_gfx_name(sprite_name)
    path = sprite_paths.get(name)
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
        return None


def clear_gfx_caches():
    _SPRITE_CACHE.clear()
    _CATEGORY_CACHE.clear()
