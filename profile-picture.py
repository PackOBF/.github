#!/usr/bin/env python3
"""Script used to generate PackOBF's profile picture
"""

from __future__ import annotations

import argparse
import ctypes
import ctypes.util
from pathlib import Path

import cairo
import gi

gi.require_version("Pango", "1.0")
gi.require_version("PangoCairo", "1.0")
from gi.repository import Pango, PangoCairo  # noqa: E402

# ---------------------------------------------------------------------------
# Editable configuration
# ---------------------------------------------------------------------------
WIDTH = 1024
HEIGHT = 1024
BACKGROUND_COLOR = "#071526"

TEXT = "PackOBF"
GRADIENT_LEFT = "#FFFFFF"
GRADIENT_RIGHT = "#77b3ff"

# Display font settings.
# Installed display/heavy options on this system include:
#   "Noto Serif Display" (weights: Bold, ExtraBold, Black)
#   "Noto Serif Display SemiCondensed" (weights: Bold, ExtraBold, Black)
#   "Adwaita Sans" (weights: Bold, ExtraBold, Black)
#   "Noto Sans" (weights: Bold, ExtraBold, Black)
# Or set FONT_FILE to a local .ttf/.otf path and FONT_FAMILY to its family name.
FONT_FAMILY = "Noto Serif Display"
FONT_WEIGHT = "ExtraBold"
FONT_FILE: str | None = None

# Set FONT_SIZE to a number (in pt) for a fixed size, or None to auto-fit to canvas width.
FONT_SIZE: float | None = None
MAX_TEXT_WIDTH_RATIO = 0.82
LETTER_SPACING = -1.5  # Tracking in points (negative = tighter, 0 = default)

OUTPUT_FILE = Path(__file__).resolve().parent / "packobf.png"


def hex_to_rgb(color: str) -> tuple[float, float, float]:
    value = color.strip().lstrip("#")
    if len(value) == 3:
        value = "".join(ch * 2 for ch in value)
    if len(value) != 6:
        raise ValueError(f"Expected a 6-digit hex color, got {color!r}")
    return (
        int(value[0:2], 16) / 255.0,
        int(value[2:4], 16) / 255.0,
        int(value[4:6], 16) / 255.0,
    )


def register_font_file(font_path: str) -> None:
    """Register a custom .ttf/.otf file with Fontconfig for this process."""
    path = Path(font_path).expanduser().resolve()
    if not path.is_file():
        raise FileNotFoundError(f"Font file not found: {path}")
    lib_name = ctypes.util.find_library("fontconfig") or "libfontconfig.so.1"
    fc = ctypes.CDLL(lib_name)
    fc.FcConfigAppFontAddFile.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
    fc.FcConfigAppFontAddFile.restype = ctypes.c_int
    if not fc.FcConfigAppFontAddFile(None, str(path).encode("utf-8")):
        raise RuntimeError(f"Fontconfig failed to load font file: {path}")


def build_layout(
    ctx: cairo.Context,
    text: str,
    font_family: str,
    font_weight: str,
    font_size_pt: float,
    letter_spacing_pt: float,
    font_options: cairo.FontOptions,
) -> Pango.Layout:
    layout = PangoCairo.create_layout(ctx)
    PangoCairo.context_set_font_options(layout.get_context(), font_options)
    font_spec = f"{font_family} {font_weight}".strip()
    desc = Pango.FontDescription(font_spec)
    desc.set_size(int(round(font_size_pt * Pango.SCALE)))
    layout.set_font_description(desc)

    if letter_spacing_pt != 0:
        attrs = Pango.AttrList()
        attrs.insert(Pango.attr_letter_spacing_new(int(round(letter_spacing_pt * Pango.SCALE))))
        layout.set_attributes(attrs)

    layout.set_text(text, -1)
    layout.context_changed()
    return layout


def ink_bounds(layout: Pango.Layout) -> tuple[float, float, float, float]:
    ink, _ = layout.get_extents()
    scale = float(Pango.SCALE)
    return ink.x / scale, ink.y / scale, ink.width / scale, ink.height / scale


def resolve_font_size(
    ctx: cairo.Context,
    text: str,
    font_family: str,
    font_weight: str,
    letter_spacing_pt: float,
    target_width: float,
    font_options: cairo.FontOptions,
) -> float:
    size = 100.0
    for _ in range(3):
        layout = build_layout(
            ctx, text, font_family, font_weight, size, letter_spacing_pt, font_options
        )
        _, _, w, _ = ink_bounds(layout)
        if w <= 0:
            return size
        size *= target_width / w
    return size


def render_image(
    output_path: Path,
    *,
    width: int = WIDTH,
    height: int = HEIGHT,
    bg_color: str = BACKGROUND_COLOR,
    text: str = TEXT,
    gradient_left: str = GRADIENT_LEFT,
    gradient_right: str = GRADIENT_RIGHT,
    font_family: str = FONT_FAMILY,
    font_weight: str = FONT_WEIGHT,
    font_file: str | None = FONT_FILE,
    font_size: float | None = FONT_SIZE,
    max_text_width_ratio: float = MAX_TEXT_WIDTH_RATIO,
    letter_spacing: float = LETTER_SPACING,
) -> Path:
    if font_file:
        register_font_file(font_file)

    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, width, height)
    ctx = cairo.Context(surface)

    # High-quality antialiasing with unhinted outlines for clean display typography.
    ctx.set_antialias(cairo.ANTIALIAS_BEST)
    font_options = cairo.FontOptions()
    font_options.set_antialias(cairo.ANTIALIAS_GRAY)
    font_options.set_hint_style(cairo.HINT_STYLE_NONE)
    font_options.set_hint_metrics(cairo.HINT_METRICS_OFF)
    ctx.set_font_options(font_options)

    # Solid background fill.
    ctx.set_source_rgb(*hex_to_rgb(bg_color))
    ctx.paint()

    # Compute font size (auto-fit or fixed).
    resolved_size = (
        font_size
        if font_size is not None
        else resolve_font_size(
            ctx,
            text,
            font_family,
            font_weight,
            letter_spacing,
            width * max_text_width_ratio,
            font_options,
        )
    )

    layout = build_layout(
        ctx, text, font_family, font_weight, resolved_size, letter_spacing, font_options
    )
    ink_x, ink_y, ink_w, ink_h = ink_bounds(layout)

    # Optically center the inked glyph bounding box on the canvas.
    origin_x = (width - ink_w) / 2.0 - ink_x
    origin_y = (height - ink_h) / 2.0 - ink_y

    # Trace glyph outlines and fill with a left-to-right gradient across the text ink bounds.
    ctx.save()
    ctx.move_to(origin_x, origin_y)
    PangoCairo.layout_path(ctx, layout)

    grad_x0 = origin_x + ink_x
    grad_x1 = grad_x0 + ink_w
    gradient = cairo.LinearGradient(grad_x0, 0.0, grad_x1, 0.0)
    gradient.add_color_stop_rgb(0.0, *hex_to_rgb(gradient_left))
    gradient.add_color_stop_rgb(1.0, *hex_to_rgb(gradient_right))

    ctx.set_source(gradient)
    ctx.fill()
    ctx.restore()

    output_path.parent.mkdir(parents=True, exist_ok=True)
    surface.write_to_png(str(output_path))
    return output_path


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Generate the PackOBF PNG image.")
    parser.add_argument("--width", type=int, default=WIDTH)
    parser.add_argument("--height", type=int, default=HEIGHT)
    parser.add_argument("--bg", default=BACKGROUND_COLOR, help="Background hex color")
    parser.add_argument("--text", default=TEXT, help="Text to render")
    parser.add_argument("--left", default=GRADIENT_LEFT, help="Left gradient hex color")
    parser.add_argument("--right", default=GRADIENT_RIGHT, help="Right gradient hex color")
    parser.add_argument("--font", default=FONT_FAMILY, help="Font family name")
    parser.add_argument("--weight", default=FONT_WEIGHT, help="Font weight/style")
    parser.add_argument("--font-file", default=FONT_FILE, help="Optional path to a .ttf/.otf file")
    parser.add_argument("--size", type=float, default=FONT_SIZE, help="Fixed font size in pt (default: auto-fit)")
    parser.add_argument("--width-ratio", type=float, default=MAX_TEXT_WIDTH_RATIO, help="Auto-fit text width ratio")
    parser.add_argument("--spacing", type=float, default=LETTER_SPACING, help="Letter spacing in pt")
    parser.add_argument("-o", "--output", type=Path, default=OUTPUT_FILE, help="Output PNG path")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    out = render_image(
        args.output,
        width=args.width,
        height=args.height,
        bg_color=args.bg,
        text=args.text,
        gradient_left=args.left,
        gradient_right=args.right,
        font_family=args.font,
        font_weight=args.weight,
        font_file=args.font_file,
        font_size=args.size,
        max_text_width_ratio=args.width_ratio,
        letter_spacing=args.spacing,
    )
    print(f"Generated {out} ({args.width}x{args.height})")


if __name__ == "__main__":
    main()
