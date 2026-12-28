"""Typeset LaTeX maths without a LaTeX installation.

ziamath (pure Python) turns LaTeX into vector outlines; this module turns those outlines
into drawable glyphs, and keeps track of which glyphs belong to a \\hl{name}{...} group so
a scene can light up one part of an equation.
"""
from __future__ import annotations

import re
import warnings
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from functools import lru_cache

import skia
import ziafont
import ziamath

ziafont.config.svg2 = False


class MathError(ValueError):
    """The LaTeX could not be typeset."""


_NUM = re.compile(r"[-+]?(?:\d*\.\d+|\d+\.?)(?:[eE][-+]?\d+)?")
_CMD = re.compile(r"([MmLlHhVvQqCcZz])([^MmLlHhVvQqCcZz]*)")

# Things people write in papers that the typesetter does not know, and safe equivalents.
_REWRITES = [
    (re.compile(r"\\(?:nonumber|notag|displaystyle|textstyle|scriptstyle|limits|nolimits|allowbreak)(?![a-zA-Z])"), " "),
    (re.compile(r"\\(?:label|tag\*?)\{[^{}]*\}"), " "),
    (re.compile(r"\\(?:bm|boldsymbol|pmb)(?![a-zA-Z])"), r"\\mathbf"),
    (re.compile(r"\\(?:textnormal|textup|mbox|textrm|textsc)(?![a-zA-Z])"), r"\\text"),
    (re.compile(r"\\mathds(?![a-zA-Z])"), r"\\mathbb"),
    (re.compile(r"\\(?:dfrac|tfrac)(?![a-zA-Z])"), r"\\frac"),
    (re.compile(r"\\argmax(?![a-zA-Z])"), r"\\operatorname{arg\\,max}"),
    (re.compile(r"\\argmin(?![a-zA-Z])"), r"\\operatorname{arg\\,min}"),
    (re.compile(r"\\coloneqq(?![a-zA-Z])"), ":="),
]
_BANNED = re.compile(r"\\(?:input|include|write|openin|openout|read|def|edef|gdef|let|newcommand|renewcommand|"
                     r"href|url|includegraphics|catcode|csname|special|immediate|usepackage)(?![a-zA-Z])")


@dataclass
class Glyph:
    path: skia.Path
    group: str | None
    box: tuple  # x0, y0, x1, y1


@dataclass
class MathBox:
    glyphs: list = field(default_factory=list)
    width: float = 0.0
    top: float = 0.0      # negative: height above the baseline
    bottom: float = 0.0   # positive: depth below the baseline
    ox: float = 0.0       # draw the outlines shifted right by this much

    @property
    def height(self):
        return self.bottom - self.top

    def group_box(self, name):
        bs = [g.box for g in self.glyphs if g.group == name]
        if not bs:
            return None
        return (min(b[0] for b in bs), min(b[1] for b in bs), max(b[2] for b in bs), max(b[3] for b in bs))


def _path(d: str) -> skia.Path:
    b = skia.PathBuilder()
    x = y = sx = sy = 0.0
    for cmd, args in _CMD.findall(d):
        n = [float(v) for v in _NUM.findall(args)]
        rel = cmd.islower()
        c = cmd.upper()
        if c == "Z":
            b.close()
            x, y = sx, sy
            continue
        step = {"M": 2, "L": 2, "H": 1, "V": 1, "Q": 4, "C": 6}[c]
        for i in range(0, len(n) - step + 1, step):
            a = n[i:i + step]
            if c == "H":
                x = x + a[0] if rel else a[0]
                b.lineTo(x, y)
                continue
            if c == "V":
                y = y + a[0] if rel else a[0]
                b.lineTo(x, y)
                continue
            if rel:
                a = [v + (x if k % 2 == 0 else y) for k, v in enumerate(a)]
            if c == "M" and i == 0:
                b.moveTo(*a)
                sx, sy = a
            elif c in "ML":
                b.lineTo(*a)
            elif c == "Q":
                b.quadTo(*a)
            else:
                b.cubicTo(*a)
            x, y = a[-2], a[-1]
    return b.detach()


def _balanced(s: str, i: int) -> int:
    """Index just past the brace group that opens at s[i]."""
    if i >= len(s) or s[i] != "{":
        raise MathError("\\hl needs two brace groups: \\hl{name}{maths}")
    depth = 0
    for j in range(i, len(s)):
        if s[j] == "{" and (j == 0 or s[j - 1] != "\\"):
            depth += 1
        elif s[j] == "}" and s[j - 1] != "\\":
            depth -= 1
            if depth == 0:
                return j + 1
    raise MathError("unbalanced braces")


def expand_groups(tex: str) -> tuple[str, dict]:
    """Replace \\hl{name}{x} by a unique colour, so the glyphs can be found again later."""
    groups: dict[str, str] = {}
    while True:
        i = tex.find("\\hl{")
        if i < 0:
            return tex, groups
        a = _balanced(tex, i + 3)
        name = tex[i + 4:a - 1].strip()
        b = _balanced(tex, a)
        if "\\hl{" in tex[a + 1:b - 1]:
            raise MathError("\\hl groups cannot be nested")
        colour = next((k for k, v in groups.items() if v == name), None) or f"#0102{len(groups) + 3:02x}"
        groups[colour] = name
        tex = tex[:i] + "{\\color{%s}{%s}}" % (colour, tex[a + 1:b - 1]) + tex[b:]


def strip_groups(tex: str) -> str:
    """The same LaTeX with the \\hl markers taken out (used to compare with the paper)."""
    while "\\hl{" in tex:
        i = tex.find("\\hl{")
        a = _balanced(tex, i + 3)
        b = _balanced(tex, a)
        tex = tex[:i] + "{" + tex[a + 1:b - 1] + "}" + tex[b:]
    return tex


@lru_cache(maxsize=512)
def typeset(tex: str, size: float = 40.0) -> MathBox:
    if len(tex) > 1200:
        raise MathError("equation is too long to show")
    if _BANNED.search(tex):
        raise MathError("that LaTeX command is not allowed here")
    src = tex.strip().strip("$")
    for pat, rep in _REWRITES:
        src = pat.sub(rep, src)
    src, groups = expand_groups(src)
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            m = ziamath.Latex(src, size=size)
            ml = m.mathmlstr()
            svg = m.svg()
    except Exception as e:  # the typesetter raises many different kinds
        raise MathError(f"cannot typeset this LaTeX ({type(e).__name__}: {str(e)[:80]})") from None
    left = re.findall(r"\\[a-zA-Z]+", re.sub(r"<[^>]*>", " ", ml))
    if left:
        raise MathError("unknown LaTeX command: " + ", ".join(sorted(set(left))[:4]))
    box = MathBox()
    for el in ET.fromstring(svg).iter():
        tag = el.tag.split("}")[-1]
        if tag == "path":
            p = _path(el.get("d", ""))
        elif tag == "rect":
            x, y, w, h = (float(el.get(k, 0)) for k in ("x", "y", "width", "height"))
            if w <= 0 or h <= 0:
                continue
            pb = skia.PathBuilder()
            pb.addRect(skia.Rect.MakeXYWH(x, y, w, h))
            p = pb.detach()
        else:
            continue
        r = p.computeTightBounds()
        if r.isEmpty():
            continue
        box.glyphs.append(Glyph(p, groups.get(el.get("fill")), (r.left(), r.top(), r.right(), r.bottom())))
    if not box.glyphs:
        raise MathError("nothing to show")
    x0 = min(g.box[0] for g in box.glyphs)
    box.ox = -x0
    for g in box.glyphs:
        g.box = (g.box[0] - x0, g.box[1], g.box[2] - x0, g.box[3])
    box.width = max(g.box[2] for g in box.glyphs)
    box.top = min(g.box[1] for g in box.glyphs)
    box.bottom = max(g.box[3] for g in box.glyphs)
    return box

