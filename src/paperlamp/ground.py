"""Checks a scene against the paper's own words, numbers and equations.

Nothing here trusts what the AI says about where something is: a quote has to be found in the
text, and the section name shown on screen comes from the place where it was found.
"""
from __future__ import annotations

import difflib
import re
import unicodedata

from . import arxiv, mathtex
from .pictures import PictureError, formula, try_numbers

_SMALL = 12          # whole numbers up to this are ordinary words ("three tests"), not claims
_NUMS = re.compile(r"(?<![\w.])[-−–]?\d[\d,]*(?:\.\d+)?|(?<![\w.])[-−–]?\.\d+")


def toks(s: str) -> list[str]:
    s = unicodedata.normalize("NFKC", s).lower()
    s = re.sub(r"(\w)-\s+(\w)", r"\1\2", s)
    s = re.sub(r"\\(?:text|mathrm|mathbf|mathit|operatorname|mathcal)\b", " ", s)
    s = s.replace("−", "-")
    return re.findall(r"[a-z]+|\d+(?:\.\d+)?|[α-ωΔ]", s)


def label(sec: dict, b: dict | None = None) -> str:
    base = f"Section {sec['num']}" if sec["num"] and (not sec["appendix"] or sec["num"][0].isdigit()) else f"Appendix {sec['num']}" if sec["num"] else sec["title"]
    if b is not None:
        if b.get("page") and sec["title"] == "Start of the paper":
            base = f"Page {b['page']}"
        kind = {"eq": "Eq.", "table": "Table", "figure": "Figure"}.get(b["type"])
        if kind and b.get("num"):
            return f"{base}, {kind} {b['num']}" + (f", page {b['page']}" if b.get("page") else "")
        if b.get("in") and b["in"] != "Proof":
            return f"{base}, {b['in']}"
        if b.get("page") and not base.startswith("Page"):
            return f"{base}, page {b['page']}"
    return base


def _num(s: str) -> tuple[float, int]:
    s = s.replace(",", "").replace("−", "-").replace("–", "-")
    return float(s), len(s.split(".")[1]) if "." in s else 0


class Checker:
    def __init__(self, paper: dict):
        self.p = paper
        self.index = []             # (token list, [(start, section, block)])
        for sec in paper["sections"]:
            t, marks = [], []
            for b in sec["blocks"]:
                marks.append((len(t), sec, b))
                t += toks(b["text"])
            self.index.append((t, marks, " " + " ".join(t) + " "))
        self.abstract = toks(paper.get("abstract", ""))
        self.nums = {}
        for sec in paper["sections"] + [{"num": "", "title": "Abstract", "appendix": False, "blocks": [{"text": paper.get("abstract", "")}]}]:
            for b in sec["blocks"]:
                for m in _NUMS.findall(b["text"]):
                    v, d = _num(m)
                    self.nums.setdefault(round(abs(v), 6), []).append((d, sec["num"] or sec["title"]))
                    if m[0] in "-−–":
                        self.nums.setdefault(round(-abs(v), 6), []).append((d, sec["num"] or sec["title"]))
        self.eqs = [(sec, b, texkey(b["tex"])) for sec in paper["sections"] for b in sec["blocks"] if b["type"] == "eq"]
        self.eqs += [(sec, b, texkey(q)) for sec, b, _ in list(self.eqs) if len(b.get("parts") or []) > 1 for q in b["parts"] if len(q) > 5]
        self.inline = [(sec, b, texkey(m)) for sec in paper["sections"] for b in sec["blocks"] if b["type"] != "eq"
                       for m in re.findall(r"\$([^$]+)\$", b["text"]) if len(m) > 9]

    # ---- quotes
    def quote(self, q: str):
        """(section, block) where these words stand, or None."""
        want = toks(q)
        if len(want) < 4:
            return None
        s = " " + " ".join(want) + " "
        for t, marks, joined in self.index:
            i = joined.find(s)
            if i >= 0:
                return self._table(self._at(marks, joined[:i + 1].count(" ") - 1, len(want)), q)
        if (" " + " ".join(self.abstract) + " ").find(s) >= 0:
            sec = next((x for x in self.p["sections"] if x["title"] == "Abstract"), None) or \
                {"num": "", "title": "Abstract", "appendix": False, "blocks": []}
            return sec, (sec["blocks"] or [{"type": "p", "text": "", "anchor": ""}])[0]
        # small slips: allow about one word in ten to differ
        n, best = len(want), (0.0, None)
        wset = set(want)
        for t, marks, _ in self.index:
            hits = [1 if x in wset else 0 for x in t]
            run = sum(hits[:n])
            for i in range(0, max(1, len(t) - n + 1)):
                if i:
                    run += (hits[i + n - 1] if i + n - 1 < len(t) else 0) - hits[i - 1]
                if run >= 0.86 * n:
                    r = difflib.SequenceMatcher(None, want, t[i:i + n], autojunk=False).ratio()
                    if r > best[0]:
                        best = (r, (marks, i))
        if best[0] >= 0.88 and n >= 6:
            marks, i = best[1]
            t = next(t for t, m, _ in self.index if m is marks)[max(0, i - 2):i + n + 2]
            strict = lambda q: re.fullmatch(r"\d.*|not|no|never|without|cannot|t|less|more|lower|higher", q)      # a slip in one of these changes the meaning
            if all(want.count(x) <= t.count(x) for x in set(want) if strict(x)) and all(x in want for x in t[2:-2] if strict(x)):
                return self._at(marks, i, n)
        return None

    @staticmethod
    def _table(hit, q):
        """In a PDF, a row of numbers belongs to the table whose caption is on that page."""
        sec, b = hit
        if b.get("page") and b["type"] == "p" and len(_NUMS.findall(q)) >= 5 and len(_NUMS.findall(q)) * 2 >= len(q.split()):
            page = " ".join(x["text"] for x in sec["blocks"] if x.get("page") == b["page"])
            m = re.search(r"\bTable (\d+)\.", page[max(0, page.find(b["text"][:60])):])
            if m:
                return sec, {**b, "type": "table", "num": m.group(1)}
        return hit

    @staticmethod
    def _at(marks, i, n):
        mid = i + n // 2
        got = marks[0]
        for m in marks:
            if m[0] <= mid:
                got = m
        return got[1], got[2]

    # ---- numbers
    def number(self, v: float, dec: int, percent=False, where=None) -> str:
        """'here', 'elsewhere' or 'missing'."""
        if float(v).is_integer() and abs(v) <= _SMALL and dec == 0:
            return "here"
        found = "missing"
        forms = [(v, dec)]
        if percent:
            forms.append((v / 100, dec + 2))
        elif abs(v) <= 1:
            forms.append((v * 100, max(0, dec - 2)))
        for x, d in forms:
            for p, spots in self.nums.items():
                if abs(p - x) < 1e-9 or (abs(p - x) <= 0.5 * 10 ** -d + 1e-9 and any(s[0] > d for s in spots)):
                    if where is None or any(s[1] in where or any(s[1].startswith(w + ".") for w in where if w) for s in spots):
                        return "here"
                    found = "elsewhere"
        return found

    def spoken_numbers(self, text: str):
        t = re.sub(r"\$[^$]*\$", " ", text)
        t = re.sub(r"\b[A-Za-z][\w.]*-\d[\w.]*", " ", t)          # names such as GPT-4 or Qwen3
        for m in re.finditer(r"(?<![\w.])\d[\d,]*(?:\.\d+)?", t):
            v, d = _num(m.group().rstrip(","))
            pc = bool(re.match(r"\s*(%|per ?cent)", t[m.end():]))
            yield v, d, pc, m.group().rstrip(",")

    # ---- equations
    def equation(self, tex: str):
        k = texkey(mathtex.strip_groups(tex))
        k = re.sub(r"^(?:=|<|>|\\(?:geq?|leq?|iff|Leftrightarrow|Rightarrow|implies|equiv|approx)(?![a-zA-Z]))", "", k)
        if len(k) < 3:
            return None
        for sec, b, e in self.eqs + self.inline:
            if k == e or (len(k) >= 8 and _part_of(k, e)):
                return sec, b
        return None

    def nearest(self, tex: str):
        """The paper's equation that looks most like this one, to show what went wrong in the copying."""
        k, best = texkey(mathtex.strip_groups(tex)), (0.0, None)
        for _, b, e in self.eqs:
            r = difflib.SequenceMatcher(None, k, e, autojunk=False).ratio()
            if r > best[0]:
                best = (r, b)
        return best[1] if best[0] >= 0.75 else None

    # ---- a whole scene
    def check(self, scene: dict):
        """Adds _source to each shot. Returns (errors to repair, notes for the reader, sources)."""
        errors, notes, where = [], [], []
        for n, sh in enumerate(scene["shots"], 1):
            origin = sh.get("origin", "paper")
            spots = []
            for s in sh.get("sources") or []:
                q = s.get("quote") if isinstance(s, dict) else str(s)
                hit = self.quote(q or "")
                if hit:
                    if not any(hit[1] is x[1] for x in spots):
                        spots.append(hit)
                    where.append({"label": label(*hit), "link": arxiv.block_link(self.p, hit[1]), "quote": q.strip(), "shot": n})
                else:
                    msg = f'"{(q or "")[:90]}" is not in the paper\'s text'
                    errors.append(f"shot {n}: the source quote {msg}. Copy a sentence from the paper exactly.")
                    notes.append({"shot": n, "text": f"This quote was given as a source, but it {msg[msg.index('is not'):]}: “{(q or '')[:120]}”"})
            nums = {x[0]["num"] or x[0]["title"] for x in spots} or None
            if origin == "paper" and not spots:
                errors.append(f'shot {n}: a shot with "origin": "paper" needs at least one source quote that is really in the paper')
            # equations
            eq_hits, eqs = [], []
            if sh.get("kind") == "equation":
                d = sh.get("data") or {}
                eqs = [ln.get("tex", "") for ln in d.get("lines") or []] or [d.get("tex", "")]
                for t in eqs:
                    try:
                        hit = self.equation(t)
                    except mathtex.MathError:
                        continue
                    if hit:
                        eq_hits.append(hit)
                        where.append({"label": label(*hit), "link": arxiv.block_link(self.p, hit[1]), "quote": "", "shot": n})
                    elif origin == "paper":
                        near = self.nearest(t)
                        if near:
                            errors.append(f"shot {n}: this equation looks like {('equation ' + near['num']) if near['num'] else 'one in the paper'} but isn't the same. The paper has: {near['tex'][:600]}")
                        why = "This paper has no web version, so equations can't be compared automatically." if not self.eqs else \
                            "It doesn't match any numbered or displayed equation in the paper."
                        notes.append({"shot": n, "text": f"Compare this equation with the paper by eye. {why}", "tex": mathtex.strip_groups(t)})
            added = 0
            if sh.get("kind") == "derivation":
                for ln in (sh.get("data") or {}).get("lines") or []:
                    if not isinstance(ln, dict):
                        continue
                    try:
                        hit = self.equation(str(ln.get("tex", "")))
                    except mathtex.MathError:
                        continue
                    tx = mathtex.strip_groups(str(ln.get("tex", "")))
                    if hit and ln.get("basis") != "added":
                        ln["_status"] = "found"
                        eq_hits.append(hit)
                        where.append({"label": label(*hit), "link": arxiv.block_link(self.p, hit[1]), "quote": "", "shot": n})
                    elif ln.get("basis") == "added":
                        added += 1
                        ln["_status"] = "added"
                        if ln.get("check"):
                            try:
                                ln["_status"], ln["_how"] = "checked", try_numbers(ln["check"])[1]
                            except (PictureError, TypeError, KeyError) as e:
                                errors.append(f'shot {n}, line "{ln.get("id")}": {e}. Correct the step or its check, or leave the line out.')
                                ln["_status"] = "failed"
                        if ln["_status"] == "checked":
                            notes.append({"shot": n, "kind": "added", "tex": tx, "text": f"This step isn't in the paper. The AI added it, and it {ln['_how']}. That can catch a mistake, but it isn't a proof."})
                        else:
                            notes.append({"shot": n, "kind": "added", "tex": tx, "text": "This step isn't in the paper. The AI added it, and it hasn't been checked. Work it through yourself."})
                    else:
                        ln["_status"] = "unmatched"
                        if self.eqs:          # a paper read from its PDF has no LaTeX to compare with
                            near = self.nearest(str(ln.get("tex", "")))
                            errors.append(f'shot {n}, line "{ln.get("id")}": this maths is not in the paper as written. ' + (f"The nearest is: {near['tex'][:600]} " if near else "")
                                          + 'Copy the paper\'s LaTeX, or set "basis": "added" and give a "check".')
                        notes.append({"shot": n, "tex": tx, "text": "This line was given as the paper's, but no matching equation was found. Compare it by eye."})
            # numbers: in what is said, and in what is drawn
            derived = set()
            for st in sh.get("steps") or []:
                for dv in st.get("derived") or []:
                    try:
                        ops = [float(x) for x in re.findall(r"\d+(?:\.\d+)?", str(dv["how"]))]
                        val = formula(str(dv["how"]))(0.0)
                        dd = len(str(dv["value"]).split(".")[1]) if "." in str(dv["value"]) else 0
                        good = abs(val - float(dv["value"])) <= 0.5 * 10 ** -dd + 1e-9
                        if good and all(self.number(o, 6 if o != int(o) else 0) != "missing" for o in ops):
                            derived.add(round(abs(float(dv["value"])), 6))
                        else:
                            errors.append(f'shot {n}: {dv["value"]} is not what {dv["how"]} gives from the paper\'s numbers')
                    except (KeyError, ValueError, TypeError, PictureError, ZeroDivisionError):
                        errors.append(f"shot {n}: a derived number could not be worked out")
            bad = set()
            if origin == "paper":
                said = " ".join([str(st.get("say", "")) for st in sh.get("steps") or []] + [str(sh.get("heading") or "")] + _strings(sh.get("data")))
                for v, d, pc, raw in self.spoken_numbers(said):
                    if round(abs(v), 6) in derived:
                        continue
                    r = self.number(v, d, pc, nums)
                    if r == "missing":
                        bad.add(raw)
                    elif r == "elsewhere":
                        notes.append({"shot": n, "text": f"{raw}{'%' if pc else ''} is in the paper, but not in the part cited for this picture."})
                pc = "%" in str((sh.get("data") or {}).get("suffix", ""))
                for v in _drawn(sh):
                    if round(abs(v), 6) in derived:
                        continue
                    dd = len(repr(float(v)).split(".")[1]) if float(v) != int(v) else 0
                    if self.number(v, dd, pc, nums) == "missing":
                        bad.add(f"{v:g}")
                if bad:
                    lst = ", ".join(sorted(bad))
                    errors.append(f"shot {n}: these numbers are not in the paper: {lst}. Use only numbers from the paper, list a "
                                  '"derived" sum for ones you worked out, or mark the shot "origin": "illustration".')
                    notes.append({"shot": n, "text": f"These numbers were not found in the paper: {lst}."})
            labs = []
            for h in eq_hits + spots:
                if label(*h) not in labs:
                    labs.append(label(*h))
            shown = _short(labs)
            lines = (sh.get("data") or {}).get("lines") if sh.get("kind") == "derivation" else None
            eq_unmatched = any(isinstance(q, dict) and q.get("_status") in ("unmatched", "failed") for q in lines or []) or \
                sh.get("kind") == "equation" and len(eq_hits) < len([t for t in eqs if t]) and origin == "paper"
            if origin == "illustration":
                sh["_source"] = {"status": "illustration", "text": "Illustration, not the paper's data" + (f". Idea from {shown}" if shown else "")}
            elif spots and not bad and not eq_unmatched and added:
                sh["_source"] = {"status": "added", "text": f"{shown}. + marks steps that aren't in the paper"}
            elif spots and not bad and not eq_unmatched:
                sh["_source"] = {"status": "found", "text": shown}
            else:
                what = "Equation not matched, compare by eye" if eq_unmatched and not bad and spots else "Not matched to the paper, check this one"
                sh["_source"] = {"status": "unmatched", "text": what + (f" ({shown})" if shown else "")}
        labs = []
        for w in where:
            if w["label"] not in labs:
                labs.append(w["label"])
        scene["_where"] = _keep(labs)[:8]
        uniq = []
        for x in notes:
            if x not in uniq:
                uniq.append(x)
        scene["_unverified"] = sum(x.get("kind") != "added" for x in uniq)
        scene["_added"] = sum(x.get("kind") == "added" for x in uniq)
        return errors, uniq, where


def _short(labs: list[str]) -> str:
    keep = _keep(labs)
    return "; ".join(keep[:2]) + (" and more" if len(keep) > 2 else "")


def _keep(labs: list[str]) -> list[str]:
    """'Section 3, Eq. 3, page 5' says enough; drop labels that only repeat its section and page."""
    keep = []
    for x in sorted(labs, key=lambda q: -len(q.split(", "))):
        parts = set(x.split(", "))
        if not any(parts <= set(k.split(", ")) or (x.split(", ")[0] == k.split(", ")[0] and "page" in x and "Eq." not in x and "Eq." in k) for k in keep):
            keep.append(x)
    out = {}
    for x in sorted(keep, key=labs.index):         # 'Appendix A.5, Eq. 20 and Eq. 18, page 20'
        m = re.fullmatch(r"(.+), ((?:Eq\.|Table|Figure) \S+)(, page \d+)?", x)
        out.setdefault((m[1], m[3] or "") if m else (x, None), []).append(m[2] if m else "")
    return [k[0] if k[1] is None else f"{k[0]}, {' and '.join(v[:3])}{k[1]}" for k, v in out.items()]


def _strings(d):
    out = []
    if isinstance(d, dict):
        for k, v in d.items():
            if k in ("id", "from", "to", "tex", "formula", "tone", "icon", "shape", "photo", "effect", "align", "check", "basis", "_status", "_how"):
                continue
            out += _strings(v)
    elif isinstance(d, list):
        for v in d:
            out += _strings(v)
    elif isinstance(d, str):
        out.append(d)
    return out


def _drawn(sh):
    """The data values in a chart or table (not positions, axis ranges or curve formulas)."""
    d, k = sh.get("data") or {}, sh.get("kind")
    out = []
    if k == "bars":
        for r in d.get("rows") or []:
            out += r.get("values") if isinstance(r.get("values"), list) else [r.get("value")]
        for st in sh.get("steps") or []:
            for q in st.get("set") or []:
                out += q.get("values") if isinstance(q.get("values"), list) else [q.get("value")]
    elif k == "matrix":
        out = [v for r in d.get("values") or [] for v in (r if isinstance(r, list) else [])]
    elif k == "plot":
        for q in d.get("points") or []:
            out += [q.get("x"), q.get("y")]
        for c in d.get("curves") or []:
            for q in c.get("points") or []:
                out += list(q)
    elif k == "tokens":
        out = [q.get("weight") for q in d.get("links") or []]
    return [float(v) for v in out if isinstance(v, (int, float)) and not isinstance(v, bool)]


def texkey(t: str) -> str:
    """LaTeX with everything that only changes the look taken out, for comparing equations."""
    t = unicodedata.normalize("NFKC", t)
    t = re.sub(r"%.*", "", t)
    t = re.sub(r"\\(?:left|right|bigl?|bigr?|Bigl?|Bigr?|biggl?|biggr?|displaystyle|textstyle|limits|nolimits|nonumber|quad|qquad|"
               r"text|textrm|mathrm|mathit|mathbf|bm|boldsymbol|operatorname|mathsf|mathbin|mathrel|mathop|hskip|kern)\*?(?![a-zA-Z])", "", t)
    t = re.sub(r"\\color\{?[#\w]+\}?", "", t)
    t = t.replace("\\ast", "*").replace("\\star", "*").replace("\\dots", "...").replace("\\ldots", "...").replace("\\cdots", "...")
    t = t.replace("\\widehat", "\\hat").replace("\\widetilde", "\\tilde").replace("\\varepsilon", "\\epsilon").replace("\\dfrac", "\\frac").replace("\\tfrac", "\\frac")
    t = re.sub(r"\\[,;:!> ]|~|\\\\|&", "", t)
    t = re.sub(r"\\(?:label|tag)\{[^}]*\}", "", t)
    return _group_key(re.findall(r"\\[A-Za-z]+|\\.|\S", t)).rstrip(".,;")


_ARGS = {"\\frac": 2, "\\binom": 2, "\\sqrt": 1, "\\hat": 1, "\\tilde": 1, "\\bar": 1, "\\vec": 1, "\\dot": 1, "\\ddot": 1, "\\overline": 1, "\\underline": 1,
         "\\mathbb": 1, "\\mathcal": 1, "\\mathscr": 1, "\\mathfrak": 1}


def _group_key(q: list[str]) -> str:
    """x^2 and x^{2} read the same, a/(b+c) and (a/b)+c don't."""
    def arg(i):
        if i >= len(q):
            return "", i
        if q[i] != "{":
            if q[i] in _ARGS:
                return one(i)
            return q[i], i + 1
        d, k = 1, i + 1
        while k < len(q) and d:
            d += (q[k] == "{") - (q[k] == "}")
            k += 1
        return _group_key(q[i + 1:k - 1]), k

    def one(i):
        out, k = q[i], i + 1
        for _ in range(_ARGS[q[i]]):
            g, k = arg(k)
            out += "{" + g + "}"
        return out, k
    out, i = "", 0
    while i < len(q):
        if q[i] in "^_":
            both = []
            while i < len(q) and q[i] in "^_":
                g, k = arg(i + 1)
                both.append(q[i] + "{" + g + "}")
                i = k
            out += "".join(sorted(both))
        elif q[i] in _ARGS:
            g, i = one(i)
            out += g
        elif q[i] == "{":
            g, i = arg(i)
            out += g
        elif q[i] == "}":
            i += 1
        else:
            out += q[i]
            i += 1
    return out


_REL = r"(?:=|<|>|,|;|:|\\geq?|\\leq?|\\equiv|\\approx|\\propto|\\sim|\\in|\\iff|\\Leftrightarrow|\\Rightarrow|\\implies|\\text|\\to)"


def _part_of(k: str, e: str) -> bool:
    """k is a whole side, or whole chain of sides, of e. A formula with a term cut off is not."""
    i = e.find(k)
    while i >= 0:
        before, after = e[:i], e[i + len(k):]
        flat = all(before.count(a) == before.count(b) for a, b in ("()", "{}", "[]"))
        if flat and (not before or re.search(_REL + r"$|\.$", before)) and (not after or re.match(_REL + r"|\.$", after)):
            return True
        i = e.find(k, i + 1)
    return False
