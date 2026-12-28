"""Turns a checked scene description plus narration lengths into frames."""
from __future__ import annotations

import math
import re

import skia

from . import theme as T
from .pictures import KINDS, Equation, Matrix, Picture, PictureError, State, icon, overlaps

W, H = T.W, T.H
INTRO, OUTRO, FADE, PAUSE = 2.6, 4.2, 0.45, 0.42
REVEAL, STAGGER = 0.8, 0.14


def build_picture(shot: dict) -> Picture:
    kind = shot.get("kind")
    if kind not in KINDS:
        raise PictureError(f'unknown kind "{kind}". Use one of: {", ".join(KINDS)}')
    data = dict(shot.get("data") or {})
    if kind == "bars":
        later = []
        for s in shot.get("steps") or []:
            for q in s.get("set") or []:
                v = q.get("values") if isinstance(q.get("values"), list) else [q.get("value")]
                later += [float(z) for z in v if isinstance(z, (int, float)) and not isinstance(z, bool)]
        data["_later"] = later
    import copy
    return KINDS[kind](copy.deepcopy(data))


def names(pic: Picture, ids) -> set:
    out = set()
    for i in ids or []:
        out |= pic.expand(i) if isinstance(pic, Matrix) else {i}
    return out


def known_ids(pic: Picture) -> set:
    ids = set(pic.ids)
    if isinstance(pic, Equation):
        ids |= set(pic.gpos)
    return ids


def check_shot(shot: dict) -> list[str]:
    """Everything that would make this shot fail or look wrong. Empty means fine."""
    try:
        pic = build_picture(shot)
    except PictureError as e:
        return [str(e)]
    except (TypeError, KeyError, AttributeError, IndexError, ValueError) as e:
        return [f"the data for this picture has the wrong shape ({type(e).__name__}: {str(e)[:90]})"]
    out = list(pic.problems) + overlaps(pic)
    ids = known_ids(pic)
    steps = shot.get("steps")
    if not isinstance(steps, list) or not steps:
        return out + ['"steps" must be a list with at least one step']
    for n, s in enumerate(steps, 1):
        if not isinstance(s, dict) or not str(s.get("say") or "").strip():
            out.append(f'step {n} needs "say"')
            continue
        if len(s["say"].split()) > 60:
            out.append(f"step {n} is too long to say at once ({len(s['say'].split())} words). Keep it under 45 words.")
        if re.search(r"[\\${}^]|_\{", s["say"]):
            out.append(f'step {n}: "say" is read aloud, so write it in plain words with no LaTeX')
        for key in ("show", "focus"):
            for i in s.get(key) or []:
                if i not in ids:
                    out.append(f'step {n}: "{key}" names "{i}", which is not in this picture. It has: {", ".join(sorted(ids - {"_legend", "axes", "_frame"})[:20])}')
        for q in s.get("set") or []:
            e = next((e for e in pic.els if e.id == q.get("id")), None)
            if e is None or not e.values:
                out.append(f'step {n}: "set" cannot change "{q.get("id")}"')
                continue
            t = targets(q, e)
            if not t:
                out.append(f'step {n}: "set" on "{q.get("id")}" changes nothing')
            if "x" in t or "y" in t:
                bw, bh = e.box[2] / (T.STAGE[2] / 100), e.box[3] / (T.STAGE[3] / 36)
                if not (0 <= t.get("x", 0) and t.get("x", 0) + bw <= 100.5 and 0 <= t.get("y", 0) and t.get("y", 0) + bh <= 39.5):
                    out.append(f'step {n}: "set" moves "{q["id"]}" off the grid')
    return out


def targets(q: dict, e) -> dict:
    out = {}
    if isinstance(q.get("values"), list):
        out.update({f"v{i}": float(v) for i, v in enumerate(q["values"]) if f"v{i}" in e.values})
    elif "value" in q and "v0" in e.values:
        out["v0"] = float(q["value"])
    for k in ("x", "y", "opacity"):
        if k in q and k in e.values:
            out[k] = float(q[k])
    if "effect" in q:
        out.update({k: 1.0 if k == "fx_" + str(q["effect"]) else 0.0 for k in e.values if k.startswith("fx_")})
    return out


class Shot:
    def __init__(self, shot: dict, durs: list[float], t0: float):
        self.s, self.pic, self.t0 = shot, build_picture(shot), t0
        self.starts, t = [], 0.55
        for d in durs:
            self.starts.append(t)
            t += d + PAUSE
        self.durs = durs
        self.len = t + 0.35
        steps = shot["steps"]
        shown_at = {}
        for k, s in enumerate(steps):
            for i in names(self.pic, s.get("show")):
                shown_at.setdefault(i, k)
        self.born = {}
        per_step = {}
        for e in self.pic.els:
            if e.needs and e.id not in shown_at:
                continue
            k = shown_at.get(e.id, 0)
            n = per_step.get(k, 0)
            per_step[k] = n + 1
            base = 0.15 if k == 0 else self.starts[k]
            many = sum(1 for q in self.pic.els if shown_at.get(q.id, 0) == k)
            self.born[e.id] = base + n * min(STAGGER, 1.4 / max(1, many))
        for e in self.pic.els:
            if e.id not in self.born:
                self.born[e.id] = max([self.born.get(i, 0) for i in e.needs] or [0]) + 0.35
        self.focus = [names(self.pic, s.get("focus")) for s in steps]
        self.tracks = {}   # element id -> value -> [(time, from, to)]
        cur = {e.id: dict(e.values) for e in self.pic.els}
        for k, s in enumerate(steps):
            for q in s.get("set") or []:
                e = next(e for e in self.pic.els if e.id == q["id"])
                for key, v in targets(q, e).items():
                    if cur[e.id].get(key) != v:
                        self.tracks.setdefault(e.id, {}).setdefault(key, []).append((self.starts[k] + 0.15, cur[e.id][key], v))
                        cur[e.id][key] = v

    def light(self, t, member) -> tuple[float, float]:
        """(how lit, how dimmed) for something, given member(k) -> True, False or None (no focus in step k)."""
        f = d = 0.0
        for k in range(len(self.starts)):
            u = T.smooth((t - self.starts[k]) / 0.5)
            if u <= 0:
                break
            m = member(k)
            f = f + ((1.0 if m else 0.0) - f) * u
            d = d + ((1.0 if m is False else 0.0) - d) * u
        return f, d

    def draw(self, c, t):
        pic = self.pic
        eq = isinstance(pic, Equation)
        if eq:
            for g in pic.gpos:
                pic.lit[g] = self.light(t, lambda k, g=g: (g in self.focus[k]) if self.focus[k] else None)[0]
        # the lamp: a warm pool of light under whatever is being talked about
        gl = []
        for k in range(len(self.starts)):
            bs = [e.box for e in pic.els if e.id in self.focus[k] and e.lamp]
            if eq:
                bs += [pic.gpos[g] for g in self.focus[k] if g in pic.gpos]
            if bs:
                x0, y0 = min(b[0] for b in bs), min(b[1] for b in bs)
                x1, y1 = max(b[0] + b[2] for b in bs), max(b[1] + b[3] for b in bs)
                gl.append((k, (x0 + x1) / 2, (y0 + y1) / 2, (x1 - x0) / 2 + 120, (y1 - y0) / 2 + 110))
            else:
                gl.append((k, None, 0, 0, 0))
        pos, a = None, 0.0
        for k, *g in gl:
            u = T.smooth((t - self.starts[k]) / 0.6)
            if u <= 0:
                break
            if g[0] is None:
                a *= 1 - u
            else:
                pos = g if pos is None or a < 0.02 else [p + (q - p) * u for p, q in zip(pos, g)]
                a = a + (1 - a) * u
        if pos and a > 0.01:
            c.save()
            c.translate(pos[0], pos[1])
            c.scale(pos[2] / 100, pos[3] / 100)
            c.drawCircle(0, 0, 100, skia.Paint(AntiAlias=True, Shader=skia.GradientShader.MakeRadial(
                skia.Point(0, 0), 100, [T.with_alpha(T.LAMP, 0.20 * a), T.with_alpha(T.LAMP, 0.085 * a), T.with_alpha(T.LAMP, 0)], [0, 0.55, 1])))
            c.restore()
        for e in pic.els:
            p = T.ease((t - self.born[e.id]) / REVEAL)
            if p <= 0:
                continue

            def member(k, e=e):
                F = self.focus[k]
                if not F:
                    return None
                if e.id in F or any(i in F for i in e.follows):
                    return True
                if e.id in ("axes", "_legend", "_frame") or (eq and F & set(pic.gpos) and e.id not in pic.gpos):
                    return None
                return False
            f, d = self.light(t, member)
            v = dict(e.values)
            for key, tr in self.tracks.get(e.id, {}).items():
                for (ts, a0, a1) in tr:
                    if t >= ts:
                        v[key] = a0 + (a1 - a0) * T.smooth((t - ts) / 0.9)
            c.save()
            if not e.needs:
                c.translate(0, (1 - p) * 12)
            e.draw(c, State(p=p, f=f, d=d, t=t, v=v))
            c.restore()


def clean_say(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


def _fits(text):
    return len(T.Rich(text, 27, 1090, name="semi").lines) <= 2


def caption_pieces(text: str) -> list[str]:
    """Captions of at most two lines, cut between sentences where possible, then at commas, then anywhere."""
    out = []
    for sentence in re.split(r"(?<=[.?!:])\s+", text):
        if out and _fits(out[-1] + " " + sentence):
            out[-1] += " " + sentence
            continue
        while not _fits(sentence):
            words = sentence.split(" ")
            n = next(i for i in range(1, len(words) + 1) if not _fits(" ".join(words[:i + 1])))
            half = [i for i in range(1, n + 1) if words[i - 1][-1:] in ",;" and 2 < i < len(words) - 2]
            n = half[-1] if half else max(1, min(n, len(words) - 4))
            out.append(" ".join(words[:n]))
            sentence = " ".join(words[n:])
        out.append(sentence)
    return out


class Film:
    """One finished video: opening card, shots, and a closing card that lists the sources."""

    def __init__(self, scene: dict, durs: list[list[float]], captions=True):
        self.scene, self.caps = scene, captions
        self.shots, t = [], INTRO
        for s, d in zip(scene["shots"], durs):
            sh = Shot(s, d, t)
            self.shots.append(sh)
            t += sh.len
        self.end = t
        self.length = t + OUTRO
        self.cues = self._cues()

    def audio_marks(self):
        """(seconds, shot index, step index) for each piece of narration."""
        return [(sh.t0 + st, i, k) for i, sh in enumerate(self.shots) for k, st in enumerate(sh.starts)]

    def _cues(self):
        out = []
        for sh in self.shots:
            for s, st, d in zip(sh.s["steps"], sh.starts, sh.durs):
                chunks = [q.split(" ") for q in caption_pieces(clean_say(s["say"]))]
                tot = sum(len(" ".join(q)) for q in chunks)
                t = sh.t0 + st
                for q in chunks:
                    dt = d * len(" ".join(q)) / max(1, tot)
                    out.append((t, t + dt + (PAUSE * 0.8 if q is chunks[-1] else 0), " ".join(q)))
                    t += dt
        return out

    # ---- drawing
    def frame(self, c, t):
        c.clear(T.INK)
        if t < INTRO:
            self._intro(c, t)
            return
        if t >= self.end - FADE / 2:
            self._outro(c, t - self.end + FADE / 2)
            return
        for i, sh in enumerate(self.shots):
            if sh.t0 <= t < sh.t0 + sh.len:
                u = t - sh.t0
                a = min(T.smooth(u / FADE), T.smooth((sh.len - u) / FADE))
                if a < 1:
                    c.saveLayerAlpha(None, int(255 * a))
                self._head(c, sh.s, i)
                sh.draw(c, u)
                self._foot(c, sh.s)
                if a < 1:
                    c.restore()
        if self.caps:
            for a, b, txt in self.cues:
                if a <= t < b:
                    r = T.Rich(txt, 27, 1090, name="semi", align="center", line=1.25)
                    y = 571 + (74 - r.h) / 2
                    T.rrect(c, (W - r.w) / 2 - 20, y - 5, r.w + 40, r.h + 10, 12, 0xE00B0A10)
                    r.draw(c, (W - 1090) / 2, y, T.PAPER)
                    break
        self._bar(c, t)

    def _bar(self, c, t):
        c.drawRect(skia.Rect.MakeXYWH(0, H - 5, W * t / self.length, 5), T.paint(T.LAMP))

    def _head(self, c, s, i):
        lv = {"big": "Big picture", "deep": "Deep maths"}.get(self.scene.get("_level"))
        x = T.draw_text(c, self.scene["title"], 58, 52, "semi", 23, T.LAMP)
        if lv:
            T.draw_text(c, lv, x + 18, 52, "body", 23, T.FAINT)
        h = s.get("heading") or ""
        if h:
            r = T.fit(h, 1164, 52, 38, 26, name="head", strong="head", line=1.15)
            r.draw(c, 58, 66 + (46 - r.h) / 2, T.PAPER, T.LAMP)

    def _foot(self, c, s):
        info = s.get("_source") or {}
        ok = info.get("status")
        y = 678
        col, ic = {"found": (T.TONES["mint"], "check"), "illustration": (T.TONES["lilac"], "eye"),
                   "added": (T.TONES["mint"], "check")}.get(ok, (T.TONES["lamp"], "warning"))
        icon(c, ic, 58, y - 19, 24, col)
        txt, size = info.get("text", "Not checked against the paper"), 22
        while T.text_w(txt, "semi", size) > 900 and size > 17:
            size -= 1
        T.draw_text(c, txt, 92, y, "semi", size, T.mix(T.PAPER, col, 0.35))
        pid = self.scene.get("_paper", {}).get("tag", "")
        T.draw_text(c, pid, W - 58 - T.text_w(pid, "body", 21), y, "body", 21, T.SOFT)

    def _intro(self, c, t):
        a = min(T.smooth(t / 0.5), T.smooth((INTRO - t) / 0.4))
        p = self.scene.get("_paper", {})
        c.drawCircle(1040, 60, 620, skia.Paint(AntiAlias=True, Shader=skia.GradientShader.MakeRadial(
            skia.Point(1040, 60), 620, [T.with_alpha(T.LAMP, 0.30 * a), T.with_alpha(T.LAMP, 0.10 * a), T.with_alpha(T.LAMP, 0)], [0, 0.5, 1])))
        r = T.fit(self.scene["title"], 980, 260, 76, 44, name="headx", strong="headx", line=1.1)
        y = 330 - r.h / 2 + (1 - T.ease(t / 0.8)) * 16
        r.draw(c, 84, y, T.PAPER, T.LAMP, a)
        lv = {"big": "The big picture", "deep": "Deep maths"}.get(self.scene.get("_level"))
        if lv:
            T.draw_text(c, lv, 86, y - 34, "semi", 28, T.with_alpha(T.TONES["sky" if self.scene["_level"] == "big" else "lilac"], a))
        s = T.fit(p.get("title", ""), 1010, 74, 28, 22, name="semi")
        s.draw(c, 86, 560, T.PAPER, None, a)
        T.draw_text(c, p.get("byline", ""), 86, 560 + s.h + 32, "body", 24, T.with_alpha(T.SOFT, a))

    def _outro(self, c, t):
        a = T.smooth(t / 0.5)
        T.draw_text(c, self.scene["title"], 58, 52, "semi", 23, T.with_alpha(T.LAMP, a))
        tk = self.scene.get("takeaway") or "Read the section itself before you rely on this."
        r = T.fit(tk, 1100, 230, 50, 32, name="head", strong="head", line=1.18)
        r.draw(c, 58, 96, T.PAPER, T.LAMP, a)
        T.draw_text(c, "Check it in the paper", 58, 400, "bold", 27, T.with_alpha(T.PAPER, a))
        where = self.scene.get("_where") or []
        rr = T.fit("; ".join(where) if where else "No passage could be matched. Compare everything with the paper.", 1150, 76, 27, 21)
        rr.draw(c, 58, 416, T.TONES["mint"] if where else T.LAMP, None, a)
        n = self.scene.get("_unverified", 0)
        msg = "Every quote and number was matched to the paper's text by the app. The explanation can still be wrong." if not n else \
            f"{n} thing{'s' if n > 1 else ''} could not be matched to the paper's text. See the notes beside the video."
        if self.scene.get("_added"):
            k = self.scene["_added"]
            msg = f"{k} step{'s' if k > 1 else ''} marked + {'are' if k > 1 else 'is'} not in the paper: the AI filled {'them' if k > 1 else 'it'} in. " + msg
        q = T.fit(msg, 1150, 72, 24, 20)
        q.draw(c, 58, 520, T.SOFT, None, a)
        by = self.scene.get("_made_by", "")
        T.draw_text(c, by, 58, 640, "body", 22, T.with_alpha(T.SOFT, a))
        pid = self.scene.get("_paper", {}).get("tag", "")
        T.draw_text(c, pid, W - 58 - T.text_w(pid, "semi", 24), 640, "semi", 24, T.with_alpha(T.PAPER, a))
        self._bar(c, self.length)


def vtt(film: Film) -> str:
    def ts(s):
        return f"{int(s // 3600):02d}:{int(s % 3600 // 60):02d}:{s % 60:06.3f}"
    return "WEBVTT\n\n" + "\n\n".join(f"{ts(a)} --> {ts(b)}\n{x}" for a, b, x in film.cues) + "\n"
