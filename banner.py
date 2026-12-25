#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.10"
# dependencies = [
#     "fonttools>=4.50",
#     "uharfbuzz>=0.39",
# ]
# ///
"""Script used to generate PackOBF's repository banners
"""

from __future__ import annotations

import argparse
import ctypes
import ctypes.util
import html
import os
import shutil
import subprocess
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

# ---------------------------------------------------------------------------
# Editable configuration
# ---------------------------------------------------------------------------
WIDTH = 1000
HEIGHT = 300
CORNER_RADIUS = 24
BACKGROUND_COLOR = "#071526"

BORDER_COLOR = "#ffffff"
BORDER_OPACITY = 0.14
BORDER_WIDTH = 1.5

TEXT = "PackOBF"
GRADIENT_LEFT = "#FFFFFF"
GRADIENT_RIGHT = "#77b3ff"

# Title typography (matching profile-picture.py).
FONT_FAMILY = "Noto Serif Display"
FONT_WEIGHT = "ExtraBold"
FONT_FILE: str | None = None

# Set FONT_SIZE to a number (in pt) for a fixed size, or None to auto-fit to canvas width.
FONT_SIZE: float | None = None
MAX_TEXT_WIDTH_RATIO = 0.62
MAX_TEXT_WIDTH_RATIO_WITH_SUBTITLE = 0.56
# Default tracking matches profile-picture.py's -1.5pt at its 1024px auto-fit size (~140.51pt).
DEFAULT_LETTER_SPACING_EM = -2.0 / 187.347
LETTER_SPACING: float | None = None  # Explicit tracking in pt (None = proportional default)

# Optional subtitle badge configuration.
SUBTITLE: str | None = None
SUBTITLE_UPPERCASE = True
SUBTITLE_FONT_FAMILY = "Noto Sans"
SUBTITLE_FONT_WEIGHT = "Bold"
SUBTITLE_FONT_FILE: str | None = None
SUBTITLE_FONT_SIZE = 22.5  # In pt (30px at 96 DPI)
SUBTITLE_LETTER_SPACING_EM = 0.10
SUBTITLE_LETTER_SPACING: float | None = None  # Explicit tracking in pt (None = 0.10 em)
SUBTITLE_TEXT_COLOR = "#ffffff"
SUBTITLE_BG_COLOR = "#0b1e36"
SUBTITLE_BG_OPACITY = 1.0
SUBTITLE_BORDER_WIDTH = 3.0
SUBTITLE_GAP = 24.0
SUBTITLE_PADDING_X_EM = 0.85
SUBTITLE_BADGE_HEIGHT_EM = 1.65
SUBTITLE_MIN_PAD_Y_EM = 0.36
SUBTITLE_RADIUS_RATIO = 0.24
MAX_SUBTITLE_WIDTH_RATIO = 0.86

OUTPUT_FILE = Path(__file__).resolve().parent / "banner.svg"

PT_TO_PX = 96.0 / 72.0

GOOGLE_FONTS_VF_URLS: dict[str, tuple[str, str]] = {
    "noto serif display": (
        "NotoSerifDisplay[wdth,wght].ttf",
        "https://raw.githubusercontent.com/google/fonts/main/ofl/notoserifdisplay/NotoSerifDisplay%5Bwdth%2Cwght%5D.ttf",
    ),
    "noto sans": (
        "NotoSans[wdth,wght].ttf",
        "https://raw.githubusercontent.com/google/fonts/main/ofl/notosans/NotoSans%5Bwdth%2Cwght%5D.ttf",
    ),
}

WEIGHT_MAP: dict[str, int] = {
    "thin": 100,
    "extralight": 200,
    "ultralight": 200,
    "light": 300,
    "regular": 400,
    "normal": 400,
    "medium": 500,
    "semibold": 600,
    "demibold": 600,
    "bold": 700,
    "extrabold": 800,
    "ultrabold": 800,
    "black": 900,
    "heavy": 900,
}

WIDTH_MAP: dict[str, float] = {
    "extracondensed": 62.5,
    "condensed": 75.0,
    "semicondensed": 87.5,
    "normal": 100.0,
}


def fmt(value: float) -> str:
    """Format a float cleanly with up to 2 decimal places and no trailing zeros."""
    s = f"{value:.2f}"
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    return "0" if s == "-0" else s


def normalize_hex(color: str) -> str:
    value = color.strip().lstrip("#")
    if len(value) == 3:
        value = "".join(ch * 2 for ch in value)
    if len(value) != 6 or any(ch not in "0123456789abcdefABCDEF" for ch in value):
        raise ValueError(f"Expected a 6-digit hex color, got {color!r}")
    return f"#{value.lower()}"


# ---------------------------------------------------------------------------
# Backend detection
# ---------------------------------------------------------------------------
def has_pangocairo() -> bool:
    try:
        import cairo  # noqa: F401
        import gi

        gi.require_version("Pango", "1.0")
        gi.require_version("PangoCairo", "1.0")
        from gi.repository import Pango, PangoCairo  # noqa: F401

        return True
    except Exception:
        return False


def has_fonttools() -> bool:
    try:
        import fontTools  # noqa: F401
        import uharfbuzz  # noqa: F401

        return True
    except Exception:
        return False


# ---------------------------------------------------------------------------
# PangoCairo backend (matches profile-picture.py)
# ---------------------------------------------------------------------------
def _register_font_file_fc(font_path: str) -> None:
    path = Path(font_path).expanduser().resolve()
    if not path.is_file():
        raise FileNotFoundError(f"Font file not found: {path}")
    lib_name = ctypes.util.find_library("fontconfig") or "libfontconfig.so.1"
    fc = ctypes.CDLL(lib_name)
    fc.FcConfigAppFontAddFile.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
    fc.FcConfigAppFontAddFile.restype = ctypes.c_int
    if not fc.FcConfigAppFontAddFile(None, str(path).encode("utf-8")):
        raise RuntimeError(f"Fontconfig failed to load font file: {path}")


class PangoCairoShaper:
    def __init__(self) -> None:
        import cairo
        import gi

        gi.require_version("Pango", "1.0")
        gi.require_version("PangoCairo", "1.0")
        from gi.repository import Pango, PangoCairo

        self.cairo = cairo
        self.Pango = Pango
        self.PangoCairo = PangoCairo

        self.surface = cairo.RecordingSurface(cairo.CONTENT_ALPHA, None)
        self.ctx = cairo.Context(self.surface)
        self.font_options = cairo.FontOptions()
        self.font_options.set_antialias(cairo.ANTIALIAS_GRAY)
        self.font_options.set_hint_style(cairo.HINT_STYLE_NONE)
        self.font_options.set_hint_metrics(cairo.HINT_METRICS_OFF)
        self.ctx.set_font_options(self.font_options)
        self._registered: set[str] = set()

    def _ensure_font_file(self, font_file: str | None) -> None:
        if font_file:
            resolved = str(Path(font_file).expanduser().resolve())
            if resolved not in self._registered:
                _register_font_file_fc(resolved)
                self._registered.add(resolved)

    def _build_layout(
        self,
        text: str,
        font_family: str,
        font_weight: str,
        font_size_pt: float,
        letter_spacing_pt: float,
    ):
        layout = self.PangoCairo.create_layout(self.ctx)
        self.PangoCairo.context_set_font_options(layout.get_context(), self.font_options)
        font_spec = f"{font_family} {font_weight}".strip()
        desc = self.Pango.FontDescription(font_spec)
        desc.set_size(int(round(font_size_pt * self.Pango.SCALE)))
        layout.set_font_description(desc)

        if letter_spacing_pt != 0:
            attrs = self.Pango.AttrList()
            attrs.insert(
                self.Pango.attr_letter_spacing_new(int(round(letter_spacing_pt * self.Pango.SCALE)))
            )
            layout.set_attributes(attrs)

        layout.set_text(text, -1)
        layout.context_changed()
        return layout

    def _ink_bounds(self, layout) -> tuple[float, float, float, float]:
        ink, _ = layout.get_extents()
        scale = float(self.Pango.SCALE)
        return ink.x / scale, ink.y / scale, ink.width / scale, ink.height / scale

    def measure(
        self,
        text: str,
        font_family: str,
        font_weight: str,
        font_file: str | None,
        font_size_pt: float,
        letter_spacing_pt: float | None,
        letter_spacing_em: float,
    ) -> tuple[float, float, float, float]:
        self._ensure_font_file(font_file)
        sp_pt = (
            letter_spacing_pt if letter_spacing_pt is not None else font_size_pt * letter_spacing_em
        )
        layout = self._build_layout(text, font_family, font_weight, font_size_pt, sp_pt)
        return self._ink_bounds(layout)

    def fit_font_size(
        self,
        text: str,
        font_family: str,
        font_weight: str,
        font_file: str | None,
        target_width: float,
        letter_spacing_pt: float | None,
        letter_spacing_em: float,
    ) -> float:
        size = 100.0
        for _ in range(4):
            _, _, w, _ = self.measure(
                text, font_family, font_weight, font_file, size, letter_spacing_pt, letter_spacing_em
            )
            if w <= 0:
                return size
            size *= target_width / w
        return size

    def path_at(
        self,
        text: str,
        font_family: str,
        font_weight: str,
        font_file: str | None,
        font_size_pt: float,
        letter_spacing_pt: float | None,
        letter_spacing_em: float,
        origin_x: float,
        origin_y: float,
    ) -> str:
        self._ensure_font_file(font_file)
        sp_pt = (
            letter_spacing_pt if letter_spacing_pt is not None else font_size_pt * letter_spacing_em
        )
        layout = self._build_layout(text, font_family, font_weight, font_size_pt, sp_pt)

        self.ctx.new_path()
        self.ctx.move_to(origin_x, origin_y)
        self.PangoCairo.layout_path(self.ctx, layout)

        cairo = self.cairo
        parts: list[str] = []
        for path_type, points in self.ctx.copy_path():
            if path_type == cairo.PATH_MOVE_TO:
                parts.append(f"M{fmt(points[0])} {fmt(points[1])}")
            elif path_type == cairo.PATH_LINE_TO:
                parts.append(f"L{fmt(points[0])} {fmt(points[1])}")
            elif path_type == cairo.PATH_CURVE_TO:
                parts.append(
                    f"C{fmt(points[0])} {fmt(points[1])} "
                    f"{fmt(points[2])} {fmt(points[3])} "
                    f"{fmt(points[4])} {fmt(points[5])}"
                )
            elif path_type == cairo.PATH_CLOSE_PATH:
                parts.append("Z")
        self.ctx.new_path()
        return "".join(parts)


# ---------------------------------------------------------------------------
# FontTools + HarfBuzz backend (portable fallback)
# ---------------------------------------------------------------------------
def _font_cache_dir() -> Path:
    base = Path(os.environ.get("XDG_CACHE_HOME") or (Path.home() / ".cache"))
    cache = base / "packobf-banner-fonts"
    cache.mkdir(parents=True, exist_ok=True)
    return cache


def _parse_style(font_family: str, font_weight: str) -> tuple[str, int, float]:
    """Extract canonical base family name, numeric weight, and width axis value."""
    tokens = f"{font_family} {font_weight}".split()
    weight = 400
    width = 100.0
    kept: list[str] = []
    for tok in tokens:
        low = tok.lower()
        if low in WEIGHT_MAP:
            weight = WEIGHT_MAP[low]
        elif low in WIDTH_MAP:
            width = WIDTH_MAP[low]
        else:
            kept.append(tok)
    return " ".join(kept), weight, width


def _resolve_font_path(font_family: str, font_weight: str, font_file: str | None) -> Path:
    if font_file:
        path = Path(font_file).expanduser().resolve()
        if not path.is_file():
            raise FileNotFoundError(f"Font file not found: {path}")
        return path

    base_family, weight, width = _parse_style(font_family, font_weight)

    # 1. Try Fontconfig (`fc-match`) if available on the host system.
    if shutil.which("fc-match"):
        pattern = f"{font_family}:weight={weight}"
        res = subprocess.run(
            ["fc-match", "-f", "%{family}\t%{file}\n", pattern],
            capture_output=True,
            text=True,
            check=False,
        )
        if res.returncode == 0 and "\t" in res.stdout:
            matched_family, matched_file = res.stdout.strip().split("\t", 1)
            candidate = Path(matched_file)
            if candidate.is_file() and base_family.lower() in matched_family.lower():
                return candidate

    # 2. Download and instantiate known Google Fonts into local user cache.
    key = base_family.lower()
    if key in GOOGLE_FONTS_VF_URLS:
        from fontTools.ttLib import TTFont
        from fontTools.varLib.instancer import instantiateVariableFont

        vf_name, url = GOOGLE_FONTS_VF_URLS[key]
        cache_dir = _font_cache_dir()
        vf_path = cache_dir / vf_name
        if not vf_path.is_file():
            tmp_path = vf_path.with_suffix(".tmp")
            urllib.request.urlretrieve(url, tmp_path)
            tmp_path.replace(vf_path)

        inst_name = f"{key.replace(' ', '_')}_wght{weight}_wdth{int(round(width))}.ttf"
        inst_path = cache_dir / inst_name
        if not inst_path.is_file():
            vf = TTFont(vf_path)
            axes = {a.axisTag for a in vf["fvar"].axes} if "fvar" in vf else set()
            coords: dict[str, float] = {}
            if "wght" in axes:
                coords["wght"] = float(weight)
            if "wdth" in axes:
                coords["wdth"] = float(width)
            inst = instantiateVariableFont(vf, coords) if coords else vf
            inst.save(inst_path)
        return inst_path

    raise FileNotFoundError(
        f"Could not locate font '{font_family} {font_weight}'. "
        "Install the font locally or pass --font-file / --subtitle-font-file."
    )


class FontToolsShaper:
    def __init__(self) -> None:
        import uharfbuzz as hb
        from fontTools.pens.boundsPen import BoundsPen
        from fontTools.pens.svgPathPen import SVGPathPen
        from fontTools.pens.transformPen import TransformPen
        from fontTools.ttLib import TTFont

        self.hb = hb
        self.TTFont = TTFont
        self.BoundsPen = BoundsPen
        self.SVGPathPen = SVGPathPen
        self.TransformPen = TransformPen
        self._font_cache: dict[Path, tuple] = {}

    def _load(self, font_family: str, font_weight: str, font_file: str | None):
        path = _resolve_font_path(font_family, font_weight, font_file)
        if path not in self._font_cache:
            tt = self.TTFont(path)
            upem = float(tt["head"].unitsPerEm)
            gs = tt.getGlyphSet()
            hb_font = self.hb.Font(self.hb.Face(self.hb.Blob.from_file_path(str(path))))
            self._font_cache[path] = (tt, upem, gs, hb_font)
        return self._font_cache[path]

    def _shape(self, hb_font, text: str):
        buf = self.hb.Buffer()
        buf.add_str(text)
        buf.guess_segment_properties()
        self.hb.shape(hb_font, buf)
        return list(buf.glyph_infos), list(buf.glyph_positions)

    def measure(
        self,
        text: str,
        font_family: str,
        font_weight: str,
        font_file: str | None,
        font_size_pt: float,
        letter_spacing_pt: float | None,
        letter_spacing_em: float,
    ) -> tuple[float, float, float, float]:
        tt, upem, gs, hb_font = self._load(font_family, font_weight, font_file)
        infos, positions = self._shape(hb_font, text)
        font_px = font_size_pt * PT_TO_PX
        scale = font_px / upem
        sp_px = (
            letter_spacing_pt * PT_TO_PX
            if letter_spacing_pt is not None
            else font_px * letter_spacing_em
        )

        bp = self.BoundsPen(gs)
        cx = 0.0
        for info, pos in zip(infos, positions):
            gname = tt.getGlyphName(info.codepoint)
            tx = cx + pos.x_offset * scale
            ty = -pos.y_offset * scale
            tp = self.TransformPen(bp, (scale, 0, 0, -scale, tx, ty))
            gs[gname].draw(tp)
            cx += pos.x_advance * scale + sp_px

        if bp.bounds is None:
            return 0.0, 0.0, 0.0, 0.0
        x0, y0, x1, y1 = bp.bounds
        return x0, y0, x1 - x0, y1 - y0

    def fit_font_size(
        self,
        text: str,
        font_family: str,
        font_weight: str,
        font_file: str | None,
        target_width: float,
        letter_spacing_pt: float | None,
        letter_spacing_em: float,
    ) -> float:
        size = 100.0
        for _ in range(4):
            _, _, w, _ = self.measure(
                text, font_family, font_weight, font_file, size, letter_spacing_pt, letter_spacing_em
            )
            if w <= 0:
                return size
            size *= target_width / w
        return size

    def path_at(
        self,
        text: str,
        font_family: str,
        font_weight: str,
        font_file: str | None,
        font_size_pt: float,
        letter_spacing_pt: float | None,
        letter_spacing_em: float,
        origin_x: float,
        origin_y: float,
    ) -> str:
        tt, upem, gs, hb_font = self._load(font_family, font_weight, font_file)
        infos, positions = self._shape(hb_font, text)
        font_px = font_size_pt * PT_TO_PX
        scale = font_px / upem
        sp_px = (
            letter_spacing_pt * PT_TO_PX
            if letter_spacing_pt is not None
            else font_px * letter_spacing_em
        )

        pen = self.SVGPathPen(gs, ntos=fmt)
        cx = origin_x
        for info, pos in zip(infos, positions):
            gname = tt.getGlyphName(info.codepoint)
            tx = cx + pos.x_offset * scale
            ty = origin_y - pos.y_offset * scale
            tp = self.TransformPen(pen, (scale, 0, 0, -scale, tx, ty))
            gs[gname].draw(tp)
            cx += pos.x_advance * scale + sp_px
        return pen.getCommands()


def create_shaper(backend: str):
    if backend == "pangocairo":
        return PangoCairoShaper()
    if backend == "fonttools":
        return FontToolsShaper()
    if backend != "auto":
        raise ValueError(f"Unknown backend: {backend!r}")
    if has_pangocairo():
        return PangoCairoShaper()
    if has_fonttools():
        return FontToolsShaper()
    raise RuntimeError(
        "No supported font shaping backend found. Install either PyCairo + PyGObject (PangoCairo) "
        "or run with `uv run banner.py` (fonttools + uharfbuzz)."
    )


# ---------------------------------------------------------------------------
# SVG banner builder
# ---------------------------------------------------------------------------
def build_banner_svg(
    *,
    width: int = WIDTH,
    height: int = HEIGHT,
    corner_radius: float = CORNER_RADIUS,
    bg_color: str = BACKGROUND_COLOR,
    border_color: str = BORDER_COLOR,
    border_opacity: float = BORDER_OPACITY,
    border_width: float = BORDER_WIDTH,
    text: str = TEXT,
    gradient_left: str = GRADIENT_LEFT,
    gradient_right: str = GRADIENT_RIGHT,
    font_family: str = FONT_FAMILY,
    font_weight: str = FONT_WEIGHT,
    font_file: str | None = FONT_FILE,
    font_size: float | None = FONT_SIZE,
    max_text_width_ratio: float | None = None,
    letter_spacing: float | None = LETTER_SPACING,
    subtitle: str | None = SUBTITLE,
    subtitle_uppercase: bool = SUBTITLE_UPPERCASE,
    subtitle_font_family: str = SUBTITLE_FONT_FAMILY,
    subtitle_font_weight: str = SUBTITLE_FONT_WEIGHT,
    subtitle_font_file: str | None = SUBTITLE_FONT_FILE,
    subtitle_font_size: float = SUBTITLE_FONT_SIZE,
    subtitle_letter_spacing: float | None = SUBTITLE_LETTER_SPACING,
    subtitle_text_color: str = SUBTITLE_TEXT_COLOR,
    subtitle_bg_color: str = SUBTITLE_BG_COLOR,
    subtitle_bg_opacity: float = SUBTITLE_BG_OPACITY,
    subtitle_border_width: float = SUBTITLE_BORDER_WIDTH,
    subtitle_gap: float = SUBTITLE_GAP,
    backend: str = "auto",
) -> str:
    shaper = create_shaper(backend)

    bg_hex = normalize_hex(bg_color)
    left_hex = normalize_hex(gradient_left)
    right_hex = normalize_hex(gradient_right)
    border_hex = normalize_hex(border_color)

    sub_text = subtitle.strip() if subtitle else ""
    if sub_text and subtitle_uppercase:
        sub_text = sub_text.upper()

    effective_width_ratio = (
        max_text_width_ratio
        if max_text_width_ratio is not None
        else (MAX_TEXT_WIDTH_RATIO_WITH_SUBTITLE if sub_text else MAX_TEXT_WIDTH_RATIO)
    )

    resolved_title_size = (
        font_size
        if font_size is not None
        else shaper.fit_font_size(
            text,
            font_family,
            font_weight,
            font_file,
            width * effective_width_ratio,
            letter_spacing,
            DEFAULT_LETTER_SPACING_EM,
        )
    )
    t_ink_x, t_ink_y, t_ink_w, t_ink_h = shaper.measure(
        text,
        font_family,
        font_weight,
        font_file,
        resolved_title_size,
        letter_spacing,
        DEFAULT_LETTER_SPACING_EM,
    )

    extra_defs: list[str] = []
    extra_body: list[str] = []

    if sub_text:
        sub_text_hex = normalize_hex(subtitle_text_color)
        sub_bg_hex = normalize_hex(subtitle_bg_color)

        resolved_sub_size = subtitle_font_size
        s_ink_x, s_ink_y, s_ink_w, s_ink_h = shaper.measure(
            sub_text,
            subtitle_font_family,
            subtitle_font_weight,
            subtitle_font_file,
            resolved_sub_size,
            subtitle_letter_spacing,
            SUBTITLE_LETTER_SPACING_EM,
        )
        sub_font_px = resolved_sub_size * PT_TO_PX
        pad_x = sub_font_px * SUBTITLE_PADDING_X_EM
        badge_w = s_ink_w + 2.0 * pad_x

        # Shrink subtitle proportionally if a long label would approach the banner edges.
        max_badge_w = width * MAX_SUBTITLE_WIDTH_RATIO
        if badge_w > max_badge_w and badge_w > 0:
            shrink = max_badge_w / badge_w
            resolved_sub_size *= shrink
            s_ink_x, s_ink_y, s_ink_w, s_ink_h = shaper.measure(
                sub_text,
                subtitle_font_family,
                subtitle_font_weight,
                subtitle_font_file,
                resolved_sub_size,
                subtitle_letter_spacing,
                SUBTITLE_LETTER_SPACING_EM,
            )
            sub_font_px = resolved_sub_size * PT_TO_PX
            pad_x = sub_font_px * SUBTITLE_PADDING_X_EM
            badge_w = s_ink_w + 2.0 * pad_x

        badge_h = max(
            sub_font_px * SUBTITLE_BADGE_HEIGHT_EM,
            s_ink_h + 2.0 * sub_font_px * SUBTITLE_MIN_PAD_Y_EM,
        )
        total_h = t_ink_h + subtitle_gap + badge_h
        top_y = (height - total_h) / 2.0

        t_origin_x = (width - t_ink_w) / 2.0 - t_ink_x
        t_origin_y = top_y - t_ink_y

        badge_x = (width - badge_w) / 2.0
        badge_y = top_y + t_ink_h + subtitle_gap
        badge_rx = badge_h * SUBTITLE_RADIUS_RATIO

        s_origin_x = badge_x + (badge_w - s_ink_w) / 2.0 - s_ink_x
        s_origin_y = badge_y + (badge_h - s_ink_h) / 2.0 - s_ink_y

        sub_path = shaper.path_at(
            sub_text,
            subtitle_font_family,
            subtitle_font_weight,
            subtitle_font_file,
            resolved_sub_size,
            subtitle_letter_spacing,
            SUBTITLE_LETTER_SPACING_EM,
            s_origin_x,
            s_origin_y,
        )

        extra_defs.append(
            '<linearGradient id="subtitle-border" x1="0" y1="0" x2="1" y2="0">'
            f'<stop offset="0" stop-color="{left_hex}"/>'
            f'<stop offset="1" stop-color="{right_hex}"/>'
            "</linearGradient>"
        )
        fill_opacity_attr = (
            f' fill-opacity="{fmt(subtitle_bg_opacity)}"' if subtitle_bg_opacity < 1.0 else ""
        )
        extra_body.append(
            f'<rect x="{fmt(badge_x)}" y="{fmt(badge_y)}" '
            f'width="{fmt(badge_w)}" height="{fmt(badge_h)}" rx="{fmt(badge_rx)}" '
            f'fill="{sub_bg_hex}"{fill_opacity_attr} '
            f'stroke="url(#subtitle-border)" stroke-width="{fmt(subtitle_border_width)}"/>'
        )
        extra_body.append(f'<path d="{sub_path}" fill="{sub_text_hex}"/>')
        svg_title = f"{text} — {sub_text}"
    else:
        t_origin_x = (width - t_ink_w) / 2.0 - t_ink_x
        t_origin_y = (height - t_ink_h) / 2.0 - t_ink_y
        svg_title = text

    title_path = shaper.path_at(
        text,
        font_family,
        font_weight,
        font_file,
        resolved_title_size,
        letter_spacing,
        DEFAULT_LETTER_SPACING_EM,
        t_origin_x,
        t_origin_y,
    )
    grad_x0 = t_origin_x + t_ink_x
    grad_x1 = grad_x0 + t_ink_w

    rx_attr = f' rx="{fmt(corner_radius)}"' if corner_radius > 0 else ""
    border_elem = ""
    if border_width > 0 and border_opacity > 0:
        half = border_width / 2.0
        border_elem = (
            f'<rect x="{fmt(half)}" y="{fmt(half)}" '
            f'width="{fmt(width - border_width)}" height="{fmt(height - border_width)}"'
            f'{rx_attr} fill="none" stroke="{border_hex}" '
            f'stroke-opacity="{fmt(border_opacity)}" stroke-width="{fmt(border_width)}"/>'
        )

    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}" role="img">'
        f"<title>{html.escape(svg_title)}</title>"
        "<defs>"
        f'<linearGradient id="title-fill" gradientUnits="userSpaceOnUse" '
        f'x1="{fmt(grad_x0)}" y1="0" x2="{fmt(grad_x1)}" y2="0">'
        f'<stop offset="0" stop-color="{left_hex}"/>'
        f'<stop offset="1" stop-color="{right_hex}"/>'
        "</linearGradient>"
        f"{''.join(extra_defs)}"
        "</defs>"
        f'<rect width="{width}" height="{height}"{rx_attr} fill="{bg_hex}"/>'
        f'<path d="{title_path}" fill="url(#title-fill)"/>'
        f"{''.join(extra_body)}"
        f"{border_elem}"
        "</svg>"
    )

    ET.fromstring(svg)
    return svg


def render_banner(output_path: Path, **kwargs) -> Path:
    svg = build_banner_svg(**kwargs)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(svg, encoding="utf-8")
    return output_path


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Generate a PackOBF SVG banner.")
    parser.add_argument("--width", type=int, default=WIDTH, help="Canvas width in px")
    parser.add_argument("--height", type=int, default=HEIGHT, help="Canvas height in px")
    parser.add_argument("--radius", type=float, default=CORNER_RADIUS, help="Corner radius in px")
    parser.add_argument("--bg", default=BACKGROUND_COLOR, help="Background hex color")
    parser.add_argument("--border-color", default=BORDER_COLOR, help="Outer border hex color")
    parser.add_argument(
        "--border-opacity", type=float, default=BORDER_OPACITY, help="Outer border opacity (0-1)"
    )
    parser.add_argument(
        "--border-width", type=float, default=BORDER_WIDTH, help="Outer border stroke width (0 to disable)"
    )
    parser.add_argument("--text", default=TEXT, help="Title text to render")
    parser.add_argument("--left", default=GRADIENT_LEFT, help="Left gradient hex color")
    parser.add_argument("--right", default=GRADIENT_RIGHT, help="Right gradient hex color")
    parser.add_argument("--font", default=FONT_FAMILY, help="Title font family name")
    parser.add_argument("--weight", default=FONT_WEIGHT, help="Title font weight/style")
    parser.add_argument("--font-file", default=FONT_FILE, help="Optional path to title .ttf/.otf")
    parser.add_argument(
        "--size", type=float, default=FONT_SIZE, help="Fixed title font size in pt (default: auto-fit)"
    )
    parser.add_argument(
        "--width-ratio",
        type=float,
        default=None,
        help="Auto-fit title width ratio (default: 0.62, or 0.56 with subtitle)",
    )
    parser.add_argument(
        "--spacing",
        type=float,
        default=LETTER_SPACING,
        help="Title letter spacing in pt (default: proportional to profile-picture.py)",
    )

    sub = parser.add_argument_group("subtitle badge")
    sub.add_argument(
        "--subtitle", default=SUBTITLE, help="Optional subtitle badge text (e.g. PLUGIN)"
    )
    sub.add_argument(
        "--no-subtitle-uppercase",
        action="store_true",
        help="Preserve subtitle letter casing instead of uppercasing",
    )
    sub.add_argument("--subtitle-font", default=SUBTITLE_FONT_FAMILY, help="Subtitle font family")
    sub.add_argument("--subtitle-weight", default=SUBTITLE_FONT_WEIGHT, help="Subtitle font weight")
    sub.add_argument(
        "--subtitle-font-file", default=SUBTITLE_FONT_FILE, help="Optional path to subtitle .ttf/.otf"
    )
    sub.add_argument(
        "--subtitle-size", type=float, default=SUBTITLE_FONT_SIZE, help="Subtitle font size in pt"
    )
    sub.add_argument(
        "--subtitle-spacing",
        type=float,
        default=SUBTITLE_LETTER_SPACING,
        help="Subtitle letter spacing in pt (default: 0.10 em)",
    )
    sub.add_argument(
        "--subtitle-color", default=SUBTITLE_TEXT_COLOR, help="Subtitle text hex color"
    )
    sub.add_argument(
        "--subtitle-bg", default=SUBTITLE_BG_COLOR, help="Subtitle badge background hex color"
    )
    sub.add_argument(
        "--subtitle-bg-opacity",
        type=float,
        default=SUBTITLE_BG_OPACITY,
        help="Subtitle badge background opacity (0-1)",
    )
    sub.add_argument(
        "--subtitle-border-width",
        type=float,
        default=SUBTITLE_BORDER_WIDTH,
        help="Subtitle badge border stroke width",
    )
    sub.add_argument(
        "--subtitle-gap", type=float, default=SUBTITLE_GAP, help="Vertical gap between title and badge"
    )

    parser.add_argument(
        "--backend",
        choices=("auto", "pangocairo", "fonttools"),
        default="auto",
        help="Font shaping backend (default: auto)",
    )
    parser.add_argument("-o", "--output", type=Path, default=OUTPUT_FILE, help="Output SVG path")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    out = render_banner(
        args.output,
        width=args.width,
        height=args.height,
        corner_radius=args.radius,
        bg_color=args.bg,
        border_color=args.border_color,
        border_opacity=args.border_opacity,
        border_width=args.border_width,
        text=args.text,
        gradient_left=args.left,
        gradient_right=args.right,
        font_family=args.font,
        font_weight=args.weight,
        font_file=args.font_file,
        font_size=args.size,
        max_text_width_ratio=args.width_ratio,
        letter_spacing=args.spacing,
        subtitle=args.subtitle,
        subtitle_uppercase=not args.no_subtitle_uppercase,
        subtitle_font_family=args.subtitle_font,
        subtitle_font_weight=args.subtitle_weight,
        subtitle_font_file=args.subtitle_font_file,
        subtitle_font_size=args.subtitle_size,
        subtitle_letter_spacing=args.subtitle_spacing,
        subtitle_text_color=args.subtitle_color,
        subtitle_bg_color=args.subtitle_bg,
        subtitle_bg_opacity=args.subtitle_bg_opacity,
        subtitle_border_width=args.subtitle_border_width,
        subtitle_gap=args.subtitle_gap,
        backend=args.backend,
    )
    print(f"Generated {out} ({args.width}x{args.height})")


if __name__ == "__main__":
    main()
