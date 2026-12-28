"""Gets one paper from arXiv and turns it into labelled text.

Follows arXiv's own rules: details come from the official API, one request at a time with a
pause between them, a paper is fetched once and kept for your own study, and every page links
back to arXiv. https://info.arxiv.org/help/api/tou.html
"""
from __future__ import annotations

import io
import re
import threading
import time
import unicodedata
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

UA = "Paperlamp/1.0 (personal study tool; one paper at a time)"
API = "https://export.arxiv.org/api/query?id_list="
_ID = re.compile(r"(?<![\d.])(\d{4}\.\d{4,5}|[a-z-]+(?:\.[A-Z]{2})?/\d{7})(v\d+)?(?!\d)")
_lock = threading.Lock()
_last = {}
GAP = {"export.arxiv.org": 3.2, "arxiv.org": 15.0}     # the API terms ask for 3 s; the site's robots file asks for 15 s


class PaperError(Exception):
    """Something the user should read."""


def paper_id(link: str) -> tuple[str, str]:
    """('1706.03762', 'v7' or '') from a link or a bare number."""
    s = link.strip()
    if re.match(r"^[a-z]+://", s, re.I):
        host = re.sub(r"^[a-z]+://", "", s, flags=re.I).split("/")[0].lower().split(":")[0]
        if host not in ("arxiv.org", "www.arxiv.org", "export.arxiv.org", "browse.arxiv.org", "alphaxiv.org", "www.alphaxiv.org"):
            raise PaperError("That isn't an arXiv link. Paste one like arxiv.org/abs/1706.03762.")
    m = _ID.search(s)
    if not m or len(s) > 300:
        raise PaperError("I can't see an arXiv number in that. Paste a link like arxiv.org/abs/1706.03762.")
    return m.group(1), m.group(2) or ""


def fetch(url: str, limit=60_000_000, opener=None) -> bytes:
    host = url.split("/")[2]
    with _lock:
        wait = _last.get(host, 0) + GAP.get(host, 3.2) - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with (opener or urllib.request.urlopen)(req, timeout=60) as r:
                data = r.read(limit + 1)
        finally:
            _last[host] = time.monotonic()
    if len(data) > limit:
        raise PaperError("This paper's file is too large to read.")
    return data


def details(pid: str, ver="", get=fetch) -> dict:
    try:
        root = ET.fromstring(get(API + pid + ver))
    except urllib.error.HTTPError as e:
        raise PaperError(f"arXiv answered with error {e.code}. Wait a minute and try again.") from None
    except (urllib.error.URLError, TimeoutError, ConnectionError):
        raise PaperError("I can't reach arXiv. Check your internet connection and try again.") from None
    except ET.ParseError:
        raise PaperError("arXiv sent something I can't read. Wait a minute and try again.") from None
    ns = {"a": "http://www.w3.org/2005/Atom", "x": "http://arxiv.org/schemas/atom"}
    e = root.find("a:entry", ns)
    title = re.sub(r"\s+", " ", (e.findtext("a:title", "", ns) if e is not None else "")).strip()
    if e is None or not title or title == "Error":
        raise PaperError(f"arXiv has no paper with the number {pid}{ver}.")
    full = (e.findtext("a:id", "", ns) or "").rsplit("/abs/", 1)[-1]
    m = _ID.search(full)
    return {
        "id": pid, "version": (m.group(2) if m and m.group(2) else ver or "v1"), "title": title,
        "authors": [re.sub(r"\s+", " ", a.findtext("a:name", "", ns)).strip() for a in e.findall("a:author", ns)],
        "abstract": re.sub(r"\s+", " ", e.findtext("a:summary", "", ns)).strip(),
        "published": (e.findtext("a:published", "", ns) or "")[:10],
        "url": f"https://arxiv.org/abs/{pid}",
    }


# ---------------------------------------------------------------- arXiv's HTML version
def _cls(el):
    return el.get("class") or []


def _text(el) -> str:
    """Readable text, with every formula kept as $LaTeX$."""
    from bs4 import NavigableString, Tag
    out = []

    def walk(n):
        for c in n.children:
            if isinstance(c, NavigableString):
                if type(c) is NavigableString:
                    out.append(str(c))
            elif isinstance(c, Tag):
                if c.name == "math":
                    t = (c.get("alttext") or "").strip()
                    if t:
                        out.append(f"${t}$")
                elif c.name in ("script", "style", "svg", "button") or {"ltx_note", "ltx_ERROR"} & set(_cls(c)):
                    continue
                else:
                    walk(c)
                    if c.name in ("td", "th"):
                        out.append(" | ")
                    elif c.name in ("tr", "br", "p", "li", "div"):
                        out.append(" ")
    walk(el)
    return re.sub(r"\s+", " ", "".join(out)).strip()


def _inside(el) -> str:
    """'Proposition 5' or 'Proof', when this stands inside one."""
    th = el.find_parent(class_=["ltx_theorem", "ltx_proof"])
    if th is None:
        return ""
    if "ltx_proof" in _cls(th):
        return "Proof"
    t = th.find(class_="ltx_title_theorem")
    m = re.match(r"\s*([A-Z][a-z]+\s+[\w.]*\d[\w.]*)", t.get_text(" ", strip=True)) if t else None
    return m.group(1).rstrip(".") if m else ""


def parse_html(html: bytes | str) -> list[dict]:
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(html, "lxml")
    doc = soup.find(class_="ltx_document") or soup.find("article")
    if doc is None:
        return []
    for bad in doc.find_all(class_=["ltx_bibliography", "ltx_TOC", "ltx_pagination", "ltx_dates", "ltx_authors"]):
        bad.decompose()
    sections, cur = [], None
    seen = set()

    def section(num, title, anchor, appendix):
        nonlocal cur
        cur = {"num": num, "title": title, "anchor": anchor, "appendix": appendix, "blocks": []}
        sections.append(cur)

    def tag_of(el, kind):
        t = el.find(class_=f"ltx_tag_{kind}")
        return re.sub(r"[^\w.]+", " ", t.get_text()).replace("Table", "").replace("Figure", "").strip() if t else ""

    ab = doc.find(class_="ltx_abstract")
    if ab is not None:
        section("", "Abstract", ab.get("id") or "abstract", False)
        cur["blocks"].append({"type": "p", "text": re.sub(r"^\s*Abstract\s*", "", _text(ab)), "anchor": ab.get("id") or ""})
        ab.decompose()
    for el in doc.find_all(True):
        if id(el) in seen or el.name is None:
            continue
        cl = set(_cls(el))
        if el.name in ("h2", "h3", "h4", "h5", "h6") and "ltx_title" in cl:
            if cl & {"ltx_title_section", "ltx_title_subsection", "ltx_title_subsubsection", "ltx_title_appendix"}:
                box = el.parent
                num = el.find(class_="ltx_tag")
                n = re.sub(r"^\s*(Appendix)\s*", "", num.get_text(" ", strip=True)).strip(" .") if num else ""
                full = _text(el)
                if num:
                    full = full.replace(_text(num), "", 1).strip()
                section(n, full, box.get("id") or "", "ltx_title_appendix" in cl or bool(re.match(r"^[A-Z](\.|$)", n)))
            elif cur is not None and cl & {"ltx_title_theorem", "ltx_title_proof"}:
                cur["blocks"].append({"type": "p", "text": _text(el), "anchor": el.parent.get("id") or "", "in": _inside(el)})
            elif cur is not None and "ltx_title_paragraph" in cl:
                cur["blocks"].append({"type": "p", "text": _text(el), "anchor": el.parent.get("id") or ""})
            for d in el.find_all(True):
                seen.add(id(d))
            continue
        if cur is None:
            if cl & {"ltx_para", "ltx_equation", "ltx_equationgroup"}:
                section("", "Start of the paper", "", False)
            else:
                continue
        kind = None
        if el.name in ("table", "div") and cl & {"ltx_equation", "ltx_equationgroup"}:
            rows = [r for r in el.find_all(class_="ltx_equation")] if "ltx_equationgroup" in cl else [el]
            rows = rows or [el]
            for r in rows:
                parts = [(m.get("alttext") or "").strip() for m in r.find_all("math")]
                tex = " ".join(parts)
                if tex.strip():
                    cur["blocks"].append({"type": "eq", "tex": tex.strip(), "num": tag_of(r, "equation") or tag_of(r, "equationgroup"),
                                          "parts": parts, "text": f"${tex.strip()}$", "anchor": r.get("id") or el.get("id") or "", "in": _inside(el)})
            kind = True
        elif el.name == "figure" and cl & {"ltx_table", "ltx_figure", "ltx_float", "ltx_algorithm"}:
            is_t = "ltx_table" in cl
            cap = el.find("figcaption")
            ct = _text(cap) if cap else ""
            m = re.match(r"^\s*(?:Table|Figure|Fig\.?|Algorithm)\s*([\w.]+?)\s*[:.]", ct)
            body = ""
            if is_t or "ltx_algorithm" in cl:
                if cap:
                    cap.extract()
                body = _text(el)
            cur["blocks"].append({"type": "table" if is_t else "figure", "num": m.group(1) if m else "", "text": (ct + " " + body).strip(),
                                  "anchor": el.get("id") or ""})
            kind = True
        elif el.name == "p" and "ltx_p" in cl:
            t = _text(el)
            if t:
                par = el.find_parent(class_="ltx_para")
                cur["blocks"].append({"type": "p", "text": t, "anchor": (par.get("id") if par else "") or el.get("id") or "", "in": _inside(el)})
            kind = True
        if kind:
            for d in el.find_all(True):
                seen.add(id(d))
    return [s for s in sections if s["blocks"]]


# ---------------------------------------------------------------- PDF, for papers with no HTML version
_HEAD = re.compile(r"^(?:(\d{1,2}(?:\.\d{1,2}){0,2}|[A-Z](?:\.\d{1,2}){0,2})\.?\s+)([A-Z][^\n]{2,80})$")


def parse_pages(pages: list[str]) -> list[dict]:
    """Sections from plain page text. Headings must come in order (1, 2, 2.1 ... then A, B), which
    keeps running heads and numbered lists from being taken for sections."""
    from collections import Counter
    edge = Counter()
    for pg in pages:
        ls = [q.strip() for q in pg.split("\n") if q.strip()]
        edge.update(set(ls[:2] + ls[-2:]))
    running = {k for k, v in edge.items() if v >= max(3, len(pages) // 8)}
    out = [{"num": "", "title": "Start of the paper", "anchor": "page=1", "appendix": False, "blocks": []}]
    stop, top, last, ended = False, 0, (), False
    for n, page in enumerate(pages, 1):
        buf = []

        def flush():
            t = re.sub(r"(\w)-\s*\n\s*(\w)", r"\1\2", "\n".join(buf))
            t = re.sub(r"\s+", " ", t).strip()
            if len(t) > 1:
                out[-1]["blocks"].append({"type": "p", "text": t, "anchor": f"page={n}", "page": n})
            buf.clear()
        for ln in page.split("\n"):
            s = ln.strip()
            if s in running or re.fullmatch(r"\d{1,3}", s) and not buf:
                continue
            if re.fullmatch(r"(References|Bibliography|REFERENCES)", s):
                flush()
                stop = ended = True
                continue
            m = _HEAD.match(s)
            if m and not s.endswith((".", ",", ";")) and len(s.split()) <= 14 and not re.search(r"\.{4,}| \d+$", s):
                key = tuple(int(q) if q.isdigit() else q for q in m.group(1).split("."))
                if isinstance(key[0], int):
                    fits = not isinstance(top, str) and (key == (top + 1,) if len(key) == 1 else key[0] == top and key > last)
                else:
                    cur = ord(top) if isinstance(top, str) else 64
                    fits = (isinstance(top, str) or top >= 2) and (key == (chr(cur + 1),) if len(key) == 1 else key[0] == top and key > last)
                if fits:
                    flush()
                    stop, top, last = False, key[0], key
                    out.append({"num": m.group(1), "title": m.group(2).strip(), "anchor": f"page={n}", "appendix": ended or isinstance(key[0], str) or m.group(2).lower().startswith("appendi"), "blocks": []})
                    continue
            if not stop:
                buf.append(ln)
                if len(buf) > 14 and s.endswith("."):
                    flush()
        flush()
    return [s for s in out if s["blocks"]]


def parse_pdf(data: bytes) -> list[dict]:
    from pypdf import PdfReader
    try:
        rd = PdfReader(io.BytesIO(data))
        pages = [unicodedata.normalize("NFKC", p.extract_text() or "") for p in rd.pages[:120]]
    except Exception:
        raise PaperError("I couldn't read this paper's PDF.") from None
    if sum(len(p) for p in pages) < 1500:
        raise PaperError("This PDF has no readable text. It may be a scan.")
    return parse_pages(pages)


def get_paper(link: str, get=fetch, note=lambda s: None) -> dict:
    pid, ver = paper_id(link)
    note("Asking arXiv for the paper's details")
    p = details(pid, ver, get)
    p["fetched"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    v = p["id"] + p["version"]
    note("Reading the paper")
    secs, src = [], "html"
    try:
        secs = parse_html(get(f"https://arxiv.org/html/{v}"))
    except urllib.error.HTTPError as e:
        if e.code not in (404, 400, 410):
            raise PaperError(f"arXiv answered with error {e.code}. Wait a few minutes and try again.") from None
    except (urllib.error.URLError, TimeoutError, ConnectionError):
        raise PaperError("The connection to arXiv dropped. Try again.") from None
    if sum(len(b["text"]) for s in secs for b in s["blocks"]) < 3000:
        note("No web version, so reading the PDF")
        src = "pdf"
        try:
            secs = parse_pdf(get(f"https://arxiv.org/pdf/{v}"))
        except urllib.error.HTTPError as e:
            raise PaperError(f"arXiv answered with error {e.code} for the PDF.") from None
        except (urllib.error.URLError, TimeoutError, ConnectionError):
            raise PaperError("The connection to arXiv dropped. Try again.") from None
    p["source"], p["sections"] = src, secs
    return p


def block_link(p: dict, b: dict) -> str:
    v = p["id"] + p["version"]
    if p["source"] == "pdf":
        return f"https://arxiv.org/pdf/{v}#{b.get('anchor', '')}"
    return f"https://arxiv.org/html/{v}" + (f"#{b['anchor']}" if b.get("anchor") else "")
