"""The kinds of picture a scene can use. The AI only fills in data; this code draws it.

Each kind builds a list of El (elements). An element has an id, a box, and a draw function
that gets a State: how far it has appeared, whether the lamp is on it, and tweened values.
"""
from __future__ import annotations

import ast
import math
import random
import re
from dataclasses import dataclass, field

import skia

from . import mathtex
from . import theme as T
from .theme import PAPER, SOFT, FAINT, INK, INK2, INK3, LAMP, TONES, STAGE

MIN_TEXT = 20
DIM = 0.58            # how far everything else steps back while the lamp is on something


class PictureError(ValueError):
    """The scene description cannot be drawn. The text says why, for the repair step."""


@dataclass
class State:
    p: float = 1.0      # appeared, eased 0..1
    f: float = 0.0      # lamp on it 0..1
    d: float = 0.0      # dimmed 0..1
    t: float = 0.0      # seconds since the picture started
    v: dict = field(default_factory=dict)   # tweened values

    @property
    def a(self):
        return self.p * (1 - DIM * self.d)


@dataclass
class El:
    id: str
    box: tuple                       # x, y, w, h
    draw: object                     # fn(canvas, State)
    needs: tuple = ()                # appears only once all of these have
    values: dict = field(default_factory=dict)   # starting values that "set" may change
    text: bool = True                # counts for the overlap check
    lamp: bool = True                # the lamp may shine on it
    follows: tuple = ()              # lit when any of these is lit


class Picture:
    def __init__(self, data: dict):
        self.d = data
        self.els: list[El] = []
        self.problems: list[str] = []
        self.build()
        self.ids = {e.id for e in self.els}

    def add(self, *a, **k):
        self.els.append(El(*a, **k))

    def fit(self, what, text, w, h, size, min_size=MIN_TEXT, **k):
        r = T.fit(text, w, h, size, min_size, **k)
        if r.overflow:
            self.problems.append(f'too much text in {what}: "{str(text)[:50]}". Shorten it.')
        return r

    def build(self):
        raise NotImplementedError


def tone(name, default="sky"):
    return TONES.get(name or default, TONES[default])


def need(cond, msg):
    if not cond:
        raise PictureError(msg)


def lst(d, key, lo, hi, what=None):
    v = d.get(key)
    need(isinstance(v, list) and lo <= len(v) <= hi, f'"{key}" must be a list of {lo} to {hi} {what or "items"}')
    return v


def num(v, what):
    need(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v), f"{what} must be a number")
    return float(v)


def fmt(v, dec, suffix=""):
    s = f"{v:,.{dec}f}"
    return s.replace("-", "−") + suffix


def auto_ids(items, prefix):
    seen = set()
    for i, it in enumerate(items):
        need(isinstance(it, dict), f"each {prefix} item must be an object")
        it["id"] = str(it.get("id") or f"{prefix}{i + 1}")
        need(it["id"] not in seen, f'id "{it["id"]}" is used twice')
        seen.add(it["id"])


# ---------------------------------------------------------------- statement
class Statement(Picture):
    def build(self):
        x, y, w, h = STAGE
        sub = self.d.get("sub")
        need(self.d.get("text"), 'statement needs "text"')
        r = self.fit("the statement", self.d["text"], w - 120, 250 if sub else 340, 58, 34, name="head", strong="head",
                     line=1.2)
        s = self.fit("the sub line", sub, w - 120, 110, 30, 22) if sub else None
        tot = r.h + (s.h + 26 if s else 0)
        y0 = y + (h - tot) / 2
        self.add("text", (x + 30, y0, r.w, r.h), lambda c, st: r.draw(c, x + 30, y0, PAPER, LAMP, st.a), lamp=False)
        if s:
            self.add("sub", (x + 30, y0 + r.h + 26, s.w, s.h),
                     lambda c, st: s.draw(c, x + 30, y0 + r.h + 26, SOFT, PAPER, st.a), lamp=False)


# ---------------------------------------------------------------- bullets
class Bullets(Picture):
    def build(self):
        x, y, w, h = STAGE
        items = lst(self.d, "items", 2, 5)
        auto_ids(items, "b")
        gap = 16
        ch = min(118, (h - gap * (len(items) - 1)) / len(items))
        y0 = y + (h - (ch * len(items) + gap * (len(items) - 1))) / 2
        for i, it in enumerate(items):
            need(it.get("text"), 'each bullet needs "text"')
            col = tone(it.get("tone"), ("sky", "mint", "coral", "lilac", "sky")[i])
            yy = y0 + i * (ch + gap)
            det = it.get("detail")
            r = self.fit(f'bullet {it["id"]}', it["text"], w - 150, ch * (0.5 if det else 0.86), 32, name="semi")
            s = self.fit(f'detail of {it["id"]}', det, w - 150, ch * 0.4, 24) if det else None

            def draw(c, st, r=r, s=s, yy=yy, col=col, i=i):
                T.rrect(c, x, yy, w, ch, 18, T.with_alpha(INK2, st.a))
                T.rrect(c, x, yy, w, ch, 18, T.with_alpha(T.mix(INK3, col, st.f), st.a), 2)
                T.draw_text(c, str(i + 1), x + 38, yy + ch / 2 + 14, "headx", 40, T.with_alpha(col, st.a))
                tot = r.h + (s.h + 4 if s else 0)
                yt = yy + (ch - tot) / 2
                r.draw(c, x + 104, yt, PAPER, col, st.a)
                if s:
                    s.draw(c, x + 104, yt + r.h + 4, SOFT, PAPER, st.a)
            self.add(it["id"], (x, yy, w, ch), draw)


# ---------------------------------------------------------------- compare
class Compare(Picture):
    def build(self):
        x, y, w, h = STAGE
        cols = lst(self.d, "columns", 2, 3, "columns")
        auto_ids(cols, "c")
        gap = 26
        cw = (w - gap * (len(cols) - 1)) / len(cols)
        made = []
        for i, co in enumerate(cols):
            col = tone(co.get("tone"), ("sky", "coral", "mint")[i])
            xx = x + i * (cw + gap)
            need(co.get("title"), 'each column needs "title"')
            ti = self.fit(f'title of {co["id"]}', co["title"], cw - 56, 76, 32, 22, name="head")
            pts = co.get("points") or []
            need(len(pts) <= 4, "at most 4 points in a column")
            each = (h - 40 - 90) / max(1, len(pts))
            rs = [self.fit(f'point in {co["id"]}', p, cw - 84, each - 12, 30 if len(cols) == 2 else 27) for p in pts]
            made.append((co, i, col, xx, ti, rs))
        H0 = min(h, max(m[4].h + 26 + 22 + sum(r.h + 18 for r in m[5]) + 18 for m in made))
        H0 = max(H0, 220)
        Y0 = y + (h - H0) / 2
        for co, i, col, xx, ti, rs in made:

            def draw(c, st, xx=xx, col=col, ti=ti, rs=rs):
                T.rrect(c, xx, Y0, cw, H0, 20, T.with_alpha(INK2, st.a))
                T.rrect(c, xx, Y0, cw, H0, 20, T.with_alpha(T.mix(INK3, col, st.f), st.a), 2)
                ti.draw(c, xx + 28, Y0 + 26, col, PAPER, st.a)
                yy = Y0 + 26 + ti.h + 22
                for r in rs:
                    c.drawCircle(xx + 36, yy + r.lh[0][0] * 0.66, 5, T.paint(T.with_alpha(col, st.a)))
                    r.draw(c, xx + 56, yy, PAPER, col, st.a)
                    yy += r.h + 18
            self.add(co["id"], (xx, Y0, cw, H0), draw)


# ---------------------------------------------------------------- equation
@dataclass
class _Ink:
    box: tuple


class Equation(Picture):
    def build(self):
        x, y, w, h = STAGE
        lines = self.d.get("lines") or ([{"id": "eq", "tex": self.d["tex"]}] if self.d.get("tex") else None)
        need(isinstance(lines, list) and 1 <= len(lines) <= 4, 'equation needs "tex", or "lines" with 1 to 4 lines')
        auto_ids(lines, "line")
        labels = self.d.get("labels") or []
        need(len(labels) <= 4, "at most 4 labels under an equation")
        lab_h = 128 if labels else 0
        room = h - lab_h - (46 if labels else 0)
        size = 62 if len(lines) == 1 else 50
        while True:
            try:
                boxes = [mathtex.typeset(str(ln.get("tex") or ""), size) for ln in lines]
            except mathtex.MathError as e:
                raise PictureError(f"equation: {e}") from None
            notes_w = 330 if any(ln.get("note") for ln in lines) else 0
            gap = size * 0.55
            tot = sum(b.height for b in boxes) + gap * (len(boxes) - 1)
            if (max(b.width for b in boxes) <= w - notes_w - 40 and tot <= room) or size <= 24:
                break
            size -= 2
        if max(b.width for b in boxes) > w - notes_w or tot > room:
            self.problems.append("equation is too large for the screen. Show a shorter part, or split it into lines.")
        groups = {g.group for b in boxes for g in b.glyphs if g.group}
        order = [lb.get("id") for lb in labels] + sorted(groups)
        self.gtone = {}
        for gname in order:
            if gname in groups and gname not in self.gtone:
                lb = next((q for q in labels if q.get("id") == gname), {})
                self.gtone[gname] = tone(lb.get("tone"), ("sky", "mint", "coral", "lilac")[len(self.gtone) % 4])
        for lb in labels:
            need(lb.get("id") in groups, f'label "{lb.get("id")}" has no matching \\hl{{{lb.get("id")}}}{{...}} in the equation')
        yy = y + (room - tot) / 2
        self.gpos, self._ink = {}, []
        lit = self.lit = {}           # filled in by the player: group -> light 0..1
        for ln, b in zip(lines, boxes):
            bx = x + (w - notes_w - b.width) / 2
            base = yy - b.top
            for gname in groups:
                gb = b.group_box(gname)
                if gb and gname not in self.gpos:
                    self.gpos[gname] = (bx + gb[0], base + gb[1], gb[2] - gb[0], gb[3] - gb[1])
            note = self.fit("equation note", ln["note"], notes_w - 30, b.height + gap, 25) if ln.get("note") else None

            def draw(c, st, b=b, bx=bx, base=base, note=note, yy=yy):
                anyl = max([lit.get(g, 0) for g in groups] or [0])
                gs = {g: (T.with_alpha(T.mix(PAPER, self.gtone[g], 0.35 + 0.65 * lit.get(g, 0) if anyl else 1.0),
                                       st.a * (1 - 0.35 * anyl * (1 - lit.get(g, 0)))), 1) for g in groups}
                # write the equation on, left to right
                c.save()
                if st.p < 1:
                    c.clipRect(skia.Rect.MakeXYWH(bx - 8, base + b.top - 12, (b.width + 16) * st.p, b.height + 24))
                T.draw_math(c, b, bx, base, T.with_alpha(PAPER, (1 - DIM * st.d) * (1 - 0.45 * anyl)), gs)
                c.restore()
                if note:
                    note.draw(c, x + w - notes_w + 30, yy + (b.height - note.h) / 2, SOFT, LAMP, st.a)
            for g in b.glyphs:
                self._ink.append(_Ink((bx + g.box[0], base + g.box[1], bx + g.box[2], base + g.box[3])))
            self.add(ln["id"], (bx, yy, b.width, b.height), draw, lamp=not groups)
            yy += b.height + gap
        if labels:
            lw = (w - 24 * (len(labels) - 1)) / len(labels)
            lw = min(lw, 420)
            tot_w = lw * len(labels) + 24 * (len(labels) - 1)
            labs = sorted(labels, key=lambda q: self.gpos[q["id"]][0] + self.gpos[q["id"]][2] / 2)
            ly = y + h - lab_h
            for i, lb in enumerate(labs):
                need(lb.get("text"), 'each label needs "text"')
                lx = x + (w - tot_w) / 2 + i * (lw + 24)
                r = self.fit(f'label {lb["id"]}', lb["text"], lw - 36, lab_h - 24, 27, name="semi")
                gx, gy, gw, gh = self.gpos[lb["id"]]
                col = self.gtone[lb["id"]]
                mid = gx + gw / 2
                clear = not any(q.box[1] > gy + gh - 4 and q.box[0] - 8 < mid + 40 and mid - 40 < q.box[2] + 8 for q in self._ink)

                def draw(c, st, r=r, lx=lx, col=col, gx=gx, gy=gy, gw=gw, gh=gh, clear=clear):
                    a = st.a
                    T.rrect(c, lx, ly, lw, lab_h, 16, T.with_alpha(INK2, a))
                    T.rrect(c, lx, ly, lw, lab_h, 16, T.with_alpha(T.mix(INK3, col, 0.4 + 0.6 * st.f), a), 2)
                    r.draw(c, lx + 18, ly + (lab_h - r.h) / 2, col, PAPER, a)
                    if not clear:      # a line would cross other symbols, so the shared colour does the job alone
                        return
                    x1, y1, x2, y2 = gx + gw / 2, gy + gh + 9, lx + lw / 2, ly - 3
                    pb = skia.PathBuilder()
                    pb.moveTo(x1, y1)
                    my = max(y1 + 6, y2 - 22)
                    pb.cubicTo(x1, my, x2, y1 + (y2 - y1) * 0.35, x2, y2)
                    c.drawPath(pb.detach(), T.paint(T.with_alpha(col, a * (0.35 + 0.5 * st.f)), 2.5))
                self.add(lb["id"], (lx, ly, lw, lab_h), draw, lamp=False)


# ---------------------------------------------------------------- deep maths: symbols, theorem, derivation
class Symbols(Picture):
    """What each letter means, before it is used."""

    def build(self):
        x, y, w, h = STAGE
        items = lst(self.d, "items", 2, 8, "symbols")
        auto_ids(items, "s")
        two = len(items) > 4
        nr = math.ceil(len(items) / 2) if two else len(items)
        cw = (w - 28) / 2 if two else w
        gap = 14
        ch = min(112, (h - gap * (nr - 1)) / nr)
        y0 = y + (h - ch * nr - gap * (nr - 1)) / 2
        boxes = []
        for it in items:
            size = 42.0
            while True:
                try:
                    b = mathtex.typeset(str(it.get("tex") or ""), size)
                except mathtex.MathError as e:
                    raise PictureError(f'symbol {it["id"]}: {e}') from None
                if (b.width <= cw * (0.46 if two else 0.4) and b.height <= ch - 16) or size <= 22:
                    break
                size -= 2
            if b.width > cw * 0.5:
                self.problems.append(f'symbol {it["id"]} is too wide. Use "equation" or "derivation" for long formulas.')
            boxes.append(b)
        for col in range(2 if two else 1):
            part = list(range(col * nr, min(len(items), (col + 1) * nr)))
            sw = max(boxes[i].width for i in part)
            for k, i in enumerate(part):
                it, b = items[i], boxes[i]
                X, Yy = x + col * (cw + 28), y0 + k * (ch + gap)
                tn = tone(it.get("tone"), ("sky", "mint", "coral", "lilac")[i % 4])
                need(it.get("text"), 'each symbol needs "text"')
                r = self.fit(f'meaning of {it["id"]}', it["text"], cw - sw - 88, ch - 14, 29)

                def draw(c, st, X=X, Yy=Yy, b=b, r=r, tn=tn, sw=sw):
                    T.rrect(c, X, Yy, cw, ch, 16, T.with_alpha(INK2, st.a))
                    T.rrect(c, X, Yy, cw, ch, 16, T.with_alpha(T.mix(INK3, tn, st.f), st.a), 2)
                    T.draw_math(c, b, X + 28 + (sw - b.width) / 2, Yy + (ch - b.height) / 2 - b.top, T.with_alpha(tn, st.a))
                    r.draw(c, X + sw + 60, Yy + (ch - r.h) / 2, PAPER, tn, st.a)
                self.add(it["id"], (X, Yy, cw, ch), draw)


class Theorem(Picture):
    """A definition, assumption, lemma, proposition or theorem, set out as: given this, then that."""

    def build(self):
        x, y, w, h = STAGE
        need(self.d.get("claim"), 'theorem needs "claim"')
        head = str(self.d.get("label") or "Claim") + (f': {self.d["name"]}' if self.d.get("name") else "")
        ti = self.fit("the theorem's name", head, w - 60, 44, 30, 22, name="head")
        given = self.d.get("assume") or []
        given = given if isinstance(given, list) else [given]
        need(len(given) <= 4, "at most 4 assumptions")
        ids = [f"a{i + 1}" for i in range(len(given))]
        room = h - 78
        gh = min(room * 0.5, 62 * len(given)) if given else 0
        rs = [self.fit(f"assumption {i + 1}", g, w - 190, gh / len(given) - 8, 28) for i, g in enumerate(given)]
        gh = sum(q.h + 12 for q in rs)
        cl = self.fit("the claim", self.d["claim"], w - 190, room - gh - (50 if given else 24), 40, 23, name="semi")
        need_h = 70 + gh + (26 if given else 0) + cl.h + 34
        Hh = max(210, min(h, need_h))
        y0 = y + (h - Hh) / 2

        def frame(c, st):
            T.rrect(c, x, y0, w, Hh, 20, T.with_alpha(INK2, st.a))
            T.rrect(c, x, y0, w, Hh, 20, T.with_alpha(T.mix(INK3, TONES["lilac"], 0.6), st.a), 2)
            ti.draw(c, x + 30, y0 + 20, TONES["lilac"], PAPER, st.a)
        self.add("_frame", (x, y0, w, Hh), frame, text=False, lamp=False)
        yy = y0 + 70
        for i, (q, idn) in enumerate(zip(rs, ids)):
            def draw(c, st, q=q, yy=yy, i=i):
                if i == 0:
                    T.draw_text(c, "Given", x + 30, yy + q.lh[0][0], "semi", 25, T.with_alpha(TONES["sky"], st.a))
                q.draw(c, x + 130, yy, PAPER, TONES["sky"], st.a)
            self.add(idn, (x + 30, yy, w - 60, q.h), draw)
            yy += q.h + 12
        yc = yy + (14 if given else 0)

        def claim(c, st):
            if given:
                c.drawLine(x + 30, yc - 10, x + w - 30, yc - 10, T.paint(T.with_alpha(INK3, st.a), 2))
            T.draw_text(c, "Then" if given else "Says", x + 30, yc + cl.lh[0][0], "semi", 25, T.with_alpha(TONES["mint"], st.a))
            cl.draw(c, x + 130, yc, PAPER, LAMP, st.a)
        self.add("claim", (x + 30, yc, w - 60, cl.h), claim)


class Derivation(Picture):
    """Lines of maths with a reason beside each. A + marks a line that is not in the paper."""

    def build(self):
        x, y, w, h = STAGE
        lines = lst(self.d, "lines", 2, 6, "lines")
        auto_ids(lines, "d")
        why_w = 360
        left = 46
        size = 46.0
        while True:
            try:
                bs = [mathtex.typeset(str(q.get("tex") or ""), size) for q in lines]
            except mathtex.MathError as e:
                raise PictureError(f"derivation: {e}") from None
            gap = 26 if len(lines) <= 4 else 16
            rows = [max(b.height, 34, T.Rich(str(q.get("why") or ""), 25, why_w).h + (25 if q.get("basis") == "added" or q.get("_status") == "unmatched" else 0))
                    for q, b in zip(lines, bs)]
            tot = sum(rows) + gap * (len(rows) - 1)
            if (max(b.width for b in bs) <= w - why_w - left - 40 and tot <= h) or size <= 22:
                break
            size -= 2
        if max(b.width for b in bs) > w - why_w - left - 20 or tot > h:
            self.problems.append("the derivation is too large for the screen. Use fewer or shorter lines, or split it into two shots.")
        names = []
        for b in bs:
            for g in b.glyphs:
                if g.group and g.group not in names:
                    names.append(g.group)
        need(len(names) <= 4, "at most 4 coloured parts in a derivation")
        tn = self.d.get("tones") if isinstance(self.d.get("tones"), dict) else {}
        gs = {n: tone(tn.get(n), ("sky", "mint", "coral", "lilac")[i]) for i, n in enumerate(names)}
        yy = y + (h - tot) / 2
        for q, b, rh in zip(lines, bs, rows):
            need(q.get("why"), 'each line needs "why": the reason it follows')
            added = q.get("basis") == "added"
            st0 = q.get("_status")
            tag = {"checked": "added step, numbers agree", "added": "added step, not checked", "unmatched": "not matched, compare by eye"}.get(st0, "added step" if added else "")
            r = self.fit(f'reason for {q["id"]}', q["why"], why_w, rh - (24 if tag else 0) + 4, 25, 20)

            def draw(c, st, b=b, yy=yy, rh=rh, r=r, tag=tag, added=added, st0=st0):
                base = yy + (rh - b.height) / 2 - b.top
                bx = x + left
                if added or st0 == "unmatched":
                    c.drawCircle(x + 18, yy + rh / 2, 13, T.paint(T.with_alpha(LAMP, st.a), 2))
                    c.drawLine(x + 12, yy + rh / 2, x + 24, yy + rh / 2, T.paint(T.with_alpha(LAMP, st.a), 2.4))
                    if added:
                        c.drawLine(x + 18, yy + rh / 2 - 6, x + 18, yy + rh / 2 + 6, T.paint(T.with_alpha(LAMP, st.a), 2.4))
                c.save()
                if st.p < 1:
                    c.clipRect(skia.Rect.MakeXYWH(bx - 6, base + b.top - 10, (b.width + 12) * st.p, b.height + 20))
                vis = 1 - DIM * st.d
                T.draw_math(c, b, bx, base, T.with_alpha(PAPER, vis), {k: (T.with_alpha(v, vis), 1) for k, v in gs.items()})
                c.restore()
                t2 = r.h + (24 if tag else 0)
                rx, ry = x + w - why_w, yy + (rh - t2) / 2
                r.draw(c, rx, ry, SOFT, PAPER, st.a)
                if tag:
                    T.draw_text(c, tag, rx, ry + r.h + 19, "semi", 20, T.with_alpha(LAMP, st.a * 0.9))
            self.add(q["id"], (x + left, yy, w - left, rh), draw)
            yy += rh + gap


# ---------------------------------------------------------------- flow
class Flow(Picture):
    def build(self):
        x, y, w, h = STAGE
        nodes = lst(self.d, "nodes", 2, 10, "nodes")
        auto_ids(nodes, "n")
        edges = self.d.get("edges") or []
        by = {n["id"]: n for n in nodes}
        for e in edges:
            need(e.get("from") in by and e.get("to") in by, f'edge {e.get("from")} to {e.get("to")} names a node that does not exist')
        # layer = longest way from a start
        layer = {n["id"]: 0 for n in nodes}
        for _ in range(len(nodes)):
            for e in edges:
                if e["from"] != e["to"]:
                    layer[e["to"]] = max(layer[e["to"]], layer[e["from"]] + 1)
        need(max(layer.values()) < len(nodes), "the flow has a loop; draw it as a straight chain")
        for n in nodes:
            if isinstance(n.get("col"), int):
                layer[n["id"]] = n["col"]
        cols = sorted(set(layer.values()))
        need(len(cols) <= 5, "at most 5 steps from left to right")
        lay = [[n for n in nodes if layer[n["id"]] == k] for k in cols]
        need(max(len(q) for q in lay) <= 5, "at most 5 boxes in one column")
        labelled = any(e.get("label") for e in edges)
        gapx = {2: 170, 3: 120, 4: 84, 5: 62}.get(len(cols), 170) + (30 if labelled else 0)
        bw = min(300, (w - gapx * (len(cols) - 1)) / len(cols))
        tot_w = bw * len(cols) + gapx * (len(cols) - 1)
        x0 = x + (w - tot_w) / 2
        pos = {}
        for ci, col_nodes in enumerate(lay):
            k = len(col_nodes)
            gy = 20
            bh = min(150 if k < 3 else 118, (h - gy * (k - 1)) / k)
            y0 = y + (h - (bh * k + gy * (k - 1))) / 2
            for ri, n in enumerate(col_nodes):
                need(n.get("label"), 'each node needs "label"')
                bx, by_ = x0 + ci * (bw + gapx), y0 + ri * (bh + gy)
                pos[n["id"]] = (bx, by_, bw, bh)
                col = tone(n.get("tone"), "sky")
                sub = n.get("sub")
                lab = self.fit(f'node {n["id"]}', n["label"], bw - 32, bh * (0.5 if sub else 0.84), 29, name="semi", align="center")
                sb = self.fit(f'node {n["id"]}', sub, bw - 28, bh * 0.4, 23, align="center") if sub else None

                def draw(c, st, bx=bx, by_=by_, bh=bh, lab=lab, sb=sb, col=col):
                    s = 0.94 + 0.06 * st.p
                    c.save()
                    c.translate(bx + bw / 2, by_ + bh / 2)
                    c.scale(s, s)
                    c.translate(-bx - bw / 2, -by_ - bh / 2)
                    T.rrect(c, bx, by_, bw, bh, 18, T.with_alpha(T.mix(INK2, col, 0.10 + 0.10 * st.f), st.a))
                    T.rrect(c, bx, by_, bw, bh, 18, T.with_alpha(col, st.a * (0.55 + 0.45 * st.f)), 2 + 1.5 * st.f)
                    tot = lab.h + (sb.h + 2 if sb else 0)
                    yt = by_ + (bh - tot) / 2
                    lab.draw(c, bx + 16, yt, PAPER, col, st.a)
                    if sb:
                        sb.draw(c, bx + 14, yt + lab.h + 2, SOFT, PAPER, st.a)
                    c.restore()
                self.add(n["id"], (bx, by_, bw, bh), draw)
        for e in edges:
            a, b = pos[e["from"]], pos[e["to"]]
            x1, y1 = a[0] + a[2] + 6, a[1] + a[3] / 2
            x2, y2 = b[0] - 8, b[1] + b[3] / 2
            if x2 <= x1:
                raise PictureError(f'edge {e["from"]} to {e["to"]} must go left to right')
            col = tone(by[e["from"]].get("tone"), "sky")
            lab = self.fit("edge label", e["label"], gapx - 12, 60, 22, 20, align="center") if e.get("label") else None

            def draw(c, st, x1=x1, y1=y1, x2=x2, y2=y2, col=col, lab=lab):
                mx = (x1 + x2) / 2
                pb = skia.PathBuilder()
                pb.moveTo(x1, y1)
                pb.cubicTo(mx, y1, mx, y2, x2 - 8, y2)
                path = pb.detach()
                pm = skia.PathMeasure(path, False)
                L = pm.getLength()
                pt = T.paint(T.with_alpha(T.mix(FAINT, col, 0.3 + 0.7 * st.f), st.a), 3)
                if st.p < 1:
                    pt.setPathEffect(skia.DashPathEffect.Make([L * st.p + 0.01, L + 1], 0))
                c.drawPath(path, pt)
                if st.p > 0.9:
                    T.arrow_head(c, x2, y2, 0, 15, T.with_alpha(T.mix(FAINT, col, 0.3 + 0.7 * st.f), st.a))
                    if st.f > 0.05:      # a spark travels along the lit arrow
                        u = (st.t * 0.62) % 1.0
                        q = pm.getPosTan(u * L)
                        q = q[0] if isinstance(q, (tuple, list)) else q
                        c.drawCircle(q.x(), q.y(), 6, T.paint(T.with_alpha(LAMP, st.f * math.sin(math.pi * u))))
                if lab:
                    ly = (y1 + y2) / 2 - lab.h / 2
                    T.rrect(c, mx - lab.w / 2 - 9, ly - 2, lab.w + 18, lab.h + 4, 10, T.with_alpha(INK, st.p))
                    lab.draw(c, mx - lab.max_w / 2, ly, T.mix(SOFT, col, 0.6), PAPER, st.a)
            self.els.insert(0, El(f'{e["from"]}>{e["to"]}', (x1, min(y1, y2) - 4, x2 - x1, abs(y2 - y1) + 8), draw,
                                  needs=(e["from"], e["to"]), text=False, lamp=False, follows=(e["to"],)))


# ---------------------------------------------------------------- bars
class Bars(Picture):
    def build(self):
        x, y, w, h = STAGE
        rows = lst(self.d, "rows", 1, 8, "rows")
        auto_ids(rows, "r")
        series = self.d.get("series") or [""]
        need(1 <= len(series) <= 3, "at most 3 series")
        dec = int(self.d.get("decimals", 2))
        suf = str(self.d.get("suffix", ""))
        lo = num(self.d.get("min", 0), "min")
        vals = []
        for r in rows:
            v = r.get("values") if isinstance(r.get("values"), list) else [r.get("value")]
            need(len(v) == len(series), f'row {r["id"]} needs {len(series)} value(s), one per series')
            r["_v"] = [num(q, f'value in row {r["id"]}') for q in v]
            vals += r["_v"]
        for s in self.d.get("_later", []):
            vals.append(s)
        hi = num(self.d["max"], "max") if self.d.get("max") is not None else max(vals) * (1.0 if lo else 1.02)
        need(hi > lo and min(vals) >= lo and max(vals) <= hi + 1e-9, "bar values must lie between min and max")
        dflt = ("grey", "lamp", "mint") if len(series) == 2 else ("sky", "mint", "coral")
        tones = [tone(t, dflt[i]) for i, t in enumerate((self.d.get("tones") or [None] * 3)[:len(series)])]
        top = 46 if (len(series) > 1 or self.d.get("axis")) else 6
        axis = self.d.get("axis") or ""
        if lo:
            axis = (axis + ". " if axis else "") + f"Bars start at {fmt(lo, dec, suf)}, not 0"
        lab_w = min(360, max(150, max(T.text_w(str(r.get("label", "")), "semi", 27) for r in rows) + 14))
        val_w = max(T.text_w(fmt(hi, dec, suf), "bold", 28), T.text_w(fmt(max(vals), dec, suf), "bold", 28)) + 22
        bx, bw = x + lab_w + 18, w - lab_w - 18 - val_w
        gap = 22 if len(rows) < 6 else 12
        rh = min(104, (h - top - gap * (len(rows) - 1)) / len(rows))
        y0 = y + top + (h - top - rh * len(rows) - gap * (len(rows) - 1)) / 2
        if len(series) > 1 or axis:
            ax = self.fit("axis label", axis, 520, 40, 23, align="right") if axis else None

            def legend(c, st):
                xx = bx
                if len(series) > 1:
                    for i, s in enumerate(series):
                        T.rrect(c, xx, y + 5, 22, 22, 6, T.with_alpha(tones[i], st.p))
                        xx = T.draw_text(c, str(s), xx + 32, y + 24, "semi", 25, T.with_alpha(PAPER, st.p)) + 34
                if ax:
                    ax.draw(c, x + w - 520, y, SOFT, PAPER, st.p)
            self.add("_legend", (bx, y, w - lab_w - 18, 40), legend, lamp=False)
        sub_h = min(38, (rh - 6 * (len(series) - 1)) / len(series))
        need(sub_h >= 15, "too many rows for this many series")
        for i, r in enumerate(rows):
            yy = y0 + i * (rh + gap)
            lab = self.fit(f'label {r["id"]}', r.get("label", ""), lab_w, rh + gap * 0.6, 27, name="semi", align="right")

            def draw(c, st, r=r, yy=yy, lab=lab):
                lab.draw(c, x, yy + (rh - lab.h) / 2, PAPER, LAMP, st.a)
                tot = sub_h * len(series) + 6 * (len(series) - 1)
                y1 = yy + (rh - tot) / 2
                vfs = min(28, sub_h * 0.95)
                for k in range(len(series)):
                    v = st.v.get(f"v{k}", r["_v"][k])
                    col = tone(r.get("tone")) if r.get("tone") and len(series) == 1 else tones[k]
                    yk = y1 + k * (sub_h + 6)
                    T.rrect(c, bx, yk, bw, sub_h, 7, T.with_alpha(INK2, st.a))
                    L = bw * (v - lo) / (hi - lo) * st.p
                    if L > 1:
                        c.save()
                        c.clipRRect(skia.RRect.MakeRectXY(skia.Rect.MakeXYWH(bx, yk, bw, sub_h), 7, 7), True)
                        c.drawRect(skia.Rect.MakeXYWH(bx, yk, L, sub_h), T.paint(T.with_alpha(col, st.a)))
                        c.restore()
                    T.draw_text(c, fmt(lo + (v - lo) * st.p, dec, suf), bx + bw + 14, yk + sub_h / 2 + vfs * 0.34, "bold", vfs,
                                T.with_alpha(T.mix(PAPER, col, 0.55), st.a))
            self.add(r["id"], (x, yy, w, rh), draw, values={f"v{k}": q for k, q in enumerate(r["_v"])})


# ---------------------------------------------------------------- plots
_FN = {"exp": math.exp, "log": math.log, "sqrt": math.sqrt, "sin": math.sin, "cos": math.cos, "tanh": math.tanh,
       "abs": abs, "min": min, "max": max}


def formula(src, names=("x",)):
    """A tiny calculator: numbers, named variables, + - * / **, comparisons and a few functions. Nothing else runs.

    With one variable the result is called as f(3.0); with several, as f({"a": 1, "b": 2}).
    """
    need(isinstance(src, str) and len(src) <= 300, "a formula is too long")
    try:
        tree = ast.parse(src.replace("^", "**").strip(), mode="eval")
    except (SyntaxError, ValueError):
        raise PictureError(f'cannot read the formula "{src[:80]}"') from None

    def ev(n, env):
        if isinstance(n, ast.Expression):
            return ev(n.body, env)
        if isinstance(n, ast.Constant) and type(n.value) in (int, float):
            return float(n.value)
        if isinstance(n, ast.Name) and n.id in env:
            return env[n.id]
        if isinstance(n, ast.Name) and n.id in ("pi", "e"):
            return {"pi": math.pi, "e": math.e}[n.id]
        if isinstance(n, ast.UnaryOp) and isinstance(n.op, (ast.USub, ast.UAdd)):
            return -ev(n.operand, env) if isinstance(n.op, ast.USub) else ev(n.operand, env)
        if isinstance(n, ast.BinOp):
            a, b = ev(n.left, env), ev(n.right, env)
            if isinstance(n.op, ast.Add):
                return a + b
            if isinstance(n.op, ast.Sub):
                return a - b
            if isinstance(n.op, ast.Mult):
                return a * b
            if isinstance(n.op, ast.Div):
                return a / b
            if isinstance(n.op, ast.Pow) and abs(b) <= 20 and abs(a) <= 1e6:
                return float(a ** b)
        if isinstance(n, ast.Compare) and len(n.ops) == 1:
            a, b = ev(n.left, env), ev(n.comparators[0], env)
            for op, f in ((ast.Lt, a < b), (ast.LtE, a <= b), (ast.Gt, a > b), (ast.GtE, a >= b)):
                if isinstance(n.ops[0], op):
                    return f
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in _FN and not n.keywords and 1 <= len(n.args) <= 6:
            return float(_FN[n.func.id](*[ev(a, env) for a in n.args]))
        raise PictureError(f'the formula "{src[:80]}" uses something that is not allowed')
    if tuple(names) == ("x",):
        return lambda x: ev(tree, {"x": x})
    return lambda env: ev(tree, env)


def try_numbers(chk, n=400):
    """Test an added step at random points. Returns (True, how) or raises PictureError with what went wrong.

    {"vars": {"a": [0, 1]}, "equal": ["...", "..."]}, or "iff" / "implies" with two comparisons, or "always" with one.
    This can catch a wrong step. It is evidence, not a proof.
    """
    need(isinstance(chk, dict) and isinstance(chk.get("vars"), dict) and 1 <= len(chk["vars"]) <= 8, 'a check needs "vars", each with a range')
    kind = next((k for k in ("equal", "iff", "implies", "always") if k in chk), None)
    need(kind, 'a check needs "equal", "iff", "implies" or "always"')
    src = [chk[kind]] if kind == "always" else chk[kind]
    need(isinstance(src, list) and len(src) == (1 if kind == "always" else 2), f'"{kind}" needs {"one formula" if kind == "always" else "two formulas"}')
    if kind != "always":
        need(re.sub(r"\s", "", str(src[0])) != re.sub(r"\s", "", str(src[1])), "the two sides of the check are the same text, so it tests nothing")
    rng = {}
    for k, v in chk["vars"].items():
        need(re.fullmatch(r"[A-Za-z]\w{0,11}", str(k)) and k not in _FN and isinstance(v, list) and len(v) == 2, "a variable needs a short name and a range [from, to]")
        rng[k] = (num(v[0], "range"), num(v[1], "range"))
    fs = [formula(q, tuple(rng) + ("",)) for q in src]
    rnd, used, seen = random.Random(12345), 0, set()
    for _ in range(n * 3):
        env = {k: rnd.uniform(*v) for k, v in rng.items()}
        try:
            got = [f(env) for f in fs]
        except (ZeroDivisionError, ValueError, OverflowError):
            continue
        at = ", ".join(f"{k} = {v:.3g}" for k, v in env.items())
        if kind == "equal":
            need(not any(isinstance(g, bool) for g in got), '"equal" compares two values, not comparisons')
            need(abs(got[0] - got[1]) <= 1e-8 * max(1, abs(got[0]), abs(got[1])), f"the step is wrong at {at}: {got[0]:.4g} is not {got[1]:.4g}")
            seen |= {round(got[0], 6)}
        else:
            need(all(isinstance(g, bool) for g in got), f'"{kind}" needs comparisons such as "a > b"')
            bad = (kind == "iff" and got[0] != got[1]) or (kind == "implies" and got[0] and not got[1]) or (kind == "always" and not got[0])
            need(not bad, f"the step fails at {at}")
            seen.add(got[0])
        used += 1
        if used >= n:
            break
    need(used >= n // 4, "the check could not be worked out at enough points")
    # "derivative = 0" is a fair check although both sides stay 0, but "a - a = 0" isn't
    if kind == "equal" and len(seen) == 1:
        import ast
        names = lambda e: any(isinstance(q, ast.Name) for q in ast.walk(e))
        real = any(isinstance(b, ast.BinOp) and names(b.left) and names(b.right) and ast.dump(b.left) != ast.dump(b.right)
                   for q in src for b in ast.walk(ast.parse(str(q).replace("^", "**").strip(), mode="eval")))
    else:
        real = kind == "always" or len(seen) > 1
    need(real, "the check never changes, so it tests nothing. Widen the ranges")
    return True, f"held at {used} random points"


def ticks(a, b, n=5):
    raw = (b - a) / n
    m = 10 ** math.floor(math.log10(raw))
    step = min((s * m for s in (1, 2, 2.5, 5, 10)), key=lambda s: abs((b - a) / s - n))
    t = math.ceil(a / step - 1e-9) * step
    out = []
    while t <= b + step * 1e-6:
        out.append(0.0 if abs(t) < step * 1e-6 else t)
        t += step
    dec = max(0, -math.floor(math.log10(step) + 1e-9)) + (1 if abs(step / m - 2.5) < 1e-9 else 0)
    return out, min(dec, 4)


def dense(pts, n=12):
    out = []
    for (a, b), (c, d) in zip(pts, pts[1:]):
        m = n if len(pts) < 40 else 2
        out += [(a + (c - a) * i / m, b + (d - b) * i / m) for i in range(m)]
    return out + pts[-1:]


class Plot(Picture):
    """Curves and points on two axes."""

    def build(self):
        x, y, w, h = STAGE
        curves = self.d.get("curves") or []
        points = self.d.get("points") or []
        need(1 <= len(curves) + len(points) <= 14 and len(curves) <= 4, "a plot needs 1 to 4 curves, or up to 14 points")
        auto_ids(curves, "k")
        auto_ids(points, "p")
        xs, ys = [], []
        xr = self.d.get("x_range")
        for k in curves:
            if k.get("formula"):
                need(isinstance(xr, list) and len(xr) == 2, 'a formula curve needs "x_range": [from, to]')
                fn = formula(k["formula"])
                a, b = num(xr[0], "x_range"), num(xr[1], "x_range")
                need(b > a, "x_range must go up")
                k["_p"] = []
                for i in range(161):
                    u = a + (b - a) * i / 160
                    try:
                        q = fn(u)
                        if math.isfinite(q):
                            k["_p"].append((u, q))
                    except (ValueError, ZeroDivisionError, OverflowError):
                        pass
                need(len(k["_p"]) > 2, f'the formula "{k["formula"]}" has no values in this range')
            else:
                need(isinstance(k.get("points"), list) and 2 <= len(k["points"]) <= 60, 'a curve needs "points" or "formula"')
                k["_p"] = [(num(q[0], "x"), num(q[1], "y")) for q in k["points"]]
            xs += [q[0] for q in k["_p"]]
            ys += [q[1] for q in k["_p"]]
        for q in points:
            xs.append(num(q.get("x"), "x"))
            ys.append(num(q.get("y"), "y"))
        yr = self.d.get("y_range")

        def rng(given, v):
            if isinstance(given, list) and len(given) == 2:
                a, b = num(given[0], "range"), num(given[1], "range")
            else:
                a, b = min(v), max(v)
                pad = (b - a or abs(a) or 1) * 0.1
                a, b = (0.0 if 0 <= a < (b - a) * 0.6 else a - pad), b + pad
            need(b > a, "a range must go up")
            return a, b
        x0, x1 = rng(xr, xs)
        y0, y1 = rng(yr, ys)
        need(min(ys) >= y0 - 1e-9 and max(ys) <= y1 + 1e-9 and min(xs) >= x0 - 1e-9 and max(xs) <= x1 + 1e-9,
             "some points lie outside the plot's range")
        L, B = 96, 74
        px, py, pw, ph = x + L, y + 8, w - L - 40, h - B - 8
        X = lambda v: px + (v - x0) / (x1 - x0) * pw
        Y = lambda v: py + ph - (v - y0) / (y1 - y0) * ph
        tx, dx = ticks(x0, x1, 6)
        ty, dy = ticks(y0, y1, 4)
        xl = self.fit("x axis name", self.d.get("x_label", ""), pw, 32, 25, name="semi", align="center")
        yl = self.fit("y axis name", self.d.get("y_label", ""), ph, 32, 25, name="semi", align="center")

        def axes(c, st):
            for v in ty:
                c.drawLine(px, Y(v), px + pw * st.p, Y(v), T.paint(T.with_alpha(INK3, st.p), 1.5))
                s = fmt(v, dy)
                T.draw_text(c, s, px - 14 - T.text_w(s, "body", 21), Y(v) + 7, "body", 21, T.with_alpha(SOFT, st.p))
            for v in tx:
                s = fmt(v, dx)
                T.draw_text(c, s, X(v) - T.text_w(s, "body", 21) / 2, py + ph + 27, "body", 21, T.with_alpha(SOFT, st.p))
            c.drawLine(px, py + ph, px + pw * st.p, py + ph, T.paint(T.with_alpha(FAINT, st.p), 2))
            xl.draw(c, px, py + ph + 38, PAPER, LAMP, st.p)
            c.save()
            c.translate(x + 4, py + ph)
            c.rotate(-90)
            yl.draw(c, 0, 0, PAPER, LAMP, st.p)
            c.restore()
        self.add("axes", (x, y, w, h), axes, text=False, lamp=False)
        cyc = ("sky", "mint", "coral", "lilac")
        ends = []
        for i, k in enumerate(curves):
            col = tone(k.get("tone"), cyc[i % 4])
            pb = skia.PathBuilder()
            for j, (a, b) in enumerate(k["_p"]):
                (pb.moveTo if j == 0 else pb.lineTo)(X(a), Y(min(max(b, y0), y1)))
            path = pb.detach()
            Ln = skia.PathMeasure(path, False).getLength()
            lab = k.get("label", "")
            lw = T.text_w(lab, "semi", 25)
            best = None
            for u in (0.97, 0.85, 0.7, 0.55, 0.4, 0.25, 0.1):
                a, b = k["_p"][int(u * (len(k["_p"]) - 1))]
                for dy in (-18, 38, -40, 60):
                    lx = min(max(X(a) - lw / 2, px + 6), px + pw - lw - 4)
                    ly = Y(b) + dy
                    if ly - 24 < y or ly + 6 > py + ph:
                        continue
                    hit = sum(1 for m in curves for q in dense(m["_p"]) if lx - 6 < X(q[0]) < lx + lw + 6 and ly - 27 < Y(q[1]) < ly + 9)
                    hit += sum(40 for o in ends if lx < o[0] + o[2] and o[0] < lx + lw and abs(ly - o[1]) < 32)
                    sc = hit * 10 + (1 - u) * 4 + abs(dy) / 30
                    if best is None or sc < best[0]:
                        best = (sc, lx, ly)
            _, lx, ly = best or (0, px + 8, py + 30)
            ends.append((lx, ly, lw))

            def draw(c, st, path=path, Ln=Ln, col=col, lab=lab, lx=lx, ly=ly, k=k):
                p = T.paint(T.with_alpha(col, 1 - DIM * st.d), 4 + 2 * st.f)
                if st.p < 1:
                    p.setPathEffect(skia.DashPathEffect.Make([Ln * st.p + 0.01, Ln + 1], 0))
                if st.p > 0:
                    c.drawPath(path, p)
                if not k.get("formula") and len(k["_p"]) <= 12:
                    for j, (a, b) in enumerate(k["_p"]):
                        if st.p >= j / max(1, len(k["_p"]) - 1) - 0.01:
                            c.drawCircle(X(a), Y(b), 6.5, T.paint(T.with_alpha(col, 1 - DIM * st.d)))
                T.draw_text(c, lab, lx, ly, "semi", 25, T.with_alpha(col, st.a * T.smooth(st.p * 2 - 1)))
            self.add(k["id"], (lx, ly - 24, max(lw, 10), 30), draw, lamp=False)
        placed = []
        for i, q in enumerate(points):
            col = tone(q.get("tone"), cyc[i % 4])
            cx, cy = X(q["x"]), Y(q["y"])
            lab = str(q.get("label", ""))
            lw = T.text_w(lab, "semi", 24)
            best = None
            for lx, ly in ((cx + 20, cy + 8), (cx - 20 - lw, cy + 8), (cx - lw / 2, cy - 24), (cx - lw / 2, cy + 42)):
                bx = (lx, ly - 22, lw, 28)
                hit = sum(1 for o in placed if bx[0] < o[0] + o[2] and o[0] < bx[0] + bx[2] and bx[1] < o[1] + o[3] and o[1] < bx[1] + bx[3])
                out = lx < px or lx + lw > px + pw + 36 or ly - 22 < y or ly > py + ph
                sc = hit * 2 + (3 if out else 0)
                if best is None or sc < best[0]:
                    best = (sc, lx, ly, bx)
            _, lx, ly, bx = best
            placed += [bx, (cx - 13, cy - 13, 26, 26)]

            def draw(c, st, cx=cx, cy=cy, col=col, lab=lab, lx=lx, ly=ly):
                r = (12 + 4 * st.f) * st.p
                c.drawCircle(cx, cy, r + 7, T.paint(T.with_alpha(col, 0.18 * st.a)))
                c.drawCircle(cx, cy, r, T.paint(T.with_alpha(col, st.a)))
                T.draw_text(c, lab, lx, ly, "semi", 24, T.with_alpha(PAPER, st.a))
            self.add(q["id"], (min(lx, cx - 13), min(ly - 22, cy - 13), max(lx + lw, cx + 13) - min(lx, cx - 13),
                               max(ly + 6, cy + 13) - min(ly - 22, cy - 13)), draw)


# ---------------------------------------------------------------- matrix
class Matrix(Picture):
    def build(self):
        x, y, w, h = STAGE
        vals = lst(self.d, "values", 1, 8, "rows")
        nc = len(vals[0]) if isinstance(vals[0], list) else 0
        need(1 <= nc <= 8 and all(isinstance(r, list) and len(r) == nc for r in vals), '"values" must be rows of equal length, at most 8 by 8')
        nr = len(vals)
        rows, cols = self.d.get("rows") or [], self.d.get("cols") or []
        need(not rows or len(rows) == nr, "one row label for each row")
        need(not cols or len(cols) == nc, "one column label for each column")
        nums = [abs(v) for r in vals for v in r if isinstance(v, (int, float)) and not isinstance(v, bool)]
        shade = self.d.get("shade", "value" if nums and len(nums) == nr * nc else "none")
        top = max(nums or [1]) or 1
        dec = int(self.d.get("decimals", 2))
        lab_w = min(330, max([T.text_w(str(r), "semi", 26) for r in rows] + [0]) + 18) if rows else 0
        head_h = 62 if cols else 0
        cw = min(230, (w - lab_w) / nc)
        ch = min(84, (h - head_h) / nr)
        gx = x + (w - lab_w - cw * nc) / 2 + lab_w
        gy = y + (h - head_h - ch * nr) / 2 + head_h
        col = tone(self.d.get("tone"), "sky")
        neg = TONES["coral"]
        for j, cl in enumerate(cols):
            r = self.fit("column label", cl, cw - 10, head_h - 6, 25, 20, name="semi", align="center")
            self.add(f"c{j + 1}", (gx + j * cw + 5, gy - head_h, cw - 10, head_h - 6),
                     lambda c, st, r=r, j=j: r.draw(c, gx + j * cw + 5, gy - 8 - r.h, T.mix(SOFT, PAPER, st.f), LAMP, st.a), lamp=False)
        for i, rl in enumerate(rows):
            r = self.fit("row label", rl, lab_w - 18, ch, 26, 20, name="semi", align="right")
            self.add(f"r{i + 1}", (gx - lab_w, gy + i * ch, lab_w - 18, ch),
                     lambda c, st, r=r, i=i: r.draw(c, gx - lab_w, gy + i * ch + (ch - r.h) / 2, T.mix(SOFT, PAPER, st.f), LAMP, st.a), lamp=False)
        for i in range(nr):
            for j in range(nc):
                v = vals[i][j]
                isn = isinstance(v, (int, float)) and not isinstance(v, bool)
                s = "" if v is None else fmt(v, dec, self.d.get("suffix", "")) if isn else str(v)
                r = self.fit(f"cell {i + 1},{j + 1}", s, cw - 16, ch - 10, 28, 18, name="bold", align="center") if s else None
                word = {"pass": TONES["mint"], "yes": TONES["mint"], "fail": TONES["coral"], "no": TONES["coral"]}.get(s.lower())
                k = abs(v) / top if isn and shade == "value" else 0
                bg = T.mix(INK2, (neg if isn and v < 0 else col), 0.08 + 0.72 * k) if k else T.mix(INK2, word, 0.28) if word else INK2
                fg = INK if k > 0.62 else PAPER

                def draw(c, st, i=i, j=j, r=r, bg=bg, fg=fg, k=k):
                    X, Yy = gx + j * cw, gy + i * ch
                    T.rrect(c, X + 4, Yy + 4, cw - 8, ch - 8, 10, T.with_alpha(bg, st.a))
                    if st.f > 0:
                        T.rrect(c, X + 4, Yy + 4, cw - 8, ch - 8, 10, T.with_alpha(LAMP, st.f), 3)
                    if r:
                        r.draw(c, X + 8, Yy + (ch - r.h) / 2, fg, LAMP, st.a)
                self.add(f"r{i + 1}c{j + 1}", (gx + j * cw, gy + i * ch, cw, ch), draw)

    def expand(self, idn):
        """Naming a row or a column names its cells too."""
        out = {idn}
        if idn[:1] in "rc" and idn[1:].isdigit():
            for e in self.els:
                if e.id.count("c") == 1 and e.id[0] == "r" and "c" in e.id:
                    r, c = e.id.split("c")
                    if r == idn or "c" + c == idn:
                        out.add(e.id)
        return out


# ---------------------------------------------------------------- tokens
class Tokens(Picture):
    def build(self):
        x, y, w, h = STAGE
        toks = lst(self.d, "tokens", 2, 14, "tokens")
        toks[:] = [t if isinstance(t, dict) else {"text": str(t)} for t in toks]
        auto_ids(toks, "t")
        size = 32
        while True:
            ws = [T.text_w(str(t.get("text", "")), "mono", size) + 28 for t in toks]
            tot = sum(ws) + 12 * (len(toks) - 1)
            if tot <= w or size <= 20:
                break
            size -= 1
        if tot > w:
            self.problems.append("the row of tokens is too long. Use fewer or shorter tokens.")
        links = self.d.get("links") or []
        ty = y + h * (0.70 if links else 0.44)
        xx = x + (w - tot) / 2
        cen = {}
        for t, tw in zip(toks, ws):
            col = tone(t.get("tone"), "sky")
            cen[t["id"]] = xx + tw / 2

            def draw(c, st, xx=xx, tw=tw, t=t, col=col):
                T.rrect(c, xx, ty, tw, size + 30, 12, T.with_alpha(T.mix(INK2, col, 0.14 + 0.2 * st.f), st.a))
                T.rrect(c, xx, ty, tw, size + 30, 12, T.with_alpha(col, st.a * (0.4 + 0.6 * st.f)), 2)
                T.draw_text(c, str(t["text"]), xx + 14, ty + 15 + size * 0.78, "mono", size, T.with_alpha(PAPER, st.a))
            self.add(t["id"], (xx, ty, tw, size + 30), draw)
            xx += tw + 12
        top = max([abs(num(k.get("weight", 1), "weight")) for k in links] + [1e-9])
        for k in links:
            need(k.get("from") in cen and k.get("to") in cen, "a link names a token that does not exist")
            a, b, u = cen[k["from"]], cen[k["to"]], abs(k.get("weight", 1)) / top
            hh = min(ty - y - 14, 60 + abs(a - b) * 0.42)

            def draw(c, st, a=a, b=b, u=u, hh=hh):
                if a == b:
                    return
                pb = skia.PathBuilder()
                pb.moveTo(a, ty - 6)
                pb.cubicTo(a, ty - 6 - hh * 1.25, b, ty - 6 - hh * 1.25, b, ty - 6)
                p = T.paint(T.with_alpha(LAMP, st.a * (0.25 + 0.75 * u)), 2 + 9 * u)
                L = skia.PathMeasure(pb.snapshot(), False).getLength()
                if st.p < 1:
                    p.setPathEffect(skia.DashPathEffect.Make([L * st.p + 0.01, L + 1], 0))
                c.drawPath(pb.detach(), p)
            self.els.insert(0, El(f'{k["from"]}>{k["to"]}', (min(a, b), ty - hh, abs(a - b), hh), draw, text=False, lamp=False,
                                  needs=(k["from"], k["to"]), follows=(k["from"],)))


# ---------------------------------------------------------------- canvas (free drawing on a grid)
GRID = (100, 36)
ICONS = ("question", "check", "cross", "eye", "person", "robot", "document", "database", "warning", "clock", "search", "chip", "gauge", "chat")


def icon(c, name, x, y, s, col, a=1.0):
    """Simple line icons, drawn in a 24 by 24 box."""
    c.save()
    c.translate(x, y)
    c.scale(s / 24, s / 24)
    p, q = T.paint(T.with_alpha(col, a), 1.8), T.paint(T.with_alpha(col, a))
    R, ln, ci = skia.Rect.MakeXYWH, c.drawLine, c.drawCircle

    def poly(*pts, close=False, pt=None):
        b = skia.PathBuilder()
        b.moveTo(*pts[0])
        for z in pts[1:]:
            b.lineTo(*z)
        if close:
            b.close()
        c.drawPath(b.detach(), pt or p)
    if name == "question":
        ci(12, 12, 10, p)
        T.draw_text(c, "?", 12 - T.text_w("?", "bold", 15) / 2, 17.2, "bold", 15, T.with_alpha(col, a))
    elif name == "check":
        ci(12, 12, 10, p)
        poly((7.5, 12.4), (10.8, 15.6), (16.6, 9))
    elif name == "cross":
        ci(12, 12, 10, p)
        ln(8.6, 8.6, 15.4, 15.4, p)
        ln(15.4, 8.6, 8.6, 15.4, p)
    elif name == "eye":
        b = skia.PathBuilder()
        b.moveTo(1.5, 12)
        b.quadTo(12, 1.5, 22.5, 12)
        b.quadTo(12, 22.5, 1.5, 12)
        c.drawPath(b.detach(), p)
        ci(12, 12, 3.4, q)
    elif name == "person":
        ci(12, 7.4, 4.2, p)
        b = skia.PathBuilder()
        b.moveTo(3.6, 21.4)
        b.cubicTo(4.4, 11.6, 19.6, 11.6, 20.4, 21.4)
        c.drawPath(b.detach(), p)
    elif name == "robot":
        c.drawRoundRect(R(4, 8, 16, 12), 3.4, 3.4, p)
        ln(12, 8, 12, 4.4, p)
        ci(12, 3.4, 1.4, q)
        ci(9, 13.4, 1.5, q)
        ci(15, 13.4, 1.5, q)
        ln(9.4, 17, 14.6, 17, p)
    elif name == "document":
        poly((5, 2), (14.5, 2), (19, 6.5), (19, 22), (5, 22), close=True)
        for yy in (10, 13.6, 17.2):
            ln(8.4, yy, 15.6, yy, p)
    elif name == "database":
        c.drawOval(R(4, 2.4, 16, 5.6), p)
        for yy in (5.2, 12, 18.6):
            b = skia.PathBuilder()
            b.moveTo(4, yy)
            b.cubicTo(4, yy + 3.8, 20, yy + 3.8, 20, yy)
            if yy > 5.2:
                c.drawPath(b.detach(), p)
        ln(4, 5.2, 4, 18.6, p)
        ln(20, 5.2, 20, 18.6, p)
    elif name == "warning":
        poly((12, 2.6), (22.4, 21), (1.6, 21), close=True)
        ln(12, 9.6, 12, 14.6, p)
        ci(12, 17.7, 1.1, q)
    elif name == "clock":
        ci(12, 12, 10, p)
        poly((12, 6), (12, 12), (16, 14.4))
    elif name == "search":
        ci(10.4, 10.4, 7.2, p)
        ln(15.8, 15.8, 21.6, 21.6, p)
    elif name == "chip":
        c.drawRoundRect(R(6, 6, 12, 12), 2, 2, p)
        for v in (9, 12, 15):
            for (a1, b1, a2, b2) in ((v, 2.4, v, 6), (v, 18, v, 21.6), (2.4, v, 6, v), (18, v, 21.6, v)):
                ln(a1, b1, a2, b2, p)
    elif name == "gauge":
        c.drawArc(R(2, 4, 20, 20), 180, 180, False, p)
        ln(12, 14, 17, 8.4, p)
        ci(12, 14, 1.6, q)
    elif name == "chat":
        c.drawRoundRect(R(2, 3.4, 20, 13.6), 4, 4, p)
        poly((7, 17), (7, 21.6), (12, 17))
    c.restore()


def _photo_scene(kind, w, h):
    """A small drawn 'photo', so a scene can show an image being blurred, darkened or blanked."""
    s = skia.Surface(int(w * 2), int(h * 2))
    c = s.getCanvas()
    c.scale(w * 2 / 160, h * 2 / 100)
    P = T.paint
    if kind == "street":
        c.clear(0xFF9CC9E8)
        c.drawRect(skia.Rect.MakeXYWH(0, 44, 160, 20), P(0xFF7FA7A0))
        for i, (bx, bh, bc) in enumerate(((4, 34, 0xFFD8B48E), (32, 26, 0xFFC98F78), (58, 40, 0xFFE2C9A5), (92, 30, 0xFFB98A86), (122, 38, 0xFFD6BA93))):
            c.drawRect(skia.Rect.MakeXYWH(bx, 58 - bh, 26 + (i % 2) * 5, bh), P(bc))
            for wy in range(3):
                for wx in range(3):
                    if 58 - bh + 5 + wy * 9 < 52:
                        c.drawRect(skia.Rect.MakeXYWH(bx + 4 + wx * 7, 58 - bh + 5 + wy * 9, 4, 5), P(0xFF5D6B82))
        c.drawRect(skia.Rect.MakeXYWH(0, 58, 160, 8), P(0xFFB9B4AB))
        c.drawRect(skia.Rect.MakeXYWH(0, 66, 160, 34), P(0xFF565B66))
        for i in range(5):
            c.drawRect(skia.Rect.MakeXYWH(4 + i * 34, 90, 18, 2.4), P(0xFFE9E4D8))
        # parked car, left
        b = skia.PathBuilder()
        b.moveTo(20, 74)
        b.cubicTo(20, 66, 26, 65, 32, 64)
        b.cubicTo(38, 53, 44, 52, 56, 52)
        b.cubicTo(68, 52, 72, 57, 77, 64)
        b.cubicTo(88, 65, 90, 68, 90, 76)
        b.lineTo(20, 76)
        b.close()
        c.drawPath(b.detach(), P(0xFFD6503F))
        b = skia.PathBuilder()
        b.moveTo(37, 64)
        b.cubicTo(41, 56, 46, 55, 54, 55)
        b.cubicTo(64, 55, 67, 58, 71, 64)
        b.close()
        c.drawPath(b.detach(), P(0xFFBFE1F2))
        c.drawRect(skia.Rect.MakeXYWH(53, 55, 2.4, 9), P(0xFFD6503F))
        for wx in (36, 74):
            c.drawCircle(wx, 77, 7, P(0xFF22242B))
            c.drawCircle(wx, 77, 3, P(0xFFC9CCD4))
        # traffic cone, right
        b = skia.PathBuilder()
        b.moveTo(121, 60)
        b.lineTo(125, 60)
        b.lineTo(133, 84)
        b.lineTo(113, 84)
        b.close()
        c.drawPath(b.detach(), P(0xFFFF7A1A))
        for y1, a1, y2 in ((67, 2.35, 72), (77, 5.7, 81)):
            b = skia.PathBuilder()
            b.moveTo(121 - (y1 - 60) / 3, y1)
            b.lineTo(125 + (y1 - 60) / 3, y1)
            b.lineTo(125 + (y2 - 60) / 3, y2)
            b.lineTo(121 - (y2 - 60) / 3, y2)
            b.close()
            c.drawPath(b.detach(), P(0xFFFDF6EA))
        c.drawRoundRect(skia.Rect.MakeXYWH(108, 83, 30, 4), 1.5, 1.5, P(0xFFE0620C))
    else:  # landscape
        c.clear(0xFF8FC6EC)
        c.drawCircle(126, 24, 11, P(0xFFFFE08A))
        for pts, col in ((((0, 70), (34, 30), (64, 66), (92, 38), (130, 72), (160, 50), (160, 100), (0, 100)), 0xFF6E8CA8),
                         (((0, 82), (50, 64), (110, 80), (160, 66), (160, 100), (0, 100)), 0xFF5C9A72)):
            b = skia.PathBuilder()
            b.moveTo(*pts[0])
            for q in pts[1:]:
                b.lineTo(*q)
            b.close()
            c.drawPath(b.detach(), P(col))
        for tx in (28, 44, 118):
            c.drawRect(skia.Rect.MakeXYWH(tx - 1, 78, 2.4, 9), P(0xFF6A4A33))
            c.drawCircle(tx, 74, 7, P(0xFF3E7A52))
    return s.makeImageSnapshot()


def _noise(w, h, seed=7):
    import numpy as np
    rng = np.random.default_rng(seed)
    g = np.clip(rng.normal(128, 75, (max(2, int(h / 2)), max(2, int(w / 2)), 1)), 0, 255).astype("uint8")
    a = np.concatenate([g, g, g, np.full_like(g, 255)], axis=2)
    return skia.Image.fromarray(a.copy())


EFFECTS = ("none", "blur", "crop", "dark", "noise", "blank")


class Canvas(Picture):
    def build(self):
        x, y, w, h = STAGE
        U = w / GRID[0]
        V = h / GRID[1]
        items = lst(self.d, "items", 1, 22, "items")
        auto_ids(items, "i")
        for it in items:
            sh = it.get("shape")
            need(sh in ("box", "circle", "arrow", "line", "text", "tex", "icon", "photo"), f'item {it["id"]}: unknown shape "{sh}"')
            gx, gy = num(it.get("x"), f'x of {it["id"]}'), num(it.get("y"), f'y of {it["id"]}')
            col = tone(it.get("tone"), "paper" if sh in ("text", "tex") else "sky")
            if sh in ("arrow", "line"):
                to = it.get("to")
                need(isinstance(to, list) and len(to) == 2, f'item {it["id"]} needs "to": [x, y]')
                x1, y1, x2, y2 = x + gx * U, y + gy * V, x + num(to[0], "to") * U, y + num(to[1], "to") * V
                need(0 <= gx <= 100 and 0 <= gy <= 36 and 0 <= to[0] <= 100 and 0 <= to[1] <= 36, f'item {it["id"]} leaves the 100 by 36 grid')

                def draw(c, st, x1=x1, y1=y1, x2=x2, y2=y2, col=col, sh=sh):
                    ex, ey = x1 + (x2 - x1) * st.p, y1 + (y2 - y1) * st.p
                    ang = math.atan2(y2 - y1, x2 - x1)
                    back = 10 if sh == "arrow" else 0
                    k = T.with_alpha(col, st.a if st.p > 0.02 else 0)
                    c.drawLine(x1, y1, ex - back * math.cos(ang), ey - back * math.sin(ang), T.paint(k, 3.5 + st.f))
                    if sh == "arrow" and st.p > 0.05:
                        T.arrow_head(c, ex, ey, ang, 16, k)
                self.add(it["id"], (min(x1, x2), min(y1, y2), abs(x2 - x1) + 1, abs(y2 - y1) + 1), draw, text=False, lamp=False)
                continue
            gw, gh = num(it.get("w"), f'w of {it["id"]}'), num(it.get("h"), f'h of {it["id"]}')
            need(gw > 0 and gh > 0 and gx >= 0 and gy >= 0 and gx + gw <= 100.01 and gy + gh <= 36.01, f'item {it["id"]} leaves the 100 by 36 grid')
            X, Yy, WW, HH = x + gx * U, y + gy * V, gw * U, gh * V
            vals = {"x": gx, "y": gy, "opacity": 1.0}
            txt = it.get("text")
            r = None
            if sh in ("box", "circle", "text") and txt:
                pad = 0 if sh == "text" else 14 if sh == "box" else WW * 0.12
                r = self.fit(f'item {it["id"]}', txt, WW - 2 * pad, HH - (0 if sh == "text" else 10), num(it.get("size", 30), "size"),
                             name="semi" if sh != "text" else ("head" if it.get("size", 0) >= 40 else "body"),
                             align=it.get("align", "left" if sh == "text" else "center"))
            if sh == "text":
                need(r, f'item {it["id"]} needs "text"')
            if sh == "tex":
                size = 54.0
                while True:
                    try:
                        mb = mathtex.typeset(str(it.get("tex") or txt or ""), size)
                    except mathtex.MathError as e:
                        raise PictureError(f'item {it["id"]}: {e}') from None
                    if (mb.width <= WW and mb.height <= HH) or size <= 22:
                        break
                    size -= 2
                if mb.width > WW + 1 or mb.height > HH + 1:
                    self.problems.append(f'the maths in item {it["id"]} does not fit its box. Make the box larger.')
            if sh == "icon":
                need(it.get("icon") in ICONS, f'item {it["id"]}: unknown icon "{it.get("icon")}"')
            img = nz = None
            if sh == "photo":
                img = _photo_scene(it.get("photo", "landscape"), WW, HH)
                nz = _noise(WW, HH)
                fx = it.get("effect", "none")
                need(fx in EFFECTS, f'item {it["id"]}: unknown effect "{fx}"')
                for e in EFFECTS[1:]:
                    vals["fx_" + e] = 1.0 if e == fx else 0.0
            lab = self.fit(f'caption of {it["id"]}', it["label"], WW + 40, 34, 24, align="center", name="semi") if sh in ("photo", "icon") and it.get("label") else None

            def draw(c, st, it=it, sh=sh, WW=WW, HH=HH, r=r, col=col, img=img, nz=nz, lab=lab, mb=mb if sh == "tex" else None):
                X, Yy = x + st.v.get("x", 0) * U, y + st.v.get("y", 0) * V
                a = st.a * st.v.get("opacity", 1)
                if a <= 0.003:
                    return
                R = skia.Rect.MakeXYWH(X, Yy, WW, HH)
                if sh == "box":
                    T.rrect(c, X, Yy, WW, HH, 16, T.with_alpha(T.mix(INK2, col, 0.12 + 0.10 * st.f), a))
                    T.rrect(c, X, Yy, WW, HH, 16, T.with_alpha(col, a * (0.5 + 0.5 * st.f)), 2 + st.f)
                elif sh == "circle":
                    c.drawOval(R, T.paint(T.with_alpha(T.mix(INK2, col, 0.14 + 0.12 * st.f), a)))
                    c.drawOval(R, T.paint(T.with_alpha(col, a * (0.5 + 0.5 * st.f)), 2 + st.f))
                elif sh == "tex":
                    c.save()
                    T.draw_math(c, mb, X + (WW - mb.width) / 2, Yy + (HH - mb.height) / 2 - mb.top, T.with_alpha(col, a))
                    c.restore()
                elif sh == "icon":
                    s = min(WW, HH)
                    icon(c, it["icon"], X + (WW - s) / 2, Yy + (HH - s) / 2, s, col, a)
                elif sh == "photo":
                    c.save()
                    c.clipRRect(skia.RRect.MakeRectXY(R, 12, 12), True)
                    z = 1 + st.v.get("fx_crop", 0)            # keep the middle 50% per side at full strength
                    dst = skia.Rect.MakeXYWH(X + WW / 2 - WW * z / 2, Yy + HH / 2 - HH * z / 2, WW * z, HH * z)
                    pt = skia.Paint(AntiAlias=True, Alphaf=a)
                    bl = st.v.get("fx_blur", 0) * WW / 22
                    if bl > 0.2:
                        pt.setImageFilter(skia.ImageFilters.Blur(bl, bl, skia.TileMode.kClamp))
                    c.drawImageRect(img, dst, skia.SamplingOptions(skia.FilterMode.kLinear), pt)
                    if st.v.get("fx_dark", 0) > 0:
                        c.drawRect(R, T.paint(T.with_alpha(0xFF000000, 0.7 * a * st.v["fx_dark"])))
                    if st.v.get("fx_noise", 0) > 0:
                        c.drawImageRect(nz, R, skia.SamplingOptions(), skia.Paint(Alphaf=0.45 * a * st.v["fx_noise"]))
                    if st.v.get("fx_blank", 0) > 0:
                        c.drawRect(R, T.paint(T.with_alpha(0xFFC9C6CF, a * st.v["fx_blank"])))
                    c.restore()
                    T.rrect(c, X, Yy, WW, HH, 12, T.with_alpha(T.mix(FAINT, LAMP, st.f), a), 2 + st.f)
                if r:
                    pad = 0 if sh == "text" else 14 if sh == "box" else WW * 0.12
                    r.draw(c, X + pad, Yy + (HH - r.h) / 2, PAPER if sh != "text" else col, LAMP if sh == "text" else col, a)
                if lab:
                    lab.draw(c, X - 20, Yy + HH + 6, SOFT, PAPER, a)
            box = (X, Yy, WW, HH + (36 if lab else 0))
            self.add(it["id"], box, draw, values=vals, lamp=sh not in ("text",))


KINDS = {"statement": Statement, "bullets": Bullets, "compare": Compare, "equation": Equation, "symbols": Symbols, "theorem": Theorem, "derivation": Derivation, "flow": Flow, "bars": Bars,
         "plot": Plot, "matrix": Matrix, "tokens": Tokens, "canvas": Canvas}


def overlaps(pic: Picture) -> list[str]:
    """Boxes of text that sit on top of each other (only free drawing can cause this)."""
    if not isinstance(pic, Canvas):
        return []
    out = []
    its = {it["id"]: it for it in pic.d["items"]}
    es = [e for e in pic.els if e.text]
    for i, a in enumerate(es):
        for b in es[i + 1:]:
            ax, ay, aw, ah = a.box
            bx, by, bw, bh = b.box
            ix = min(ax + aw, bx + bw) - max(ax, bx)
            iy = min(ay + ah, by + bh) - max(ay, by)
            if ix <= 6 or iy <= 6:
                continue
            # one thing fully inside a box or circle that has no text of its own is a panel, and fine
            def inside(p, q, it):
                return (it["shape"] in ("box", "circle", "photo") and not it.get("text")
                        and p[0] >= q[0] - 1 and p[1] >= q[1] - 1 and p[0] + p[2] <= q[0] + q[2] + 1 and p[1] + p[3] <= q[1] + q[3] + 1)
            if inside(a.box, b.box, its[b.id]) or inside(b.box, a.box, its[a.id]):
                continue
            if its[a.id].get("over") or its[b.id].get("over"):
                continue
            out.append(f'items "{a.id}" and "{b.id}" overlap. Move one of them.')
    return out
