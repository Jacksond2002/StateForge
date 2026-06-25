"""
stateforge_icon.py

Generates the StateForge application icon (.ico file) from the official
transparent logo in assets/logo.transparent.png.

Called once at startup; the generated file is cached next to the app.
If Pillow is not available, returns None silently so the app still runs.
"""

from __future__ import annotations
from pathlib import Path


def generate_icon(output_path: Path) -> bool:
    """Draw and save a StateForge .ico file. Returns True on success."""
    try:
        from PIL import Image, ImageDraw, ImageFont
    except ImportError:
        return False

    def _load_logo_icon(size: int) -> Image.Image | None:
        try:
            from ui_theme import logo_path

            src = logo_path()
            if not src.exists():
                return None
            logo = Image.open(src).convert("RGBA")
            bbox = logo.getchannel("A").getbbox()
            if bbox:
                logo = logo.crop(bbox)
            logo.thumbnail((int(size * 0.96), int(size * 0.96)), Image.LANCZOS)
            img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
            x = (size - logo.width) // 2
            y = (size - logo.height) // 2
            img.alpha_composite(logo, (x, y))
            return img
        except Exception:
            return None

    def _draw_icon(size: int) -> Image.Image:
        official = _load_logo_icon(size)
        if official is not None:
            return official

        img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        s = size

        # Background circle
        pad = max(1, s // 12)
        d.ellipse([pad, pad, s - pad - 1, s - pad - 1], fill=(43, 45, 32, 255))

        # Outer ring
        ring_width = max(1, s // 16)
        d.ellipse([pad, pad, s - pad - 1, s - pad - 1],
                  outline=(185, 144, 69, 255), width=ring_width)

        # Inner hexagon / state border polygon (simplified as a hexagon)
        cx, cy = s / 2, s / 2
        r = s * 0.28
        import math
        hex_pts = [
            (cx + r * math.cos(math.radians(a - 90)),
             cy + r * math.sin(math.radians(a - 90)))
            for a in range(0, 361, 60)
        ]
        d.polygon(hex_pts, fill=(36, 39, 27, 255), outline=(208, 170, 88, 220))

        # "SF" letters in the center
        font_size = max(8, s // 4)
        try:
            from PIL import ImageFont
            fnt = ImageFont.truetype("C:/Windows/Fonts/segoeui.ttf", font_size)
        except Exception:
            fnt = ImageFont.load_default()
        text = "SF"
        bbox = d.textbbox((0, 0), text, font=fnt)
        tw = bbox[2] - bbox[0]
        th = bbox[3] - bbox[1]
        tx = cx - tw / 2
        ty = cy - th / 2
        d.text((tx, ty), text, fill=(239, 230, 201, 255), font=fnt)

        # Small decorative dots on the ring
        dot_r = max(1, s // 20)
        for angle_deg in (0, 90, 180, 270):
            ring_r = s / 2 - pad - ring_width / 2
            dx = cx + ring_r * math.cos(math.radians(angle_deg - 90))
            dy = cy + ring_r * math.sin(math.radians(angle_deg - 90))
            d.ellipse([dx - dot_r, dy - dot_r, dx + dot_r, dy + dot_r],
                      fill=(208, 170, 88, 255))

        return img

    try:
        sizes = [16, 32, 48, 64, 128, 256]
        # Draw the largest size, then let PIL resize it down for smaller slots.
        # Using `sizes=` tells PIL which sizes to embed (PIL resamples from the
        # base image); `append_images` is unreliable across Pillow versions.
        biggest = _draw_icon(256)
        biggest.save(str(output_path), format="ICO", sizes=[(s, s) for s in sizes])
        return True
    except Exception:
        return False


def get_or_create_icon(app_dir: Path) -> Path | None:
    """Return path to the .ico file, generating it if needed."""
    ico_path = app_dir / "stateforge.ico"
    try:
        from ui_theme import logo_path

        logo = logo_path()
        if logo.exists() and (not ico_path.exists() or logo.stat().st_mtime > ico_path.stat().st_mtime):
            generate_icon(ico_path)
    except Exception:
        pass
    if ico_path.exists():
        return ico_path
    if generate_icon(ico_path):
        return ico_path
    return None
