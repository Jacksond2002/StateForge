"""
flag_writer.py

Dependency-free generator for HOI4 country flag TGAs.

Why this module exists:
    HOI4 hard-crashes (EXCEPTION_ACCESS_VIOLATION inside the flag texture
    atlas / file subsystem) the moment a *defined* country tag has no flag.
    The crash is not graceful: the game logs

        flagtextureatlas.cpp:510  Error loading flag for country EXX ... File not found

    and then dies with an access violation while building the atlas. Every
    country StateForge creates must therefore ship a flag at all three sizes
    HOI4 looks for:

        gfx/flags/<TAG>.tga          82 x 52   (base flag, also the fallback)
        gfx/flags/medium/<TAG>.tga   41 x 26
        gfx/flags/small/<TAG>.tga    10 x 7

    This module writes a simple, valid, uncompressed 32-bit TGA placeholder
    using only the standard library, so flag creation NEVER depends on Pillow
    being installed (an editor that fails to make a flag would re-introduce the
    exact crash this guards against). The placeholder uses the country's own
    map colour so it is visually distinct and clearly a stand-in the user can
    replace with a real flag later via the focus-tree editor's flag importer.

The TGA written here is byte-compatible with what HOI4 already loads for
StateForge's other flags: image type 2 (uncompressed true-colour), 32 bpp,
BGRA pixel order, bottom-left origin (descriptor 0x08). It is also readable by
Pillow, so the patch checker's image-dimension and readability passes accept
it without complaint.
"""

from __future__ import annotations

import struct
from pathlib import Path

from mod_guard import guard_path

# The three flag sizes HOI4 requires for every country tag. The empty-string
# key is the base gfx/flags/<TAG>.tga; the others are the sized subfolders.
FLAG_SIZES: dict[str, tuple[int, int]] = {
    "": (82, 52),
    "medium": (41, 26),
    "small": (10, 7),
}

# Extensions HOI4 will accept for a flag, in the order it prefers them.
FLAG_EXTENSIONS: tuple[str, ...] = (".tga", ".dds", ".png")

# Neutral fallback colour (a muted steel grey) used when no country colour is
# known. Never leave a flag un-generated just because a colour was unavailable.
DEFAULT_FLAG_RGB: tuple[int, int, int] = (96, 100, 108)


def _clamp(value: float) -> int:
    return 0 if value < 0 else 255 if value > 255 else int(value)


def _stripe_colour(rgb: tuple[int, int, int]) -> tuple[int, int, int]:
    """Pick a contrasting band colour so the placeholder reads as an intentional
    two-tone flag rather than a flat block (which is easy to mistake for a
    rendering error). Lighten dark colours, darken light ones."""
    r, g, b = rgb
    luminance = 0.299 * r + 0.587 * g + 0.114 * b
    delta = 78 if luminance < 128 else -78
    return (_clamp(r + delta), _clamp(g + delta), _clamp(b + delta))


def _placeholder_rows(width: int, height: int, rgb: tuple[int, int, int]) -> list[tuple[int, int, int]]:
    """Build top-to-bottom pixel rows for a centred horizontal-band placeholder.

    The band sits in the vertical middle third, so the design is vertically
    symmetric and looks identical regardless of TGA row order.
    """
    r, g, b = rgb
    stripe = _stripe_colour(rgb)
    band_lo = height // 3
    band_hi = height - band_lo
    pixels: list[tuple[int, int, int]] = []
    for y in range(height):
        colour = stripe if band_lo <= y < band_hi else (r, g, b)
        pixels.extend(colour for _ in range(width))
    return pixels


def write_flag_tga(path: Path, width: int, height: int, rgb: tuple[int, int, int]) -> Path:
    """Write a single uncompressed 32-bit BGRA TGA placeholder flag to *path*."""
    if width <= 0 or height <= 0:
        raise ValueError(f"Invalid flag size {width}x{height} for {path}.")
    guard_path(path)  # hard-lock: never write a flag into the game folder
    rows = _placeholder_rows(width, height, rgb)
    # 18-byte TGA header: uncompressed true-colour, 32 bpp, bottom-left origin
    # (descriptor 0x08 = 8 alpha bits, matching the other StateForge flags).
    header = struct.pack(
        "<BBBHHBHHHHBB",
        0,        # ID length
        0,        # colour-map type (none)
        2,        # image type: uncompressed true-colour
        0,        # colour-map first entry
        0,        # colour-map length
        0,        # colour-map entry size
        0,        # x origin
        0,        # y origin
        width,
        height,
        32,       # bits per pixel
        0x08,     # image descriptor: bottom-left origin, 8 alpha bits
    )
    body = bytearray()
    # Bottom-left origin => emit rows bottom-to-top, pixels as BGRA.
    for y in range(height - 1, -1, -1):
        base = y * width
        for x in range(width):
            r, g, b = rows[base + x]
            body += bytes((b, g, r, 255))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(header + bytes(body))
    return path


def country_flag_paths(mod_root: Path, tag: str) -> dict[str, Path]:
    """Return the canonical .tga flag path for each required size."""
    tag = tag.upper()
    out: dict[str, Path] = {}
    for sub in FLAG_SIZES:
        if sub:
            out[sub] = mod_root / "gfx" / "flags" / sub / f"{tag}.tga"
        else:
            out[sub] = mod_root / "gfx" / "flags" / f"{tag}.tga"
    return out


def has_base_flag(root: Path, tag: str) -> bool:
    """True if *root* already provides a base flag (any accepted extension) for
    *tag*. HOI4 falls back to the base gfx/flags/<TAG>.* for every ideology, so
    the presence of the base flag is what prevents the missing-flag crash."""
    tag = tag.upper()
    flags_dir = root / "gfx" / "flags"
    return any((flags_dir / f"{tag}{ext}").exists() for ext in FLAG_EXTENSIONS)


def ensure_country_flag(
    mod_root: Path,
    tag: str,
    rgb: tuple[int, int, int] | None = None,
    *,
    overwrite: bool = False,
) -> list[Path]:
    """Guarantee that *tag* has a flag at all three required sizes inside
    *mod_root*. Missing sizes are filled with a generated placeholder; existing
    files are left untouched unless *overwrite* is set.

    Returns the list of flag files actually written (empty if nothing was
    missing). This is the single call every country-creation path should make
    so no StateForge country can ever ship flagless.
    """
    mod_root = Path(mod_root)
    tag = tag.upper()
    colour = rgb or DEFAULT_FLAG_RGB
    written: list[Path] = []
    for sub, (w, h) in FLAG_SIZES.items():
        out = country_flag_paths(mod_root, tag)[sub]
        if out.exists() and not overwrite:
            continue
        write_flag_tga(out, w, h, colour)
        written.append(out)
    return written
