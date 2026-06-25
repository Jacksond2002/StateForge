"""
country_colors.py

Resolves a HOI4 country tag (e.g. "FRA", "GER", "POL") to its REAL in-game
map color, so StateForge can color each state by its actual owner's
national color instead of just a generic terrain-category color.

HOI4 stores country colors in three possible places, with this priority
(highest wins):

    1. common/countries/colors.txt
       Keyed DIRECTLY by tag:
           FRA = { color = rgb { 32 76 184 } color_ui = rgb { ... } }
       This file, if present, overrides everything else for that tag.

    2. common/countries/<Name>.txt, looked up via common/country_tags/*.txt
       country_tags files map TAG -> "countries/<Name>.txt":
           FRA = "countries/France.txt"
       That file then has its own color block:
           color = { 32 76 184 }       (bare RGB)
           color = rgb { 32 76 184 }   (explicit rgb model)
           color = hsv { 0.6 0.8 0.7 } (explicit hsv model -- converted)

    3. Fallback: if nothing is found for a tag (e.g. a brand new custom
       tag with no color defined yet, or a malformed/missing file), the
       caller falls back to the existing category-based placeholder color
       (see map_data.CATEGORY_COLORS) so the map never shows a blank/black
       state.

Both GAME and MOD folders are scanned, with the MOD'S definitions taking
priority -- exactly the same override philosophy as state files, since a
mod can add new country tags or recolor existing ones via its own
common/countries/colors.txt or common/country_tags files.

Note: HOI4 applies a saturation x0.6 / value x0.8 adjustment to the raw
color before it appears on the in-game map (per the HOI4 wiki). This
module deliberately does NOT replicate that shader-level darkening --
it shows the raw defined color, which is close enough for an editor
preview and avoids adding HSV round-trip error for a cosmetic detail.
"""

from __future__ import annotations
import datetime
import re
from pathlib import Path

from state_parser import tokenize, _Parser, Block, ListValue, ParseError
from mod_guard import guard_path


COUNTRY_TAGS_REL = "common/country_tags"
COUNTRIES_REL = "common/countries"
COLORS_TXT_REL = "common/countries/colors.txt"

# Used only if a tag has genuinely no color data anywhere -- callers should
# prefer their own category-based fallback, but this guarantees
# resolve_country_color() never returns None for a request.
UNKNOWN_TAG_COLOR = "#5e6b73"


def repair_stateforge_partial_colors(mod_root: str | Path) -> Path | None:
    """Remove old StateForge-generated partial colors.txt overrides.

    HOI4 treats common/countries/colors.txt as a whole-file override. Older
    StateForge builds wrote a tiny file containing only newly-created tags,
    which caused vanilla countries to lose their normal colors in-game.
    """
    mod_root = Path(mod_root)
    path = mod_root / COLORS_TXT_REL
    if not path.exists():
        return None
    try:
        text = path.read_text(encoding="utf-8-sig", errors="ignore")
    except OSError:
        return None
    if "# StateForge generated country colors" not in text:
        return None

    backup_dir = mod_root / ".stateforge_backups" / "color_repair"
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    backup_path = backup_dir / f"colors.{stamp}.txt"
    guard_path(backup_path)
    guard_path(path)  # hard-lock: only ever delete a colors override inside the mod
    backup_path.write_text(text, encoding="utf-8")
    path.unlink()
    return backup_path


def _rgb_to_hex(r, g, b) -> str:
    r = max(0, min(255, int(r)))
    g = max(0, min(255, int(g)))
    b = max(0, min(255, int(b)))
    return f"#{r:02x}{g:02x}{b:02x}"


def _hsv_to_hex(h: float, s: float, v: float) -> str:
    """HOI4 hsv color blocks use h in [0,1] (fraction of 360 degrees), and
    s/v that can exceed 1.0 (see wiki note on saturation/value modifiers).
    We clamp post-conversion since this is just for a UI preview swatch.
    """
    import colorsys
    s_clamped = max(0.0, min(1.0, s))
    v_clamped = max(0.0, min(1.0, v))
    r, g, b = colorsys.hsv_to_rgb(h % 1.0, s_clamped, v_clamped)
    return _rgb_to_hex(r * 255, g * 255, b * 255)


def _extract_color_from_block(value):
    """Given the value bound to a `color` key (could be a bare ListValue
    of 3 numbers, or a Block wrapping rgb{...}/hsv{...}), return a hex
    color string, or None if it doesn't look like a usable color.
    """
    if isinstance(value, ListValue) and len(value) >= 3:
        try:
            return _rgb_to_hex(value[0], value[1], value[2])
        except (TypeError, ValueError):
            return None

    if isinstance(value, Block):
        # Pattern: color = rgb { 32 76 184 }  -> parses as a Block whose
        # single pair is ("rgb", ListValue([32,76,184])), because "rgb" is
        # a bareword immediately followed by a brace in our tokenizer.
        for key, inner in value.pairs:
            if key == "rgb" and isinstance(inner, ListValue) and len(inner) >= 3:
                try:
                    return _rgb_to_hex(inner[0], inner[1], inner[2])
                except (TypeError, ValueError):
                    return None
            if key == "hsv" and isinstance(inner, ListValue) and len(inner) >= 3:
                try:
                    return _hsv_to_hex(float(inner[0]), float(inner[1]), float(inner[2]))
                except (TypeError, ValueError):
                    return None

    return None


def _parse_colors_txt(path: Path) -> dict[str, str]:
    """colors.txt format:
        TAG = { color = rgb { r g b }  color_ui = rgb { r g b } }
    Returns {TAG: hex_color}, using `color` (not `color_ui`, which is for
    UI elements like the flag border, not the map fill).
    """
    result: dict[str, str] = {}
    try:
        text = path.read_text(encoding="utf-8-sig")
    except OSError:
        return result

    try:
        tokens = tokenize(text)
        root = _Parser(tokens).parse_root()
    except Exception:  # noqa: BLE001 -- a malformed colors.txt shouldn't break the app
        return result

    for tag, value in root.pairs:
        if not isinstance(value, Block):
            continue
        color_value = value.get("color")
        if color_value is None:
            continue
        hex_color = _extract_color_from_block(color_value)
        if hex_color:
            result[tag.upper()] = hex_color

    return result


def _parse_country_tags_file(path: Path) -> dict[str, str]:
    """common/country_tags/*.txt format: TAG = "countries/Name.txt"
    Returns {TAG: "countries/Name.txt"} (the raw relative-to-common path
    string, unquoted).
    """
    result: dict[str, str] = {}
    try:
        text = path.read_text(encoding="utf-8-sig")
    except OSError:
        return result

    # Simple line-based regex is sufficient here -- this file format is
    # consistently flat key = "quoted/path" pairs, occasionally with a
    # `dynamic_tags = yes` marker line we don't care about.
    pattern = re.compile(r'^\s*([A-Za-z0-9_]{2,4})\s*=\s*"([^"]+)"', re.MULTILINE)
    for match in pattern.finditer(text):
        tag, rel_path = match.group(1), match.group(2)
        result[tag.upper()] = rel_path

    return result


def _parse_country_file_color(path: Path):
    """A single common/countries/<Name>.txt file -- extract just the
    top-level `color = ...` entry if present.
    """
    try:
        text = path.read_text(encoding="utf-8-sig")
    except OSError:
        return None

    try:
        tokens = tokenize(text)
        root = _Parser(tokens).parse_root()
    except Exception:  # noqa: BLE001
        return None

    color_value = root.get("color")
    if color_value is None:
        return None
    return _extract_color_from_block(color_value)


class CountryColorResolver:
    """Builds and caches the tag -> hex color map for a game+mod pair.

    Build once per editor session (it's cheap -- a handful of small text
    files, nothing like the provinces.bmp scan) and reuse via
    resolve(tag) for every state on the map.
    """

    def __init__(self, game_root: str, mod_root: str):
        self.game_root = Path(game_root)
        self.mod_root = Path(mod_root)
        self._tag_color_cache: dict[str, str] = {}
        self._built = False

    def _build(self):
        if self._built:
            return
        self._built = True

        # --- Step 1: direct tag -> color from colors.txt (mod overrides game) ---
        direct_colors: dict[str, str] = {}
        game_colors_path = self.game_root / COLORS_TXT_REL
        mod_colors_path = self.mod_root / COLORS_TXT_REL
        if game_colors_path.exists():
            direct_colors.update(_parse_colors_txt(game_colors_path))
        if mod_colors_path.exists():
            direct_colors.update(_parse_colors_txt(mod_colors_path))  # mod wins

        # --- Step 2: tag -> "countries/Name.txt" from country_tags files ---
        tag_to_relpath: dict[str, str] = {}
        for root in (self.game_root, self.mod_root):  # mod second so it wins
            tags_dir = root / COUNTRY_TAGS_REL
            if not tags_dir.exists():
                continue
            try:
                for p in tags_dir.glob("*.txt"):
                    tag_to_relpath.update(_parse_country_tags_file(p))
            except OSError:
                continue

        # --- Step 3: resolve each tag's per-country file color, if it
        # doesn't already have a direct colors.txt entry ---
        resolved: dict[str, str] = dict(direct_colors)
        for tag, rel_path in tag_to_relpath.items():
            if tag in resolved:
                continue  # colors.txt already wins for this tag

            # rel_path looks like "countries/France.txt" -- relative to
            # common/, so join under common/.
            candidate_mod = self.mod_root / "common" / rel_path
            candidate_game = self.game_root / "common" / rel_path

            color = None
            if candidate_mod.exists():
                color = _parse_country_file_color(candidate_mod)
            if color is None and candidate_game.exists():
                color = _parse_country_file_color(candidate_game)

            if color:
                resolved[tag] = color

        self._tag_color_cache = resolved

    def resolve(self, tag: str, fallback: str | None = None) -> str:
        """Returns a hex color string for the given tag. If the tag has no
        known color, returns `fallback` if given, else a neutral gray.
        """
        self._build()
        if not tag:
            return fallback or UNKNOWN_TAG_COLOR
        return self._tag_color_cache.get(tag.strip().upper(), fallback or UNKNOWN_TAG_COLOR)

    def has_color(self, tag: str) -> bool:
        self._build()
        return tag.strip().upper() in self._tag_color_cache

    def all_known_tags(self) -> list[str]:
        self._build()
        return sorted(self._tag_color_cache.keys())
