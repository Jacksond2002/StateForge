"""
geo_map_builder.py

Builds a REAL geographic map of HOI4 states from the actual game files,
instead of the simplified placeholder grid in map_data.py.

Pipeline:
    1. Parse map/definition.csv -> {province_id: (r, g, b)} and the
       reverse {(r, g, b): province_id}.
    2. Load map/provinces.bmp as a numpy array (via Pillow). Every pixel's
       RGB color identifies which province it belongs to.
    3. For every state file (game folder, with mod overrides preferred),
       read its provinces={ } list -- this tells us which province IDs
       belong to that state.
    4. Build a boolean pixel mask per state: every pixel whose color maps
       to one of that state's province IDs.
    5. Run cv2.findContours on each state's mask to get the actual border
       polygon(s) of that state's shape (a state can have multiple
       disconnected blobs -- islands, exclaves -- so we keep all contours).
    6. Store everything in a GeoMapData object: full-resolution contours
       (in original bitmap pixel space) plus a precomputed downscaled
       version for fast on-screen rendering. This whole result is cached
       to disk as a single .npz + .json pair next to the game folder, so
       the expensive bitmap scan (provinces.bmp can be 5000x2000+ px with
       thousands of unique colors) only ever runs ONCE per game install.

This module does the bulk of the actual work. It deliberately does NOT
import tkinter -- it's pure data processing so it can run on a background
thread while a loading screen spins in the main thread.
"""

from __future__ import annotations
import csv
import hashlib
import json
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import numpy as np
from PIL import Image
import cv2

from mod_writer import ModWriter
from state_parser import load_state_file, ParseError
from clausewitz_text import is_backup_file


MAP_PROVINCES_BMP_REL = "map/provinces.bmp"
MAP_DEFINITION_CSV_REL = "map/definition.csv"
STATE_HISTORY_REL = "history/states"

CACHE_DIR_NAME = ".stateforge_cache"
CACHE_VERSION = 1  # bump this if the cache format ever changes shape

# Render target width for the downscaled "fast preview" contours used for
# on-screen drawing. Full-resolution contours are kept too, for accurate
# click-to-state hit testing (we map click coords back up to full res).
PREVIEW_TARGET_WIDTH = 1600


ProgressCallback = Callable[[str, float], None]
"""Called as (message, fraction_0_to_1) throughout the build, so a loading
screen can show live status. fraction may be None for indeterminate steps.
"""


class GeoBuildError(Exception):
    pass


@dataclass
class StateGeo:
    """Geographic data for a single state: its border contours, in both
    full-resolution bitmap pixel coordinates and pre-scaled preview
    coordinates.
    """
    state_id: int
    relative_path: str
    # Each contour is a list of (x, y) tuples in FULL bitmap resolution.
    contours_full: list[list[tuple[int, int]]] = field(default_factory=list)
    # Same contours, pre-scaled to preview resolution for fast drawing.
    contours_preview: list[list[tuple[int, int]]] = field(default_factory=list)
    centroid_preview: tuple[float, float] = (0.0, 0.0)
    bbox_full: tuple[int, int, int, int] = (0, 0, 0, 0)  # x0,y0,x1,y1


@dataclass
class GeoMapData:
    bitmap_width: int
    bitmap_height: int
    preview_width: int
    preview_height: int
    preview_scale: float  # preview = full * scale
    states: dict[int, StateGeo]  # keyed by state_id
    state_id_by_relpath: dict[str, int]
    built_at: float

    def state_for_relpath(self, relative_path: str) -> StateGeo | None:
        sid = self.state_id_by_relpath.get(relative_path)
        if sid is None:
            return None
        return self.states.get(sid)


# ---------------------------------------------------------------------------
# Cache key / paths
# ---------------------------------------------------------------------------

def _cache_dir_for(game_root: Path) -> Path:
    """Per-user cache location, keyed by the game install path.

    The geo cache is StateForge's own derived data, NOT game content, so it
    must live OUTSIDE the game install -- StateForge never writes a single
    byte into the HOI4 folder (see mod_guard). We key the folder by a hash of
    the resolved game path so multiple installs never collide, and still get a
    single shared cache per install across all mods.
    """
    base = os.environ.get("LOCALAPPDATA") or os.environ.get("XDG_CACHE_HOME")
    root = Path(base) if base else (Path.home() / ".cache")
    try:
        key = hashlib.sha1(str(game_root.resolve()).encode("utf-8")).hexdigest()[:16]
    except Exception:
        key = hashlib.sha1(str(game_root).encode("utf-8")).hexdigest()[:16]
    return root / "StateForge" / CACHE_DIR_NAME / key


def _cache_paths(game_root: Path, mod_root: Path) -> tuple[Path, Path]:
    """Cache is keyed off the game install (the bitmap never changes) --
    mod overrides only change OWNERSHIP, never the underlying geography,
    so a single cache per game folder is reused across every mod.
    """
    cache_dir = _cache_dir_for(game_root)
    npz_path = cache_dir / "geo_cache.npz"
    meta_path = cache_dir / "geo_cache_meta.json"
    return npz_path, meta_path


def _bitmap_fingerprint(bmp_path: Path) -> str:
    """Cheap fingerprint (size + mtime + first/last KB hash) so we can
    detect if provinces.bmp changed (e.g. a total conversion mod swaps the
    map) without hashing the entire multi-MB file every launch.
    """
    stat = bmp_path.stat()
    hasher = hashlib.sha1()
    hasher.update(str(stat.st_size).encode())
    hasher.update(str(int(stat.st_mtime)).encode())
    with open(bmp_path, "rb") as f:
        hasher.update(f.read(65536))
        f.seek(max(0, stat.st_size - 65536))
        hasher.update(f.read(65536))
    return hasher.hexdigest()


def load_cached_geo(game_root: str, mod_root: str) -> GeoMapData | None:
    """Try to load a previously built geo cache. Returns None if no valid
    cache exists (caller should then call build_geo_map_data).
    """
    game_path = Path(game_root)
    npz_path, meta_path = _cache_paths(game_path, Path(mod_root))

    if not npz_path.exists() or not meta_path.exists():
        return None

    try:
        with open(meta_path, "r", encoding="utf-8") as f:
            meta = json.load(f)
    except (OSError, json.JSONDecodeError):
        return None

    if meta.get("cache_version") != CACHE_VERSION:
        return None

    bmp_path = game_path / MAP_PROVINCES_BMP_REL
    if not bmp_path.exists():
        return None

    try:
        current_fingerprint = _bitmap_fingerprint(bmp_path)
    except OSError:
        return None

    if meta.get("bitmap_fingerprint") != current_fingerprint:
        return None  # bitmap changed since cache was built -- stale

    try:
        npz = np.load(npz_path, allow_pickle=False)
    except (OSError, ValueError):
        return None

    try:
        return _deserialize_geo(meta, npz)
    except (KeyError, ValueError, IndexError):
        return None


def _deserialize_geo(meta: dict, npz) -> GeoMapData:
    states: dict[int, StateGeo] = {}
    for state_meta in meta["states"]:
        sid = state_meta["state_id"]

        contours_full = []
        for i in range(state_meta["contour_count"]):
            key = f"s{sid}_full_{i}"
            arr = npz[key]
            contours_full.append([tuple(pt) for pt in arr.tolist()])

        contours_preview = []
        for i in range(state_meta["contour_count"]):
            key = f"s{sid}_prev_{i}"
            arr = npz[key]
            contours_preview.append([tuple(pt) for pt in arr.tolist()])

        states[sid] = StateGeo(
            state_id=sid,
            relative_path=state_meta["relative_path"],
            contours_full=contours_full,
            contours_preview=contours_preview,
            centroid_preview=tuple(state_meta["centroid_preview"]),
            bbox_full=tuple(state_meta["bbox_full"]),
        )

    return GeoMapData(
        bitmap_width=meta["bitmap_width"],
        bitmap_height=meta["bitmap_height"],
        preview_width=meta["preview_width"],
        preview_height=meta["preview_height"],
        preview_scale=meta["preview_scale"],
        states=states,
        state_id_by_relpath={s["relative_path"]: s["state_id"] for s in meta["states"]},
        built_at=meta["built_at"],
    )


def _save_geo_cache(game_root: Path, geo: GeoMapData, bitmap_fingerprint: str):
    cache_dir = _cache_dir_for(game_root)
    cache_dir.mkdir(parents=True, exist_ok=True)
    npz_path, meta_path = _cache_paths(game_root, game_root)  # mod_root unused in keying

    arrays = {}
    states_meta = []
    for sid, geo_state in geo.states.items():
        for i, contour in enumerate(geo_state.contours_full):
            arrays[f"s{sid}_full_{i}"] = np.array(contour, dtype=np.int32)
        for i, contour in enumerate(geo_state.contours_preview):
            arrays[f"s{sid}_prev_{i}"] = np.array(contour, dtype=np.int32)

        states_meta.append({
            "state_id": sid,
            "relative_path": geo_state.relative_path,
            "contour_count": len(geo_state.contours_full),
            "centroid_preview": list(geo_state.centroid_preview),
            "bbox_full": list(geo_state.bbox_full),
        })

    np.savez_compressed(npz_path, **arrays)

    meta = {
        "cache_version": CACHE_VERSION,
        "bitmap_fingerprint": bitmap_fingerprint,
        "bitmap_width": geo.bitmap_width,
        "bitmap_height": geo.bitmap_height,
        "preview_width": geo.preview_width,
        "preview_height": geo.preview_height,
        "preview_scale": geo.preview_scale,
        "built_at": geo.built_at,
        "states": states_meta,
    }
    with open(meta_path, "w", encoding="utf-8") as f:
        json.dump(meta, f)


# ---------------------------------------------------------------------------
# The actual build
# ---------------------------------------------------------------------------

def _parse_definition_csv(path: Path) -> dict[tuple[int, int, int], int]:
    """definition.csv format: province_id;r;g;b;type;coastal;terrain;continent
    Returns {(r,g,b): province_id}.
    """
    color_to_province: dict[tuple[int, int, int], int] = {}
    with open(path, "r", encoding="utf-8", errors="ignore") as f:
        reader = csv.reader(f, delimiter=";")
        for row in reader:
            if not row or len(row) < 4:
                continue
            try:
                province_id = int(row[0])
                r, g, b = int(row[1]), int(row[2]), int(row[3])
            except (ValueError, IndexError):
                continue
            color_to_province[(r, g, b)] = province_id
    return color_to_province


def _discover_state_files_for_geo(mw: ModWriter) -> dict[str, Path]:
    """Same override-preferring discovery as map_data.py, but returns just
    {relative_path: active_path} since that's all this module needs.

    Filters out StateForge's own `.stateforge_backup_*` files defensively:
    nothing currently calls _backup_file() on files inside history/states,
    but state files ARE plain *.txt files in a folder this scans by
    extension alone, so a stray backup copy here would otherwise be
    treated as a real, separate state.
    """
    found: dict[str, Path] = {}
    game_dir = mw.game_root / STATE_HISTORY_REL
    mod_dir = mw.mod_root / STATE_HISTORY_REL

    if game_dir.exists():
        for p in game_dir.glob("*.txt"):
            if is_backup_file(p):
                continue
            found[f"{STATE_HISTORY_REL}/{p.name}"] = p
    if mod_dir.exists():
        for p in mod_dir.glob("*.txt"):
            if is_backup_file(p):
                continue
            found[f"{STATE_HISTORY_REL}/{p.name}"] = p  # mod wins

    return found


def build_geo_map_data(mw: ModWriter, progress: ProgressCallback | None = None) -> GeoMapData:
    """Full pipeline: bitmap -> province colors -> per-state masks ->
    contours -> GeoMapData. Caches the result to disk afterward.

    Raises GeoBuildError with a human-readable message if the game folder
    doesn't have the needed map files at all (caller should fall back to
    the simplified grid map in that case).
    """
    def report(msg: str, frac: float | None = None):
        if progress:
            progress(msg, frac)

    game_root = mw.game_root
    bmp_path = game_root / MAP_PROVINCES_BMP_REL
    csv_path = game_root / MAP_DEFINITION_CSV_REL

    if not bmp_path.exists():
        raise GeoBuildError(f"provinces.bmp not found at {bmp_path}")
    if not csv_path.exists():
        raise GeoBuildError(f"definition.csv not found at {csv_path}")

    report("Reading province color definitions...", 0.02)
    color_to_province = _parse_definition_csv(csv_path)
    if not color_to_province:
        raise GeoBuildError("definition.csv contained no usable province color entries")

    report("Loading provinces.bmp (this is the big one)...", 0.08)
    try:
        img = Image.open(bmp_path).convert("RGB")
    except OSError as exc:
        raise GeoBuildError(f"Could not open provinces.bmp: {exc}") from exc

    width, height = img.size
    pixels = np.array(img)  # shape (height, width, 3)

    report("Indexing province colors across the bitmap...", 0.20)
    # Build a single int32 "color code" per pixel so we can match against
    # province colors with simple integer equality instead of slow
    # per-channel comparisons. code = r*65536 + g*256 + b
    codes = (pixels[:, :, 0].astype(np.int64) * 65536
             + pixels[:, :, 1].astype(np.int64) * 256
             + pixels[:, :, 2].astype(np.int64))

    province_code_to_id: dict[int, int] = {}
    for (r, g, b), pid in color_to_province.items():
        province_code_to_id[r * 65536 + g * 256 + b] = pid

    report("Discovering state files...", 0.25)
    state_files = _discover_state_files_for_geo(mw)
    if not state_files:
        raise GeoBuildError("No state files found in game or mod history/states/")

    # Build {province_id: state_relative_path} from every state's
    # provinces={ } list, so we know which mask each province pixel feeds.
    province_to_state: dict[int, str] = {}
    state_id_by_relpath: dict[str, int] = {}
    total_files = len(state_files)

    report(f"Reading {total_files} state files for province ownership...", 0.30)
    for index, (rel_path, path) in enumerate(state_files.items()):
        try:
            parsed = load_state_file(str(path))
        except (ParseError, OSError, UnicodeDecodeError):
            continue  # skip unparseable files for geo purposes; map_data.py
                      # already surfaces these as error tiles elsewhere

        sid = parsed.state_id
        if sid is None:
            continue
        state_id_by_relpath[rel_path] = sid
        for province_id in parsed.provinces:
            province_to_state[province_id] = rel_path

        if total_files > 0 and index % 50 == 0:
            frac = 0.30 + 0.10 * (index / total_files)
            report(f"Reading state files ({index}/{total_files})...", frac)

    if not province_to_state:
        raise GeoBuildError("State files contained no province assignments")

    report("Building per-state pixel masks and tracing borders...", 0.45)

    # Group province IDs by their owning state, so we build one mask per
    # state covering every province pixel that belongs to it.
    state_to_provinces: dict[str, list[int]] = {}
    for province_id, rel_path in province_to_state.items():
        state_to_provinces.setdefault(rel_path, []).append(province_id)

    # Invert color->province into province->color ONCE, so per-state mask
    # building below is O(provinces in that state) instead of O(all
    # provinces) -- matters a lot on a full vanilla map (~13k provinces,
    # ~700 states would otherwise mean millions of redundant comparisons).
    province_id_to_code: dict[int, int] = {pid: code for code, pid in province_code_to_id.items()}

    # Precompute scale for the preview/render resolution.
    preview_scale = min(1.0, PREVIEW_TARGET_WIDTH / width)
    preview_width = max(1, int(round(width * preview_scale)))
    preview_height = max(1, int(round(height * preview_scale)))

    states_geo: dict[int, StateGeo] = {}
    rel_paths = list(state_to_provinces.keys())
    total_states = len(rel_paths)

    for i, rel_path in enumerate(rel_paths):
        province_ids = state_to_provinces[rel_path]
        sid = state_id_by_relpath.get(rel_path)
        if sid is None:
            continue

        # Build the boolean mask: True wherever the pixel's color code
        # belongs to one of this state's provinces.
        relevant_codes = [province_id_to_code[pid] for pid in province_ids if pid in province_id_to_code]
        if not relevant_codes:
            continue

        mask = np.isin(codes, relevant_codes)
        mask_u8 = mask.astype(np.uint8) * 255

        ys, xs = np.nonzero(mask)
        if len(xs) == 0:
            continue
        bbox_full = (int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max()))

        contours, _hierarchy = cv2.findContours(mask_u8, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

        contours_full: list[list[tuple[int, int]]] = []
        contours_preview: list[list[tuple[int, int]]] = []

        for contour in contours:
            # Skip tiny noise contours (a handful of stray pixels).
            if cv2.contourArea(contour) < 4:
                continue
            # Simplify the contour slightly to cut point count for smooth,
            # fast on-screen rendering without losing the shape.
            epsilon = 1.5
            simplified = cv2.approxPolyDP(contour, epsilon, closed=True)
            pts_full = [(int(p[0][0]), int(p[0][1])) for p in simplified]
            if len(pts_full) < 3:
                continue
            contours_full.append(pts_full)
            contours_preview.append([
                (int(round(x * preview_scale)), int(round(y * preview_scale)))
                for x, y in pts_full
            ])

        if not contours_full:
            continue

        centroid_x = float(xs.mean() * preview_scale)
        centroid_y = float(ys.mean() * preview_scale)

        states_geo[sid] = StateGeo(
            state_id=sid,
            relative_path=rel_path,
            contours_full=contours_full,
            contours_preview=contours_preview,
            centroid_preview=(centroid_x, centroid_y),
            bbox_full=bbox_full,
        )

        if total_states > 0 and i % 20 == 0:
            frac = 0.45 + 0.45 * (i / total_states)
            report(f"Tracing state borders ({i}/{total_states})...", frac)

    if not states_geo:
        raise GeoBuildError("No state border contours could be built from the bitmap")

    report("Saving geography cache to disk...", 0.95)

    geo = GeoMapData(
        bitmap_width=width,
        bitmap_height=height,
        preview_width=preview_width,
        preview_height=preview_height,
        preview_scale=preview_scale,
        states=states_geo,
        state_id_by_relpath={s.relative_path: s.state_id for s in states_geo.values()},
        built_at=time.time(),
    )

    try:
        fingerprint = _bitmap_fingerprint(bmp_path)
        _save_geo_cache(game_root, geo, fingerprint)
    except OSError:
        pass  # cache write failure is non-fatal -- we still have the data in memory

    report("Done.", 1.0)
    return geo


def get_or_build_geo_map_data(
    mw: ModWriter, progress: ProgressCallback | None = None, force_rebuild: bool = False
) -> GeoMapData:
    """Main entry point: try the cache first, fall back to a full build."""
    if not force_rebuild:
        cached = load_cached_geo(str(mw.game_root), str(mw.mod_root))
        if cached is not None:
            if progress:
                progress("Loaded cached map geometry.", 1.0)
            return cached

    return build_geo_map_data(mw, progress=progress)
