"""StateForge main-menu, loading-screen, and country-selection editor.

This module writes only into the selected mod folder. It handles two HOI4
systems:

- frontend/loading images in gfx/loadingscreens plus frontend GFX overrides
- country selection bookmarks in common/bookmarks

The UI intentionally keeps strict rules close to the upload buttons because bad
frontend images or malformed bookmarks are easy ways to make HOI4 fail during
startup.
"""

from __future__ import annotations

import re
import tkinter as tk
from dataclasses import dataclass, field
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk
from typing import Any

try:
    from PIL import Image, ImageTk
except Exception:
    Image = None
    ImageTk = None

from clausewitz_text import ensure_balanced, matching_brace_end, safe_backup_file
from country_info import load_country_info
from map_data import StateSummary
from mod_guard import guard_path
from ui_theme import (
    PALETTE, font, FancyButton, SectionHeader, apply_window_chrome, bring_to_front,
    style_stateforge_ttk, dark_entry, log_exception,
)


FRONTEND_BG_SIZE = (1920, 1440)
FRONTEND_BG_SMALL_SIZE = (192, 144)
MAX_IMAGE_PIXELS = 48_000_000
MAX_IMAGE_FILE_MB = 96
MIN_IMAGE_SIZE = (512, 384)
PHOTO_EXTENSIONS = {".png", ".jpg", ".jpeg", ".bmp", ".tga", ".dds"}
LOADING_SLOTS = list(range(1, 10))

BOOKMARK_REL = "common/bookmarks/stateforge_bookmarks.txt"
BOOKMARK_LOC_REL = "localisation/english/stateforge_bookmarks_l_english.yml"
FRONTEND_BACKGROUNDS_REL = "common/frontend/backgrounds/stateforge_backgrounds.txt"
FRONTEND_GFX_REL = "interface/stateforge_frontend_backgrounds.gfx"
FRONTEND_MAIN_BG_REL = "interface/frontendmainviewbg.gfx"
FRONTEND_MAIN_BG_BASIC_REL = "interface/frontendmainviewbg_basic.gfx"
LOADSCREEN_REL = "gfx/loadingscreens"

MAX_BOOKMARK_COUNTRIES = 32
TAG_RE = re.compile(r"^[A-Z0-9_]{2,4}$")
DATE_RE = re.compile(r"^\d{4}\.\d{1,2}\.\d{1,2}(?:\.\d{1,2})?$")
IDEOLOGIES = ["democratic", "fascism", "communism", "neutrality", "unknown"]

PHOTO_RULES = [
    "Use PNG, JPG, BMP, TGA, or DDS only.",
    "Image must decode successfully and be at least 512x384.",
    "Image must be no larger than 96 MB and 48 megapixels.",
    "StateForge center-crops to HOI4's 1920x1440 frontend aspect and writes DDS.",
    "Loading screens write both load_N.dds and load_N_small.dds inside the mod.",
    "Main menu writes a mod-only frontend background override and never edits the game folder.",
]

BOOKMARK_RULES = [
    "Country tags must be 2-4 uppercase HOI4 tags and cannot repeat.",
    f"Maximum {MAX_BOOKMARK_COUNTRIES} selectable countries per StateForge bookmark.",
    "Default country must be one of the displayed countries.",
    "Bookmark date must be YYYY.M.D or YYYY.M.D.H.",
    "The generated file must have balanced braces and no placeholder tags.",
    "Rearranging cards changes the order written to common/bookmarks/stateforge_bookmarks.txt.",
]


class MenuEditorError(ValueError):
    """Raised when a menu-editor rule blocks a write."""


@dataclass
class PhotoWriteResult:
    written: list[Path]
    source_size: tuple[int, int]
    output_size: tuple[int, int] = FRONTEND_BG_SIZE


@dataclass
class BookmarkCountry:
    tag: str
    name: str = ""
    ideology: str = "neutrality"
    history_key: str = ""
    version: str = "stateforge"


@dataclass
class BookmarkDocument:
    title: str = "StateForge Scenario"
    desc: str = "Custom StateForge country selection."
    date: str = "1936.1.1.12"
    picture: str = "GFX_select_date_1936"
    default_country: str = ""
    countries: list[BookmarkCountry] = field(default_factory=list)


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8-sig", errors="ignore")
    except OSError:
        return ""


def _write_text(path: Path, text: str, *, bom: bool = False) -> Path:
    guard_path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8-sig" if bom else "utf-8")
    return path


def _backup_if_exists(path: Path, mod_root: Path, label: str = "menu_editor") -> None:
    if path.exists():
        safe_backup_file(path, mod_root, label=label)


def _escape_loc(value: str) -> str:
    return (value or "").replace('"', "'").replace("\n", "\\n")


def _safe_loc_key(value: str, fallback: str) -> str:
    value = re.sub(r"[^A-Za-z0-9_.-]", "_", (value or "").strip())
    value = re.sub(r"_+", "_", value).strip("_.-")
    return value or fallback


def _validate_tag(tag: str) -> str:
    tag = (tag or "").strip().upper()
    if not TAG_RE.fullmatch(tag):
        raise MenuEditorError(f"Invalid country tag '{tag}'. Use a 2-4 character HOI4 tag.")
    return tag


def validate_menu_photo_source(source_path: Path) -> tuple[int, int]:
    if Image is None:
        raise MenuEditorError("Pillow is required for image import. Run INSTALL_REQUIREMENTS.bat first.")
    source_path = Path(source_path)
    if not source_path.exists() or not source_path.is_file():
        raise MenuEditorError("Selected image file does not exist.")
    if source_path.suffix.lower() not in PHOTO_EXTENSIONS:
        raise MenuEditorError("Unsupported image type. Use PNG, JPG, BMP, TGA, or DDS.")
    try:
        size_mb = source_path.stat().st_size / (1024 * 1024)
    except OSError as exc:
        raise MenuEditorError(f"Could not inspect image file: {exc}") from exc
    if size_mb > MAX_IMAGE_FILE_MB:
        raise MenuEditorError(f"Image is too large ({size_mb:.1f} MB). Limit is {MAX_IMAGE_FILE_MB} MB.")
    try:
        with Image.open(source_path) as im:
            width, height = im.size
            im.verify()
    except Exception as exc:
        raise MenuEditorError(f"Image could not be decoded safely: {type(exc).__name__}: {exc}") from exc
    if width < MIN_IMAGE_SIZE[0] or height < MIN_IMAGE_SIZE[1]:
        raise MenuEditorError(
            f"Image is too small ({width}x{height}). Minimum is {MIN_IMAGE_SIZE[0]}x{MIN_IMAGE_SIZE[1]}."
        )
    if width * height > MAX_IMAGE_PIXELS:
        raise MenuEditorError(f"Image is too large in pixels ({width}x{height}).")
    return width, height


def _cover_crop(im, target_size: tuple[int, int]):
    target_w, target_h = target_size
    src_w, src_h = im.size
    target_aspect = target_w / target_h
    src_aspect = src_w / src_h
    if src_aspect > target_aspect:
        new_w = int(src_h * target_aspect)
        left = max(0, (src_w - new_w) // 2)
        im = im.crop((left, 0, left + new_w, src_h))
    elif src_aspect < target_aspect:
        new_h = int(src_w / target_aspect)
        top = max(0, (src_h - new_h) // 2)
        im = im.crop((0, top, src_w, top + new_h))
    return im.resize(target_size, Image.LANCZOS)


def _save_dds_pair(source_path: Path, main_path: Path, small_path: Path, mod_root: Path) -> PhotoWriteResult:
    source_size = validate_menu_photo_source(source_path)
    guard_path(main_path)
    guard_path(small_path)
    main_path.parent.mkdir(parents=True, exist_ok=True)
    small_path.parent.mkdir(parents=True, exist_ok=True)
    _backup_if_exists(main_path, mod_root)
    _backup_if_exists(small_path, mod_root)
    with Image.open(source_path) as im:
        im = im.convert("RGBA")
        full = _cover_crop(im, FRONTEND_BG_SIZE)
        small = full.resize(FRONTEND_BG_SMALL_SIZE, Image.LANCZOS)
        full.save(main_path, format="DDS")
        small.save(small_path, format="DDS")
    return PhotoWriteResult([main_path, small_path], source_size)


def _frontend_background_gfx_text(texture_name: str) -> str:
    texture = f"gfx/loadingscreens/{texture_name}.dds"
    small_texture = f"gfx/loadingscreens/{texture_name}_small.dds"
    return "\n".join([
        "spriteTypes = {",
        "\tcorneredTileSpriteType = {",
        "\t\tname = \"GFX_stateforge_frontend_bg\"",
        f"\t\ttexturefile = \"{texture}\"",
        "\t\tborderSize = { x=0 y=0 }",
        "\t\tsize = { x=1920 y=1440 }",
        "\t\ttilingCenter = no",
        "\t\teffectFile = \"gfx/FX/buttonstate.shader\"",
        "\t}",
        "\tcorneredTileSpriteType = {",
        f"\t\tname = \"GFX_{texture_name}_small\"",
        f"\t\ttexturefile = \"{small_texture}\"",
        "\t\tborderSize = { x=0 y=0 }",
        "\t\tsize = { x=192 y=144 }",
        "\t\ttilingCenter = no",
        "\t\teffectFile = \"gfx/FX/buttonstate.shader\"",
        "\t}",
        "}",
        "",
    ])


def _frontend_main_override_text(sprite_name: str, texture_name: str, *, small: bool = False) -> str:
    texture = f"gfx/loadingscreens/{texture_name}{'_small' if small else ''}.dds"
    size = "x=192 y=144" if small else "x=1920 y=1440"
    return "\n".join([
        "spriteTypes = {",
        "\tcorneredTileSpriteType = {",
        f"\t\tname = \"{sprite_name}\"",
        f"\t\ttexturefile = \"{texture}\"",
        "\t\tborderSize = { x=0 y=0 }",
        f"\t\tsize = {{ {size} }}",
        "\t\ttilingCenter = no",
        "\t\teffectFile = \"gfx/FX/buttonstate.shader\"",
        "\t}",
        "}",
        "",
    ])


def _frontend_basic_override_text(texture_name: str) -> str:
    return "\n".join([
        "spriteTypes = {",
        "\tcorneredTileSpriteType = {",
        "\t\tname = \"GFX_frontend_bg_basic\"",
        f"\t\ttexturefile = \"gfx/loadingscreens/{texture_name}.dds\"",
        "\t\tborderSize = { x=0 y=0 }",
        "\t\tsize = { x=1920 y=1440 }",
        "\t\ttilingCenter = no",
        "\t\teffectFile = \"gfx/FX/buttonstate.shader\"",
        "\t}",
        "\tcorneredTileSpriteType = {",
        "\t\tname = \"GFX_frontend_bg_basic_small\"",
        f"\t\ttexturefile = \"gfx/loadingscreens/{texture_name}_small.dds\"",
        "\t\tborderSize = { x=0 y=0 }",
        "\t\tsize = { x=192 y=144 }",
        "\t\ttilingCenter = no",
        "\t\teffectFile = \"gfx/FX/buttonstate.shader\"",
        "\t}",
        "}",
        "",
    ])


def write_main_menu_background(source_path: Path, mod_root: Path) -> list[Path]:
    mod_root = Path(mod_root)
    texture_name = "stateforge_main_menu"
    main = mod_root / LOADSCREEN_REL / f"{texture_name}.dds"
    small = mod_root / LOADSCREEN_REL / f"{texture_name}_small.dds"
    result = _save_dds_pair(source_path, main, small, mod_root)

    gfx_path = mod_root / FRONTEND_GFX_REL
    main_bg_path = mod_root / FRONTEND_MAIN_BG_REL
    basic_bg_path = mod_root / FRONTEND_MAIN_BG_BASIC_REL
    backgrounds_path = mod_root / FRONTEND_BACKGROUNDS_REL

    gfx_text = _frontend_background_gfx_text(texture_name)
    main_bg_text = _frontend_main_override_text("GFX_frontend_bg", texture_name)
    basic_bg_text = _frontend_basic_override_text(texture_name)
    backgrounds_text = "\n".join([
        "# Generated by StateForge Menu Editor.",
        "# Image file lives in gfx/loadingscreens/stateforge_main_menu.dds.",
        "stateforge_main_menu = {",
        "\tgfx = GFX_stateforge_frontend_bg",
        "}",
        "",
    ])

    for path, text in [
        (gfx_path, gfx_text),
        (main_bg_path, main_bg_text),
        (basic_bg_path, basic_bg_text),
        (backgrounds_path, backgrounds_text),
    ]:
        if not ensure_balanced(text):
            raise MenuEditorError(f"Generated frontend text has mismatched braces for {path.name}.")
        _backup_if_exists(path, mod_root)
        _write_text(path, text)
        result.written.append(path)
    return result.written


def write_loading_screen(source_path: Path, mod_root: Path, slot: int) -> list[Path]:
    if slot not in LOADING_SLOTS:
        raise MenuEditorError("Loading screen slot must be between 1 and 9.")
    mod_root = Path(mod_root)
    main = mod_root / LOADSCREEN_REL / f"load_{slot}.dds"
    small = mod_root / LOADSCREEN_REL / f"load_{slot}_small.dds"
    return _save_dds_pair(source_path, main, small, mod_root).written


def _localisation_country_name(game_root: Path, mod_root: Path, tag: str) -> str:
    tag = tag.upper()
    loc_patterns = [
        re.compile(rf"^\s*{re.escape(tag)}:\d+\s*\"([^\"]+)\"", re.MULTILINE),
        re.compile(rf"^\s*{re.escape(tag)}_(?:democratic|fascism|communism|neutrality):\d+\s*\"([^\"]+)\"", re.MULTILINE),
    ]
    for root in (mod_root, game_root):
        loc_dir = root / "localisation/english"
        if not loc_dir.exists():
            continue
        try:
            files = sorted(list(loc_dir.glob("*.yml")) + list(loc_dir.glob("*.yaml")))
        except OSError:
            continue
        for path in files:
            text = _read_text(path)
            for pat in loc_patterns:
                m = pat.search(text)
                if m:
                    return m.group(1)
    return tag


def _country_entry_from_tag(
    tag: str,
    game_root: Path,
    mod_root: Path,
    summaries: list[StateSummary],
) -> BookmarkCountry:
    tag = _validate_tag(tag)
    try:
        info = load_country_info(str(game_root), str(mod_root), tag, summaries)
        name = info.name or _localisation_country_name(game_root, mod_root, tag)
        ideology = info.ideology if info.ideology in IDEOLOGIES else "neutrality"
    except Exception:
        name = _localisation_country_name(game_root, mod_root, tag)
        ideology = "neutrality"
    return BookmarkCountry(
        tag=tag,
        name=name,
        ideology=ideology if ideology != "unknown" else "neutrality",
        history_key=f"{tag}_STATEFORGE_BOOKMARK_DESC",
    )


def default_bookmark_document(game_root: Path, mod_root: Path, summaries: list[StateSummary]) -> BookmarkDocument:
    counts: dict[str, int] = {}
    for summary in summaries:
        tag = (summary.owner or "").strip().upper()
        if TAG_RE.fullmatch(tag):
            counts[tag] = counts.get(tag, 0) + 1
    ordered = [tag for tag, _count in sorted(counts.items(), key=lambda item: (-item[1], item[0]))]
    countries = [_country_entry_from_tag(tag, game_root, mod_root, summaries) for tag in ordered[:8]]
    if not countries:
        for tag in ["GER", "SOV", "ENG", "USA", "FRA", "ITA", "JAP"]:
            countries.append(_country_entry_from_tag(tag, game_root, mod_root, summaries))
    return BookmarkDocument(default_country=countries[0].tag if countries else "", countries=countries)


def _find_blocks(text: str, key_pattern: str) -> list[tuple[str, str]]:
    result: list[tuple[str, str]] = []
    pattern = re.compile(rf"(?<![A-Za-z0-9_])({key_pattern})\s*=\s*\{{", re.IGNORECASE)
    pos = 0
    while True:
        m = pattern.search(text, pos)
        if not m:
            return result
        brace = text.find("{", m.start())
        end = matching_brace_end(text, brace)
        if end == -1:
            pos = m.end()
            continue
        result.append((m.group(1).strip().strip('"'), text[brace + 1:end]))
        pos = end + 1


def load_stateforge_bookmark(game_root: Path, mod_root: Path, summaries: list[StateSummary]) -> BookmarkDocument:
    path = mod_root / BOOKMARK_REL
    text = _read_text(path)
    if not text.strip():
        return default_bookmark_document(game_root, mod_root, summaries)
    blocks = _find_blocks(text, "bookmark")
    if not blocks:
        return default_bookmark_document(game_root, mod_root, summaries)
    _name, block = blocks[0]
    title_key = _first_word(r"\bname\s*=\s*\"?([A-Za-z0-9_.-]+)\"?", block, "STATEFORGE_BOOKMARK_NAME")
    desc_key = _first_word(r"\bdesc\s*=\s*\"?([A-Za-z0-9_.-]+)\"?", block, "STATEFORGE_BOOKMARK_DESC")
    date = _first_word(r"\bdate\s*=\s*([0-9.]+)", block, "1936.1.1.12")
    picture = _first_word(r"\bpicture\s*=\s*\"?([A-Za-z0-9_.-]+)\"?", block, "GFX_select_date_1936")
    default_country = _first_word(r"\bdefault_country\s*=\s*\"?([A-Z0-9_]{2,4})\"?", block, "")
    loc = _load_bookmark_loc(mod_root)
    countries: list[BookmarkCountry] = []
    for tag, cblock in _find_blocks(block, r"\"?[A-Z0-9_]{2,4}\"?"):
        if tag.lower() in {"name", "desc", "date", "picture", "filters", "default_country"}:
            continue
        try:
            clean_tag = _validate_tag(tag)
        except MenuEditorError:
            continue
        ideology = _first_word(r"\bideology\s*=\s*([A-Za-z0-9_.-]+)", cblock, "neutrality")
        history_key = _first_word(r"\bhistory\s*=\s*\"?([A-Za-z0-9_.-]+)\"?", cblock, f"{clean_tag}_STATEFORGE_BOOKMARK_DESC")
        version = _first_word(r"\bversion\s*=\s*([A-Za-z0-9_.-]+)", cblock, "stateforge")
        countries.append(BookmarkCountry(
            clean_tag,
            name=_localisation_country_name(game_root, mod_root, clean_tag),
            ideology=ideology if ideology in IDEOLOGIES else "neutrality",
            history_key=history_key,
            version=version,
        ))
    doc = BookmarkDocument(
        title=loc.get(title_key, "StateForge Scenario"),
        desc=loc.get(desc_key, "Custom StateForge country selection."),
        date=date,
        picture=picture,
        default_country=default_country or (countries[0].tag if countries else ""),
        countries=countries[:MAX_BOOKMARK_COUNTRIES],
    )
    return doc if doc.countries else default_bookmark_document(game_root, mod_root, summaries)


def _first_word(pattern: str, text: str, default: str = "") -> str:
    m = re.search(pattern, text, re.IGNORECASE | re.MULTILINE)
    return m.group(1).strip() if m else default


def _load_bookmark_loc(mod_root: Path) -> dict[str, str]:
    text = _read_text(mod_root / BOOKMARK_LOC_REL)
    result: dict[str, str] = {}
    for key, value in re.findall(r"^\s*([A-Za-z0-9_.-]+):\d+\s*\"([^\"]*)\"", text, flags=re.MULTILINE):
        result[key] = value
    return result


def validate_bookmark_document(doc: BookmarkDocument) -> list[str]:
    issues: list[str] = []
    if not doc.title.strip():
        issues.append("Bookmark title is required.")
    if not DATE_RE.fullmatch(doc.date.strip()):
        issues.append("Bookmark date must be YYYY.M.D or YYYY.M.D.H.")
    if not doc.countries:
        issues.append("Add at least one selectable country.")
    if len(doc.countries) > MAX_BOOKMARK_COUNTRIES:
        issues.append(f"Too many selectable countries. Maximum is {MAX_BOOKMARK_COUNTRIES}.")
    seen: set[str] = set()
    for country in doc.countries:
        tag = (country.tag or "").strip().upper()
        if not TAG_RE.fullmatch(tag):
            issues.append(f"Invalid country tag: {country.tag}")
        if tag in seen:
            issues.append(f"Duplicate country tag: {tag}")
        seen.add(tag)
        if country.ideology not in IDEOLOGIES:
            issues.append(f"{tag} has invalid ideology '{country.ideology}'.")
    if doc.default_country and doc.default_country.upper() not in seen:
        issues.append("Default country must be one of the displayed countries.")
    for bad in ("COUNTRY_TAG", "TAG_HERE", "country_tag_here"):
        if bad in build_bookmark_text(doc):
            issues.append(f"Generated bookmark still contains placeholder {bad}.")
    return issues


def build_bookmark_text(doc: BookmarkDocument) -> str:
    title_key = "STATEFORGE_BOOKMARK_NAME"
    desc_key = "STATEFORGE_BOOKMARK_DESC"
    default_country = (doc.default_country or (doc.countries[0].tag if doc.countries else "")).upper()
    lines = [
        "# Generated by StateForge Menu Editor.",
        "# Strict rules: balanced braces, unique tags, valid date, mod folder only.",
        "bookmarks = {",
        "\tbookmark = {",
        f"\t\tname = \"{title_key}\"",
        f"\t\tdesc = \"{desc_key}\"",
        f"\t\tdate = {doc.date.strip()}",
        f"\t\tpicture = \"{doc.picture.strip() or 'GFX_select_date_1936'}\"",
        f"\t\tdefault_country = \"{default_country}\"",
        "\t\tdefault = yes",
        "\t\tfilters = { continent }",
        "\t\tscrollable_country_list = yes",
        "",
    ]
    for country in doc.countries:
        tag = country.tag.upper()
        history_key = _safe_loc_key(country.history_key or f"{tag}_STATEFORGE_BOOKMARK_DESC", f"{tag}_STATEFORGE_BOOKMARK_DESC")
        ideology = country.ideology if country.ideology in IDEOLOGIES and country.ideology != "unknown" else "neutrality"
        lines.extend([
            f"\t\t{tag} = {{",
            f"\t\t\thistory = \"{history_key}\"",
            f"\t\t\tideology = {ideology}",
            "\t\t\tversion = stateforge",
            "\t\t}",
            "",
        ])
    lines.extend(["\t}", "}"])
    return "\n".join(lines) + "\n"


def build_bookmark_localisation_text(doc: BookmarkDocument) -> str:
    lines = ["l_english:"]
    lines.append(f' STATEFORGE_BOOKMARK_NAME:0 "{_escape_loc(doc.title)}"')
    lines.append(f' STATEFORGE_BOOKMARK_DESC:0 "{_escape_loc(doc.desc)}"')
    for country in doc.countries:
        tag = country.tag.upper()
        key = _safe_loc_key(country.history_key or f"{tag}_STATEFORGE_BOOKMARK_DESC", f"{tag}_STATEFORGE_BOOKMARK_DESC")
        text = f"{country.name or tag} is selectable in this StateForge scenario."
        lines.append(f' {key}:0 "{_escape_loc(text)}"')
    return "\n".join(lines) + "\n"


def write_bookmark_document(doc: BookmarkDocument, mod_root: Path) -> list[Path]:
    issues = validate_bookmark_document(doc)
    if issues:
        raise MenuEditorError("; ".join(issues))
    text = build_bookmark_text(doc)
    loc = build_bookmark_localisation_text(doc)
    if not ensure_balanced(text):
        raise MenuEditorError("Generated bookmark file has mismatched braces.")
    path = Path(mod_root) / BOOKMARK_REL
    loc_path = Path(mod_root) / BOOKMARK_LOC_REL
    _backup_if_exists(path, Path(mod_root))
    _backup_if_exists(loc_path, Path(mod_root))
    return [_write_text(path, text), _write_text(loc_path, loc, bom=True)]


class MenuEditor(tk.Toplevel):
    def __init__(self, parent, game_folder: str, mod_folder: str, summaries: list[StateSummary]):
        super().__init__(parent)
        self.game_root = Path(game_folder)
        self.mod_root = Path(mod_folder)
        self.summaries = summaries
        self.doc = load_stateforge_bookmark(self.game_root, self.mod_root, summaries)
        self.selected_index: int | None = 0 if self.doc.countries else None
        self.card_boxes: list[tuple[int, tuple[int, int, int, int]]] = []
        self.drag_index: int | None = None
        self._canvas_images: list[Any] = []
        self._preview_image = None

        apply_window_chrome(self, "STATEFORGE MENU EDITOR")
        style_stateforge_ttk(self)
        self.geometry("1240x820")
        self.minsize(1060, 700)
        self.configure(bg=PALETTE.bg_void)
        self._build_ui()
        self._refresh_country_list()
        self._render_country_selection()
        bring_to_front(self)

    def _build_ui(self):
        tk.Frame(self, bg=PALETTE.accent, height=3).pack(fill="x")
        top = tk.Frame(self, bg=PALETTE.bg_void, padx=14, pady=10)
        top.pack(fill="x")
        SectionHeader(top, "Menu editor", bg=PALETTE.bg_void).pack(side="left")
        self.status = tk.Label(top, text="Ready.", bg=PALETTE.bg_void, fg=PALETTE.text_dim, font=font(9), anchor="e")
        self.status.pack(side="right")

        body = tk.PanedWindow(self, orient="horizontal", sashwidth=4, bg=PALETTE.border, bd=0)
        body.pack(fill="both", expand=True, padx=10, pady=(0, 10))

        left = tk.Frame(body, bg=PALETTE.bg_panel, width=390)
        right = tk.Frame(body, bg=PALETTE.bg_void)
        body.add(left, minsize=340, width=410)
        body.add(right, minsize=600, width=800)

        self._build_asset_panel(left)
        self._build_bookmark_panel(left)
        self._build_preview_panel(right)

    def _rules_box(self, parent, title: str, rules: list[str]):
        panel = tk.Frame(parent, bg=PALETTE.bg_panel_alt, padx=8, pady=8)
        panel.pack(fill="x", padx=10, pady=(8, 6))
        tk.Label(panel, text=title.upper(), bg=PALETTE.bg_panel_alt, fg=PALETTE.text_secondary,
                 font=font(8, "bold"), anchor="w").pack(fill="x")
        tk.Label(panel, text="\n".join(f"- {rule}" for rule in rules),
                 bg=PALETTE.bg_panel_alt, fg=PALETTE.text_dim, font=font(8),
                 justify="left", anchor="w", wraplength=360).pack(fill="x", pady=(4, 0))

    def _build_asset_panel(self, parent):
        SectionHeader(parent, "Frontend photos", bg=PALETTE.bg_panel).pack(fill="x", padx=10, pady=(10, 0))
        self._rules_box(parent, "Strict photo upload rules", PHOTO_RULES)
        row = tk.Frame(parent, bg=PALETTE.bg_panel)
        row.pack(fill="x", padx=10, pady=(2, 6))
        FancyButton(row, text="UPLOAD MAIN MENU PHOTO", command=self._upload_main_menu_photo,
                    bg=PALETTE.btn_dark_green, fg=PALETTE.btn_dark_green_text,
                    hover_bg=PALETTE.btn_dark_green_hover, border_color=PALETTE.btn_dark_green_border,
                    height_px=36, font_size=9).pack(fill="x")

        slot_row = tk.Frame(parent, bg=PALETTE.bg_panel)
        slot_row.pack(fill="x", padx=10, pady=(0, 6))
        tk.Label(slot_row, text="LOADING SLOT", bg=PALETTE.bg_panel, fg=PALETTE.text_secondary,
                 font=font(8, "bold")).pack(side="left")
        self.slot_var = tk.StringVar(value="1")
        ttk.Combobox(slot_row, textvariable=self.slot_var, values=[str(i) for i in LOADING_SLOTS],
                     style="StateForge.TCombobox", width=5, state="readonly").pack(side="left", padx=(8, 8))
        FancyButton(slot_row, text="UPLOAD LOADING PHOTO", command=self._upload_loading_photo,
                    bg=PALETTE.btn_green, fg=PALETTE.btn_green_text,
                    hover_bg=PALETTE.btn_green_hover, border_color=PALETTE.btn_green_border,
                    height_px=34, font_size=8, min_width_px=190).pack(side="left", fill="x", expand=True)

    def _build_bookmark_panel(self, parent):
        SectionHeader(parent, "Country selection", bg=PALETTE.bg_panel).pack(fill="x", padx=10, pady=(12, 0))
        self._rules_box(parent, "Strict country-screen rules", BOOKMARK_RULES)

        form = tk.Frame(parent, bg=PALETTE.bg_panel, padx=10)
        form.pack(fill="x")
        self.title_var = tk.StringVar(value=self.doc.title)
        self.desc_var = tk.StringVar(value=self.doc.desc)
        self.date_var = tk.StringVar(value=self.doc.date)
        for label, var in [("Bookmark title", self.title_var), ("Description", self.desc_var), ("Start date", self.date_var)]:
            tk.Label(form, text=label.upper(), bg=PALETTE.bg_panel, fg=PALETTE.text_secondary,
                     font=font(8, "bold")).pack(anchor="w", pady=(5, 2))
            ent = dark_entry(form, textvariable=var)
            ent.pack(fill="x", ipady=2)
            var.trace_add("write", lambda *_: self._sync_doc_from_form(redraw=False))

        list_wrap = tk.Frame(parent, bg=PALETTE.border)
        list_wrap.pack(fill="both", expand=True, padx=10, pady=(8, 6))
        list_wrap.grid_rowconfigure(0, weight=1)
        list_wrap.grid_columnconfigure(0, weight=1)
        self.country_list = tk.Listbox(
            list_wrap, bg=PALETTE.bg_panel_alt, fg=PALETTE.text_primary,
            selectbackground=PALETTE.accent_dim, selectforeground=PALETTE.text_primary,
            activestyle="none", relief="flat", highlightthickness=0, font=font(9, mono=True),
            exportselection=False,
        )
        sb = ttk.Scrollbar(list_wrap, orient="vertical", command=self.country_list.yview,
                           style="StateForge.Vertical.TScrollbar")
        self.country_list.configure(yscrollcommand=sb.set)
        self.country_list.grid(row=0, column=0, sticky="nsew", padx=(1, 0), pady=1)
        sb.grid(row=0, column=1, sticky="ns", padx=(0, 1), pady=1)
        self.country_list.bind("<<ListboxSelect>>", self._on_list_select)

        btn_grid = tk.Frame(parent, bg=PALETTE.bg_panel, padx=10)
        btn_grid.pack(fill="x", pady=(0, 8))
        for text, cmd in [
            ("ADD COUNTRY", self._add_country),
            ("REMOVE", self._remove_country),
            ("MOVE UP", lambda: self._move_selected(-1)),
            ("MOVE DOWN", lambda: self._move_selected(1)),
        ]:
            FancyButton(btn_grid, text=text, command=cmd, bg=PALETTE.btn_olive, fg=PALETTE.btn_olive_text,
                        hover_bg=PALETTE.btn_olive_hover, border_color=PALETTE.btn_olive_border,
                        height_px=31, font_size=8, min_width_px=88).pack(side="left", padx=(0, 6))

        FancyButton(parent, text="SAVE COUNTRY SELECTION BOOKMARK", command=self._save_bookmark,
                    bg=PALETTE.btn_dark_green, fg=PALETTE.btn_dark_green_text,
                    hover_bg=PALETTE.btn_dark_green_hover, border_color=PALETTE.btn_dark_green_border,
                    height_px=38, font_size=9).pack(fill="x", padx=10, pady=(0, 10))

    def _build_preview_panel(self, parent):
        header = tk.Frame(parent, bg=PALETTE.bg_void)
        header.pack(fill="x", padx=8, pady=(8, 6))
        SectionHeader(header, "Rendered HOI4 country selection", bg=PALETTE.bg_void).pack(side="left")
        FancyButton(header, text="RENDER COUNTRY SELECTION", command=self._render_country_selection,
                    bg=PALETTE.btn_green, fg=PALETTE.btn_green_text,
                    hover_bg=PALETTE.btn_green_hover, border_color=PALETTE.btn_green_border,
                    height_px=34, font_size=8, min_width_px=220).pack(side="right")
        self.canvas = tk.Canvas(parent, bg="#101008", highlightthickness=1, highlightbackground=PALETTE.border)
        self.canvas.pack(fill="both", expand=True, padx=8, pady=(0, 8))
        self.canvas.bind("<Button-1>", self._on_canvas_click)
        self.canvas.bind("<B1-Motion>", self._on_canvas_drag)
        self.canvas.bind("<ButtonRelease-1>", self._on_canvas_release)

    def _sync_doc_from_form(self, redraw: bool = True):
        self.doc.title = self.title_var.get()
        self.doc.desc = self.desc_var.get()
        self.doc.date = self.date_var.get()
        if redraw:
            self._render_country_selection()

    def _select_photo_path(self) -> Path | None:
        path = filedialog.askopenfilename(
            title="Choose HOI4 frontend image",
            filetypes=[
                ("Image files", "*.png *.jpg *.jpeg *.bmp *.tga *.dds"),
                ("PNG", "*.png"),
                ("JPEG", "*.jpg *.jpeg"),
                ("All files", "*.*"),
            ],
            parent=self,
        )
        return Path(path) if path else None

    def _upload_main_menu_photo(self):
        path = self._select_photo_path()
        if not path:
            return
        try:
            written = write_main_menu_background(path, self.mod_root)
        except Exception as exc:
            log_exception("Writing main menu background", exc)
            messagebox.showerror("Photo Import Failed", str(exc), parent=self)
            return
        self._set_status(f"Main menu photo written: {len(written)} file(s).")
        messagebox.showinfo("Main Menu Photo Written", "Wrote:\n" + "\n".join(str(p) for p in written), parent=self)

    def _upload_loading_photo(self):
        path = self._select_photo_path()
        if not path:
            return
        try:
            slot = int(self.slot_var.get())
            written = write_loading_screen(path, self.mod_root, slot)
        except Exception as exc:
            log_exception("Writing loading screen", exc)
            messagebox.showerror("Loading Photo Failed", str(exc), parent=self)
            return
        self._set_status(f"Loading screen slot {self.slot_var.get()} written.")
        messagebox.showinfo("Loading Screen Written", "Wrote:\n" + "\n".join(str(p) for p in written), parent=self)

    def _refresh_country_list(self):
        self.country_list.delete(0, "end")
        for idx, country in enumerate(self.doc.countries, start=1):
            mark = "*" if country.tag == self.doc.default_country else " "
            self.country_list.insert("end", f"{idx:02d}{mark} {country.tag:<4} {country.name or country.tag}")
        if self.selected_index is not None and 0 <= self.selected_index < len(self.doc.countries):
            self.country_list.selection_clear(0, "end")
            self.country_list.selection_set(self.selected_index)
            self.country_list.see(self.selected_index)

    def _on_list_select(self, _event=None):
        sel = self.country_list.curselection()
        if sel:
            self.selected_index = int(sel[0])
            self._render_country_selection()

    def _add_country(self):
        raw = simpledialog.askstring("Add Country", "Country tag to show on country selection screen:", parent=self)
        if not raw:
            return
        try:
            tag = _validate_tag(raw)
            if any(c.tag == tag for c in self.doc.countries):
                raise MenuEditorError(f"{tag} is already displayed.")
            if len(self.doc.countries) >= MAX_BOOKMARK_COUNTRIES:
                raise MenuEditorError(f"Maximum {MAX_BOOKMARK_COUNTRIES} countries reached.")
            self.doc.countries.append(_country_entry_from_tag(tag, self.game_root, self.mod_root, self.summaries))
            if not self.doc.default_country:
                self.doc.default_country = tag
            self.selected_index = len(self.doc.countries) - 1
        except Exception as exc:
            messagebox.showerror("Cannot Add Country", str(exc), parent=self)
            return
        self._refresh_country_list()
        self._render_country_selection()

    def _remove_country(self):
        if self.selected_index is None or not (0 <= self.selected_index < len(self.doc.countries)):
            return
        removed = self.doc.countries.pop(self.selected_index)
        if self.doc.default_country == removed.tag:
            self.doc.default_country = self.doc.countries[0].tag if self.doc.countries else ""
        self.selected_index = min(self.selected_index, len(self.doc.countries) - 1) if self.doc.countries else None
        self._refresh_country_list()
        self._render_country_selection()

    def _move_selected(self, delta: int):
        if self.selected_index is None:
            return
        new_index = self.selected_index + delta
        if new_index < 0 or new_index >= len(self.doc.countries):
            return
        self.doc.countries[self.selected_index], self.doc.countries[new_index] = (
            self.doc.countries[new_index],
            self.doc.countries[self.selected_index],
        )
        self.selected_index = new_index
        self._refresh_country_list()
        self._render_country_selection()

    def _save_bookmark(self):
        self._sync_doc_from_form(redraw=False)
        if not self.doc.default_country and self.doc.countries:
            self.doc.default_country = self.doc.countries[0].tag
        try:
            written = write_bookmark_document(self.doc, self.mod_root)
        except Exception as exc:
            log_exception("Writing country selection bookmark", exc)
            messagebox.showerror("Bookmark Save Failed", str(exc), parent=self)
            return
        self._set_status("Country selection bookmark saved.")
        messagebox.showinfo("Bookmark Saved", "Wrote:\n" + "\n".join(str(p) for p in written), parent=self)

    def _set_status(self, text: str):
        self.status.config(text=text)

    def _load_ui_photo(self, rel_path: str, size: tuple[int, int] | None = None):
        if Image is None or ImageTk is None:
            return None
        path = self.game_root / rel_path
        if not path.exists():
            return None
        try:
            with Image.open(path) as im:
                im = im.convert("RGBA")
                if size:
                    im = im.resize(size, Image.LANCZOS)
                photo = ImageTk.PhotoImage(im, master=self.canvas)
                self._canvas_images.append(photo)
                return photo
        except Exception:
            return None

    def _load_flag_photo(self, tag: str, size: tuple[int, int]):
        if Image is None or ImageTk is None:
            return None
        tag = tag.upper()
        candidates = [
            self.mod_root / f"gfx/flags/medium/{tag}.tga",
            self.mod_root / f"gfx/flags/{tag}.tga",
            self.game_root / f"gfx/flags/medium/{tag}.tga",
            self.game_root / f"gfx/flags/{tag}.tga",
        ]
        for path in candidates:
            if not path.exists():
                continue
            try:
                with Image.open(path) as im:
                    im = im.convert("RGBA")
                    im.thumbnail(size, Image.LANCZOS)
                    canvas = Image.new("RGBA", size, (0, 0, 0, 0))
                    canvas.alpha_composite(im, ((size[0] - im.width) // 2, (size[1] - im.height) // 2))
                    photo = ImageTk.PhotoImage(canvas, master=self.canvas)
                    self._canvas_images.append(photo)
                    return photo
            except Exception:
                continue
        return None

    def _render_country_selection(self):
        self._sync_doc_from_form(redraw=False)
        self.canvas.delete("all")
        self._canvas_images.clear()
        self.card_boxes.clear()
        w = max(760, self.canvas.winfo_width() or 760)
        h = max(560, self.canvas.winfo_height() or 560)

        self.canvas.create_rectangle(0, 0, w, h, fill="#17160e", outline="")
        self.canvas.create_rectangle(0, 0, w, 54, fill="#24271b", outline="#6d5a38")
        self.canvas.create_text(24, 17, text="HEARTS OF IRON IV", fill="#efe6c9", font=font(13, "bold"), anchor="w")
        self.canvas.create_text(w - 24, 17, text=self.doc.date, fill="#c8b887", font=font(10, "bold"), anchor="e")

        date_photo = self._load_ui_photo("gfx/interface/select_date_1936.dds", (220, 86))
        if date_photo:
            self.canvas.create_image(30, 72, image=date_photo, anchor="nw")
        else:
            self.canvas.create_rectangle(30, 72, 250, 158, fill="#3b3321", outline="#8e794c")
        self.canvas.create_text(140, 96, text=self.doc.title.upper(), fill="#efe6c9", font=font(11, "bold"), anchor="center", width=190)
        self.canvas.create_text(140, 126, text=self.doc.desc, fill="#c8b887", font=font(8), anchor="center", width=188)

        panel_x = 285
        panel_y = 72
        panel_w = min(650, w - panel_x - 24)
        panel_h = h - 110
        bg_photo = self._load_ui_photo("gfx/interface/country_selection_bg.dds", (panel_w, panel_h))
        if bg_photo:
            self.canvas.create_image(panel_x, panel_y, image=bg_photo, anchor="nw")
        else:
            self.canvas.create_rectangle(panel_x, panel_y, panel_x + panel_w, panel_y + panel_h,
                                         fill="#2b2d20", outline="#8e794c", width=2)
        self.canvas.create_text(panel_x + 24, panel_y + 22, text="SELECT COUNTRY",
                                fill="#efe6c9", font=font(14, "bold"), anchor="w")
        self.canvas.create_text(panel_x + panel_w - 20, panel_y + 24,
                                text="drag cards to reorder", fill="#8b7b58", font=font(8), anchor="e")

        columns = 2 if panel_w >= 560 else 1
        card_w = int((panel_w - 46 - (columns - 1) * 16) / columns)
        card_h = 72
        start_x = panel_x + 22
        start_y = panel_y + 58
        for idx, country in enumerate(self.doc.countries[:MAX_BOOKMARK_COUNTRIES]):
            col = idx % columns
            row = idx // columns
            x = start_x + col * (card_w + 16)
            y = start_y + row * (card_h + 10)
            if y + card_h > panel_y + panel_h - 18:
                break
            selected = idx == self.selected_index
            fill = "#4a512f" if selected else "#2f3022"
            outline = "#d0aa58" if selected else "#6d5a38"
            self.canvas.create_rectangle(x + 3, y + 4, x + card_w + 3, y + card_h + 4, fill="#111009", outline="")
            self.canvas.create_rectangle(x, y, x + card_w, y + card_h, fill=fill, outline=outline, width=2)
            flag = self._load_flag_photo(country.tag, (58, 36))
            if flag:
                self.canvas.create_image(x + 14, y + 16, image=flag, anchor="nw")
            else:
                self.canvas.create_rectangle(x + 14, y + 16, x + 72, y + 52, fill="#1b1a12", outline="#8e794c")
                self.canvas.create_text(x + 43, y + 34, text=country.tag, fill="#efe6c9", font=font(9, "bold"))
            self.canvas.create_text(x + 84, y + 17, text=(country.name or country.tag).upper(),
                                    fill="#efe6c9", font=font(10, "bold"), anchor="nw", width=card_w - 96)
            self.canvas.create_text(x + 84, y + 43, text=f"{country.tag}  |  {country.ideology}",
                                    fill="#c8b887", font=font(8), anchor="nw")
            if country.tag == self.doc.default_country:
                self.canvas.create_text(x + card_w - 10, y + 12, text="DEFAULT", fill="#d0aa58",
                                        font=font(7, "bold"), anchor="ne")
            self.card_boxes.append((idx, (x, y, x + card_w, y + card_h)))

        self.canvas.create_rectangle(30, h - 58, w - 30, h - 18, fill="#26391f", outline="#6e8b4c")
        self.canvas.create_text(w - 48, h - 38, text="START", fill="#f2ead0", font=font(12, "bold"), anchor="e")
        self.canvas.create_text(48, h - 38, text="Click a country card to select. Drag one card onto another to rearrange.",
                                fill="#c8b887", font=font(9), anchor="w")

    def _index_at(self, x: int, y: int) -> int | None:
        for idx, (x1, y1, x2, y2) in self.card_boxes:
            if x1 <= x <= x2 and y1 <= y <= y2:
                return idx
        return None

    def _on_canvas_click(self, event):
        idx = self._index_at(event.x, event.y)
        if idx is None:
            return
        self.selected_index = idx
        self.drag_index = idx
        self.doc.default_country = self.doc.countries[idx].tag
        self._refresh_country_list()
        self._render_country_selection()

    def _on_canvas_drag(self, event):
        if self.drag_index is not None:
            target = self._index_at(event.x, event.y)
            if target is not None and target != self.drag_index:
                self._set_status(f"Drop to move {self.doc.countries[self.drag_index].tag} near {self.doc.countries[target].tag}.")

    def _on_canvas_release(self, event):
        if self.drag_index is None:
            return
        target = self._index_at(event.x, event.y)
        source = self.drag_index
        self.drag_index = None
        if target is None or target == source:
            return
        item = self.doc.countries.pop(source)
        if target > source:
            target -= 1
        self.doc.countries.insert(target, item)
        self.selected_index = target
        self._refresh_country_list()
        self._render_country_selection()


def open_menu_editor(parent, game_folder: str, mod_folder: str, summaries: list[StateSummary]):
    return MenuEditor(parent, game_folder, mod_folder, summaries)
