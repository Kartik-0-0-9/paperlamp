"""The maths of a video as text to read beside it: every symbol, claim and line of a derivation.

The browser draws MathML by itself, so nothing is loaded from the internet. The MathML is rebuilt
from a short list of allowed tags, because its LaTeX came from an AI.
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from html import escape

from . import mathtex

_TAGS = {"math", "mrow", "mi", "mn", "mo", "ms", "mtext", "mspace", "mfrac", "msqrt", "mroot", "msub", "msup", "msubsup", "munder", "mover",
         "munderover", "mtable", "mtr", "mtd", "mpadded", "mphantom", "menclose", "mstyle", "mmultiscripts", "mprescripts", "none"}
_ATTRS = {"stretchy", "fence", "form", "accent", "accentunder", "mathvariant", "linethickness", "lspace", "rspace", "width", "columnalign",
          "displaystyle", "scriptlevel", "separator", "minsize", "maxsize", "movablelimits", "notation"}


def mathml(tex: str, block=False) -> str:
    from latex2mathml.converter import convert
    src = mathtex.strip_groups(tex).strip().strip("$")
    if mathtex._BANNED.search(src):
        return f"<code>{escape(src)}</code>"
    for a, b in mathtex._REWRITES:
        src = a.sub(b, src)
    try:
        root = ET.fromstring(convert(src))
    except Exception:
        return f"<code>{escape(src)}</code>"

    def out(e):
        t = e.tag.split("}")[-1]
        inner = escape(e.text or "") + "".join(out(c) + escape(c.tail or "") for c in e)
        if t not in _TAGS:
            return inner
        at = "".join(f' {k}="{escape(v)}"' for k, v in e.attrib.items() if k in _ATTRS and re.fullmatch(r"[\w .%#-]*", v))
        if t == "math":
            at = f' display="{"block" if block else "inline"}"'
        return f"<{t}{at}>{inner}</{t}>"
    return out(root)


def rich(text) -> str:
    """Text with $maths$ and *emphasis*, as safe HTML."""
    res = []
    for part in re.split(r"(\$[^$]+\$)", str(text or "")):
        if len(part) > 2 and part[0] == part[-1] == "$":
            res.append(mathml(part[1:-1]))
        else:
            res.append(re.sub(r"\*([^*]+)\*", r"<b>\1</b>", escape(part)))
    return "".join(res)


def build(scene: dict, where: list) -> list[dict]:
    out = []
    for n, sh in enumerate(scene["shots"], 1):
        d, k = sh.get("data") or {}, sh.get("kind")
        rows = []
        if k == "equation":
            for ln in d.get("lines") or [{"tex": d.get("tex", "")}]:
                rows.append({"math": mathml(ln.get("tex", ""), True), "text": rich(ln.get("note"))})
            for lb in d.get("labels") or []:
                part = _group(ln_tex(d), lb.get("id"))
                rows.append({"math": mathml(part) if part else "", "text": rich(lb.get("text"))})
        elif k == "symbols":
            rows = [{"math": mathml(q.get("tex", "")), "text": rich(q.get("text"))} for q in d.get("items") or []]
        elif k == "theorem":
            g = d.get("assume") or []
            rows = [{"math": "", "text": "<b>Given</b> " + rich(q)} for q in (g if isinstance(g, list) else [g])]
            rows.append({"math": "", "text": "<b>Then</b> " + rich(d.get("claim"))})
        elif k == "derivation":
            for ln in d.get("lines") or []:
                rows.append({"math": mathml(ln.get("tex", ""), True), "text": rich(ln.get("why")),
                             "status": ln.get("_status", ""), "how": escape(ln.get("_how", "") or "")})
        else:
            continue
        head = sh.get("heading") or ""
        if k == "theorem":
            head = str(d.get("label") or "Claim") + (f": {d['name']}" if d.get("name") else "")
        links = []
        for w in where:
            if w["shot"] == n and w["label"] not in [x["label"] for x in links]:
                links.append({"label": w["label"], "link": w["link"]})
        out.append({"kind": k, "title": rich(head), "origin": sh.get("origin"), "rows": rows, "links": links[:4]})
    return out


def ln_tex(d):
    return " ".join(ln.get("tex", "") for ln in d.get("lines") or []) or d.get("tex", "")


def _group(tex, name):
    i = tex.find("\\hl{%s}" % name)
    if i < 0:
        return ""
    try:
        a = mathtex._balanced(tex, i + 3)
        return tex[a + 1:mathtex._balanced(tex, a) - 1]
    except mathtex.MathError:
        return ""
