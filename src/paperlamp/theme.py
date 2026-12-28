"""Colours, type and small drawing helpers shared by every kind of picture."""
from __future__ import annotations

import math
import re
from functools import lru_cache
from pathlib import Path

import skia

from . import mathtex

W, H = 1280, 720
STAGE = (56, 128, 1168, 424)          # x, y, w, h: where pictures may be drawn
FONTS = Path(__file__).parent / "fonts"

INK = 0xFF14121C          # background
INK2 = 0xFF1E1B2A         # cards
INK3 = 0xFF2C283B         # card edges
PAPER = 0xFFF4EFE6        # main text
SOFT = 0xFFB9B2C4         # secondary text
FAINT = 0xFF7C748C
LAMP = 0xFFFFC04D         # the lamp: only ever means "look here"
TONES = {
    "sky": 0xFF79C3FF, "mint": 0xFF7BE0B4, "coral": 0xFFFF8E80,
    "lilac": 0xFFC6A9FF, "lamp": LAMP, "grey": 0xFF9D95AD, "paper": PAPER,
}
TONE_NAMES = tuple(TONES)

_FILES = {
    "head": "BricolageGrotesque_700Bold.ttf", "headx": "BricolageGrotesque_800ExtraBold.ttf",
    "body": "AtkinsonHyperlegibleNext_400Regular.ttf", "semi": "AtkinsonHyperlegibleNext_600SemiBold.ttf",
    "bold": "AtkinsonHyperlegibleNext_700Bold.ttf", "ital": "AtkinsonHyperlegibleNext_400Regular_Italic.ttf",
    "mono": "AtkinsonHyperlegibleMono_600SemiBold.ttf",
}


@lru_cache(maxsize=None)
def face(name: str) -> skia.Typeface:
    if name == "math":
        import ziamath
        root = Path(ziamath.__file__).parent
        f = next(root.rglob("STIXTwoMath-Regular.ttf"))
    else:
        f = FONTS / _FILES[name]
    tf = skia.Typeface.MakeFromFile(str(f))
    if tf is None:
        raise RuntimeError(f"font file missing: {f}")
    return tf


@lru_cache(maxsize=None)
def font(name: str, size: float) -> skia.Font:
    f = skia.Font(face(name), size)
    f.setSubpixel(True)
    f.setEdging(skia.Font.Edging.kAntiAlias)
    return f


@lru_cache(maxsize=8192)
def _has(name: str, ch: str) -> bool:
    return face(name).unicharToGlyph(ord(ch)) != 0


def runs(text: str, name: str):
    """Split text where the main font has no glyph (Greek, ≤, ∈ ...) and the maths font does."""
    out, cur, curf = [], "", name
    for ch in text:
        f = name if ch == " " or _has(name, ch) else "math"
        if f != curf and cur:
            out.append((cur, curf))
            cur = ""
        curf = f
        cur += ch
    if cur:
        out.append((cur, curf))
    return out


@lru_cache(maxsize=16384)
def text_w(text: str, name: str, size: float) -> float:
    return sum(font(f, size).measureText(t) for t, f in runs(text, name))


def with_alpha(color: int, a: float) -> int:
    base = (color >> 24) & 255
    return (max(0, min(255, round(base * a))) << 24) | (color & 0xFFFFFF)


def mix(a: int, b: int, t: float) -> int:
    t = max(0.0, min(1.0, t))
    out = 0
    for sh in (24, 16, 8, 0):
        x, y = (a >> sh) & 255, (b >> sh) & 255
        out |= round(x + (y - x) * t) << sh
    return out


def paint(color: int, stroke: float = 0, **kw) -> skia.Paint:
    p = skia.Paint(AntiAlias=True, Color=color)
    if stroke:
        p.setStyle(skia.Paint.kStroke_Style)
        p.setStrokeWidth(stroke)
        p.setStrokeCap(skia.Paint.kRound_Cap)
        p.setStrokeJoin(skia.Paint.kRound_Join)
    return p


def draw_text(c, text, x, y, name, size, color):
    for t, f in runs(text, name):
        ft = font(f, size)
        c.drawString(t, x, y, ft, paint(color))
        x += ft.measureText(t)
    return x


def rrect(c, x, y, w, h, r, color, stroke=0.0):
    c.drawRoundRect(skia.Rect.MakeXYWH(x, y, w, h), r, r, paint(color, stroke))


def ease(t: float) -> float:
    t = max(0.0, min(1.0, t))
    return 1 - (1 - t) ** 3


def smooth(t: float) -> float:
    t = max(0.0, min(1.0, t))
    return t * t * (3 - 2 * t)


def draw_math(c, box: mathtex.MathBox, x, y, color, groups=None, dim=0.0):
    """Draw typeset maths with its baseline at y. groups: name -> (tone colour, light 0..1)."""
    groups = groups or {}
    c.save()
    c.translate(x + box.ox, y)
    for g in box.glyphs:
        if g.group in groups:
            col, lit = groups[g.group]
            c.drawPath(g.path, paint(col if lit > 0 else with_alpha(col, 1 - dim)))
        else:
            c.drawPath(g.path, paint(with_alpha(color, 1 - dim)))
    c.restore()


class Rich:
    """Wrapped text that may hold $maths$ and *emphasis*."""

    def __init__(self, text: str, size: float, max_w: float, name="body", strong="bold",
                 line=1.28, align="left"):
        self.size, self.align, self.max_w, self.name, self.strong = size, align, max_w, name, strong
        self.lines, self.w, self.too_wide = [], 0.0, False
        words = []  # (kind, payload, width, space_before)
        parts = re.split(r"(\$[^$]+\$)", str(text))
        glue = True
        strong_on = False
        for part in parts:
            if len(part) > 2 and part[0] == part[-1] == "$":
                b = mathtex.typeset(part[1:-1], round(size * 1.04, 1))
                words.append(("math", b, b.width, glue))
                glue = False
                continue
            for i, chunk in enumerate(re.split(r"(\s+|\*)", part)):
                if not chunk:
                    continue
                if chunk == "*":
                    strong_on = not strong_on
                elif chunk.isspace():
                    glue = True
                else:
                    nm = strong if strong_on else name
                    words.append(("strong" if strong_on else "text", chunk, text_w(chunk, nm, size), glue))
                    glue = False
        space = text_w(" ", name, size)
        cur, cur_w = [], 0.0
        i = 0
        while i < len(words):
            # keep things with no space between them together ("$x$," stays on one line)
            j = i + 1
            while j < len(words) and not words[j][3]:
                j += 1
            unit = words[i:j]
            uw = sum(u[2] for u in unit)
            if uw > max_w + 0.5:
                self.too_wide = True
            gap = space if cur else 0
            if cur and cur_w + gap + uw > max_w:
                self.lines.append((cur, cur_w))
                cur, cur_w, gap = [], 0.0, 0
            for k, u in enumerate(unit):
                cur.append((u[0], u[1], cur_w + (gap if k == 0 else 0)))
                cur_w += (gap if k == 0 else 0) + u[2]
            i = j
        if cur:
            self.lines.append((cur, cur_w))
        self.w = max((w for _, w in self.lines), default=0)
        self.lh = []
        for ln, _ in self.lines:
            up, dn = size * 0.78, size * 0.24
            for k, v, _x in ln:
                if k == "math":
                    up, dn = max(up, -v.top + 2), max(dn, v.bottom + 2)
            pad = size * (line - 1.02)
            self.lh.append((up + pad / 2, dn + pad / 2))
        self.h = sum(a + b for a, b in self.lh)

    def draw(self, c, x, y, color, strong_color=None, alpha=1.0):
        yy = y
        for (ln, w), (up, dn) in zip(self.lines, self.lh):
            base = yy + up
            x0 = x + ((self.max_w - w) / 2 if self.align == "center" else self.max_w - w if self.align == "right" else 0)
            for kind, v, dx in ln:
                if kind == "math":
                    draw_math(c, v, x0 + dx, base, with_alpha(color, alpha))
                elif kind == "strong":
                    draw_text(c, v, x0 + dx, base, self.strong, self.size, with_alpha(strong_color or color, alpha))
                else:
                    draw_text(c, v, x0 + dx, base, self.name, self.size, with_alpha(color, alpha))
            yy += up + dn


def fit(text, max_w, max_h, size, min_size, name="body", strong="bold", align="left", line=1.28):
    """The largest type that fits the box; .overflow says that even the smallest did not."""
    s = size
    while True:
        r = Rich(text, s, max_w, name, strong, line, align)
        ok = r.h <= max_h + 0.5 and not r.too_wide
        if ok or s <= min_size:
            r.overflow = not ok
            return r
        s = max(min_size, s - 1.5)


def arrow_head(c, x, y, ang, size, color):
    b = skia.PathBuilder()
    b.moveTo(x, y)
    b.lineTo(x - size * math.cos(ang - 0.45), y - size * math.sin(ang - 0.45))
    b.lineTo(x - size * math.cos(ang + 0.45), y - size * math.sin(ang + 0.45))
    b.close()
    c.drawPath(b.detach(), paint(color))
