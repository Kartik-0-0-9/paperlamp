"""From a link to finished videos. Every finished step is kept on disk, so nothing is done twice."""
from __future__ import annotations

import json
import os
import queue
import shutil
import subprocess
import sys
import threading
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path

from . import arxiv, config, mathnotes, prompts, voice
from .ground import Checker
from .llm import LLMError, OutOfFreeUse, ask_json, next_reset, writer
from .scene import check_shot

REPAIRS = 2
_lock = threading.RLock()


def folder(pid: str) -> Path:
    return config.LIBRARY / pid.replace("/", "_")


def job(pid):
    with _lock:
        return config.read_json(folder(pid) / "job.json")


def update(pid, **k):
    with _lock:
        j = config.read_json(folder(pid) / "job.json", {}) or {}
        j.update(k)
        config.write_json(folder(pid) / "job.json", j)
        return j


def update_video(pid, n, **k):
    with _lock:
        j = config.read_json(folder(pid) / "job.json")
        for v in j["videos"]:
            if v["n"] == n:
                v.update(k)
        config.write_json(folder(pid) / "job.json", j)


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# ---------------------------------------------------------------- checking a scene
def tidy(scene) -> dict:
    """Keep only what the drawing code knows, whatever the model sent."""
    if not isinstance(scene, dict) or not isinstance(scene.get("shots"), list):
        raise ValueError('the answer must be an object with "title", "takeaway" and "shots"')
    out = {"title": str(scene.get("title") or "")[:90], "takeaway": str(scene.get("takeaway") or "")[:220], "shots": []}
    for s in scene["shots"][:9]:
        if not isinstance(s, dict):
            continue
        out["shots"].append({
            "kind": s.get("kind"), "heading": str(s.get("heading") or "")[:80],
            "origin": "illustration" if s.get("origin") == "illustration" else "paper",
            "sources": [{"quote": str(q.get("quote") if isinstance(q, dict) else q)[:600]} for q in (s.get("sources") or [])[:4]],
            "data": s.get("data") if isinstance(s.get("data"), dict) else {},
            "steps": [{k: v for k, v in st.items() if k in ("say", "speak", "show", "focus", "set", "derived")} for st in (s.get("steps") or [])[:8] if isinstance(st, dict)],
        })
    return out


def problems(scene, checker):
    """(errors by shot number, errors as text, notes, sources)"""
    by = {}
    texts = []
    if not 2 <= len(scene["shots"]) <= 8:
        texts.append("use 4 to 8 shots")
    for n, s in enumerate(scene["shots"], 1):
        for e in check_shot(s):
            by.setdefault(n, []).append(e)
            texts.append(f"shot {n} ({s.get('kind')}): {e}")
    try:
        errs, notes, where = checker.check(scene)
    except Exception as e:      # odd data that check_shot has already complained about
        errs, notes, where = ([] if texts else [f"the scene can't be read ({type(e).__name__})"]), [], []
    return by, texts, errs, notes, where


def write_scene(w, paper, checker, video, cache, note):
    """Ask, check, send the problems back, and drop what still can't be drawn."""
    base = prompts.scene_prompt(video["title"], video["goal"], video.get("level", "big"), config.settings()["audience"]) + "\n\n" + prompts.paper_text(paper, w.chars, prompts.wanted_sections(paper, video))
    ask, best, model = base, None, ""
    for turn in range(REPAIRS + 1):
        last = ""
        try:
            raw, model = ask_json(w, prompts.RULES, ask, cache, video.get("tries", ""))
            last = json.dumps(raw, ensure_ascii=False)
            sc = tidy(raw)
            by, draw, truth, notes, where = problems(sc, checker)
            score = (len(draw), len(truth))
            if best is None or score < best[0]:
                best = (score, sc, by, notes, where)
            if not draw and not truth:
                break
            issues = draw + truth
        except ValueError as e:
            issues = [str(e)]
        except OutOfFreeUse:
            if best is not None and best[0][0] == 0:
                break               # what we have can be drawn; its open points are shown as notes
            raise
        if turn < REPAIRS:
            note(f"Fixing {len(issues)} problem{'s' if len(issues) > 1 else ''} in the scene (try {turn + 2} of {REPAIRS + 1})")
            ask = base + prompts.FIX.format(last=last[:30000], problems="\n".join("- " + i for i in issues[:25]))
    if best is None:
        raise LLMError("the model never gave a usable scene")
    _, sc, by, notes, where = best
    dropped = sorted(by)
    if dropped:
        keep = [s for n, s in enumerate(sc["shots"], 1) if n not in by]
        if len(keep) < 2:
            raise LLMError("too many of its pictures couldn't be drawn: " + "; ".join(x for v in by.values() for x in v)[:300])
        sc["shots"] = keep
        _, notes, where = checker.check(sc)
        notes.append({"shot": 0, "text": f"{len(dropped)} picture{'s were' if len(dropped) > 1 else ' was'} left out because {'they' if len(dropped) > 1 else 'it'} couldn't be drawn correctly."})
        sc["_unverified"] = len(notes)
    return sc, notes, where, model


# ---------------------------------------------------------------- drawing
def draw(scene, audio, work: Path, s: dict, progress=lambda f: None, timeout=3600):
    """Run the drawing process with nothing in its environment but a path."""
    config.write_json(work / "scene.json", {"scene": scene, "audio": audio,
                                            "options": {"fps": s["fps"], "height": s["height"], "captions": s["captions"]}})
    env = {"PATH": "/usr/bin:/bin", "HOME": str(work), "LANG": "C.UTF-8", "TMPDIR": str(work), "XDG_CACHE_HOME": str(work)}
    for k in ("LD_LIBRARY_PATH", "PAPERLAMP_ALLOW_PARTIAL_LOCK"):
        if os.environ.get(k):
            env[k] = os.environ[k]
    with open(work / "draw.log", "w") as log:
        p = subprocess.Popen([sys.executable, "-I", "-B", str(Path(__file__).parent / "render_worker.py"), str(work)],
                             stdout=subprocess.PIPE, stderr=log, stdin=subprocess.DEVNULL, env=env, cwd=work, text=True, start_new_session=True)
        killer = threading.Timer(timeout, p.kill)
        killer.start()
        result = {}
        try:
            for line in p.stdout:
                try:
                    m = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if "progress" in m:
                    progress(m["progress"])
                else:
                    result.update(m)
            p.wait()
        finally:
            p.stdout.close()
            killer.cancel()
    if not result.get("done"):
        tail = (work / "draw.log").read_text(errors="replace").strip().splitlines()[-1:] or [""]
        raise RuntimeError(result.get("error") or f"the drawing process stopped (code {p.returncode}) {tail[0][:200]}")
    shutil.rmtree(work / "fontconfig", ignore_errors=True)
    return result


# ---------------------------------------------------------------- one paper, start to finish
def run(pid: str, stop=lambda: False):
    s = config.settings()
    d = folder(pid)
    j = job(pid)
    s["voice"] = j.get("voice") or s["voice"]
    update(pid, state="working", note="Starting", error="")
    paper = config.read_json(d / "paper.json")
    if paper is None:
        update(pid, state="working", note="Asking arXiv for the paper's details")
        paper = arxiv.get_paper(j["link"], note=lambda t: update(pid, note=t))
        config.write_json(d / "paper.json", paper)
    update(pid, title=paper["title"], authors=paper["authors"], version=paper["version"], url=paper["url"], source=paper["source"], published=paper["published"])
    checker = Checker(paper)
    w = writer(s)
    j = job(pid)
    if not j.get("videos"):
        update(pid, note="Choosing the ideas worth animating")
        big, deep = (max(0, min(5, int(j[k] if j.get(k) is not None else s[k]))) for k in ("big", "deep"))
        if not big + deep:
            big = 1
        plan, model = ask_json(w, prompts.RULES, prompts.plan_prompt(big, deep, s["audience"]) + "\n\n" + prompts.paper_text(paper, w.chars), d / "answers", j.get("tries", ""))
        got = [v for v in (plan.get("videos") if isinstance(plan, dict) else None) or [] if isinstance(v, dict) and v.get("title") and v.get("goal")]
        vids = [v for v in got if v.get("level") != "deep"][:big] + [v for v in got if v.get("level") == "deep"][:deep]
        if not vids:
            raise LLMError("The model didn't pick any ideas. Press Try again.")
        update(pid, model=model, videos=[{"n": i, "level": "deep" if v.get("level") == "deep" else "big", "title": str(v["title"])[:90], "goal": str(v["goal"])[:300], "sections": v.get("sections"), "equations": v.get("equations"),
                                          "tables": v.get("tables"), "state": "waiting", "note": ""} for i, v in enumerate(vids, 1)])
    for v in job(pid)["videos"]:
        if stop():
            return
        if v["state"] in ("done", "skipped"):
            continue
        n, work = v["n"], d / f"video-{v['n']}"
        work.mkdir(parents=True, exist_ok=True)
        say = lambda t, st="writing": update_video(pid, n, state=st, note=t)
        update(pid, note=f"Video {n} of {len(job(pid)['videos'])}")
        try:
            got = config.read_json(work / "checked.json")
            if got is None:
                say("Writing the scene")
                sc, notes, where, model = write_scene(w, paper, checker, v, d / "answers", say)
                sc["_paper"] = {"title": paper["title"], "byline": byline(paper), "tag": f"arXiv {paper['id']}{paper['version']}"}
                sc["_level"] = v.get("level", "big")
                sc["_made_by"] = f"Scene written by {model if model != 'recorded' else 'a recorded test answer'}, drawn by Paperlamp. AI can be wrong."
                got = {"scene": sc, "notes": notes, "where": where, "model": model}
                config.write_json(work / "checked.json", got)
            say("Recording the narration", "speaking")
            audio, used = voice.narrate(got["scene"], work, s["voice"], s, lambda t: say(t, "speaking"))
            say("Drawing", "drawing")
            last = [0.0]

            def prog(f):
                if time.monotonic() - last[0] > 0.8:
                    last[0] = time.monotonic()
                    update_video(pid, n, progress=f)
            for old in ("video.mp4", "poster.jpg", "captions.vtt"):
                (work / old).unlink(missing_ok=True)
            r = draw(got["scene"], audio, work, s, prog)
            for f in work.glob("say-*.wav"):
                f.unlink()
            update_video(pid, n, state="done", note="", progress=1, seconds=r["seconds"], voice=used, model=got["model"], notes=got["notes"],
                         where=got["where"], takeaway=got["scene"]["takeaway"], script=script(got["scene"], r["marks"]), maths=mathnotes.build(got["scene"], got["where"]), made=now())
        except OutOfFreeUse:
            update_video(pid, n, state="waiting", note="")
            raise
        except LLMError as e:
            if any(q in str(e) for q in ("key", "reach", "isn't available where", "isn't running")):
                update_video(pid, n, state="waiting", note="")
                raise
            update_video(pid, n, state="skipped", note=f"Left out: {e}")
        except Exception as e:
            traceback.print_exc()
            update_video(pid, n, state="skipped", note=f"Left out: {type(e).__name__}: {str(e)[:220]}")
    vs = job(pid)["videos"]
    ok = sum(v["state"] == "done" for v in vs)
    update(pid, state="done" if ok else "error", note="", error="" if ok else "None of the videos worked. Press Try again.", finished=now())


def script(scene, marks):
    """What is said, shot by shot, with the second each shot starts."""
    return [{"at": t, "heading": s["heading"] or "", "text": " ".join(str(st["say"]) for st in s["steps"])} for s, t in zip(scene["shots"], marks)]


def byline(p):
    a = p["authors"]
    names = ", ".join(a[:3]) + (f" and {len(a) - 3} more" if len(a) > 3 else "")
    return f"{names}  ·  arXiv {p['id']}{p['version']}  ·  {p['published'][:4]}"


class Engine:
    """Works through papers one at a time in the background."""

    def __init__(self):
        self.q, self.current, self._stop = queue.Queue(), None, set()
        threading.Thread(target=self._loop, daemon=True).start()
        threading.Thread(target=self._wake, daemon=True).start()
        for f in sorted(config.LIBRARY.glob("*/job.json")):
            j = config.read_json(f) or {}
            if j.get("state") in ("queued", "working"):      # the app was closed in the middle
                self.add(j["id"])

    def add(self, pid):
        self._stop.discard(pid)
        update(pid, state="queued", note="Waiting its turn", error="")
        self.q.put(pid)

    def new(self, link, big=None, deep=None, voice_id=None):
        pid, ver = arxiv.paper_id(link)
        old = job(pid)
        if old:
            return pid, False
        update(pid, id=pid, link=pid + ver, title="", authors=[], created=now(), big=big, deep=deep, voice=voice_id, videos=[], state="queued", note="Waiting its turn", error="")
        self.q.put(pid)
        return pid, True

    def stop(self, pid):
        self._stop.add(pid)
        if job(pid) and job(pid).get("state") in ("queued", "out_of_use"):
            update(pid, state="paused", note="Paused. Finished videos are kept.")

    def again(self, pid):
        """Carry on, or try the failed videos once more with fresh answers."""
        with _lock:
            j = job(pid)
            if not j or j["state"] in ("queued", "working"):
                return
            if not j.get("videos"):
                j["tries"] = int(j.get("tries") or 0) + 1
            for v in j.get("videos") or []:
                if v["state"] == "skipped":
                    v.update(state="waiting", note="", tries=int(v.get("tries") or 0) + 1)
                    (folder(pid) / f"video-{v['n']}" / "checked.json").unlink(missing_ok=True)
            config.write_json(folder(pid) / "job.json", j)
        self.add(pid)

    def remove(self, pid):
        """Forget a paper and its videos. Refused while it is being worked on."""
        with _lock:
            j = job(pid)
            if not j or j["state"] in ("queued", "working") or self.current == pid:
                return False
            shutil.rmtree(folder(pid))
            return True

    def _loop(self):
        while True:
            pid = self.q.get()
            if job(pid) is None or job(pid).get("state") != "queued":
                continue
            self.current = pid
            try:
                run(pid, stop=lambda: pid in self._stop)
                if pid in self._stop and job(pid):
                    update(pid, state="paused", note="Paused. Finished videos are kept.")
            except OutOfFreeUse as e:
                t = next_reset()
                update(pid, state="out_of_use", note=str(e), again=t.isoformat())
            except (arxiv.PaperError, LLMError) as e:
                update(pid, state="error", note="", error=str(e))
            except Exception as e:
                traceback.print_exc()
                update(pid, state="error", note="", error=f"Something broke: {type(e).__name__}: {str(e)[:200]}")
            finally:
                self.current = None
                self._stop.discard(pid)

    def _wake(self):
        """When the free limits reset, carry on by itself if the app is open."""
        while True:
            time.sleep(60)
            for f in list(config.LIBRARY.glob("*/job.json")):
                j = config.read_json(f) or {}
                if j.get("state") == "out_of_use" and j.get("again") and datetime.now(timezone.utc) > datetime.fromisoformat(j["again"]):
                    self.add(j["id"])
