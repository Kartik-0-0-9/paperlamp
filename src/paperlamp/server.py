"""The page you use, served only to this computer."""
from __future__ import annotations

import re
import shutil
from pathlib import Path

from flask import Flask, abort, jsonify, request, send_from_directory

from . import __version__, config, llm, mathnotes, voice
from .arxiv import PaperError
from .pipeline import Engine, folder, job

WEB = Path(__file__).parent / "web"
FONTS = Path(__file__).parent / "fonts"
SAMPLES = config.APP / "samples"
CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; media-src 'self'; font-src 'self'; connect-src 'self'; "
       "manifest-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
MEDIA = {"video.mp4", "poster.jpg", "captions.vtt"}


def _short(j, sample=False):
    vs = j.get("videos") or []
    first = next((v["n"] for v in vs if v["state"] == "done"), None)
    return {"key": j["key"], "sample": sample, "title": j.get("title") or j.get("link"), "authors": j.get("authors") or [], "state": j["state"],
            "note": j.get("note", ""), "error": j.get("error", ""), "again": j.get("again"), "created": j.get("created", ""), "poster": first,
            "done": sum(v["state"] == "done" for v in vs), "total": len(vs), "minutes": round(sum(v.get("seconds", 0) for v in vs) / 60, 1)}


def _full(j, sample=False):
    out = {**_short(j, sample), "id": j.get("id"), "version": j.get("version"), "url": j.get("url"), "published": j.get("published"),
           "source": j.get("source"), "videos": []}
    for v in j.get("videos") or []:
        q = {k: v.get(k) for k in ("n", "level", "title", "goal", "state", "note", "progress", "seconds", "voice", "model", "takeaway", "maths", "where", "script", "made")}
        q["notes"] = [{**n, "math": mathnotes.mathml(n["tex"], True) if n.get("tex") else ""} for n in v.get("notes") or []]
        out["videos"].append(q)
    return out


def samples():
    for f in sorted(SAMPLES.glob("*/job.json")):
        j = config.read_json(f)
        if j:
            yield {**j, "key": "sample-" + f.parent.name}


def create_app(engine: Engine, port: int) -> Flask:
    app = Flask(__name__, static_folder=None)
    app.config["MAX_CONTENT_LENGTH"] = 20_000
    hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}

    @app.before_request
    def guard():
        # A web page elsewhere must not be able to drive this app, or read from it through a trick address.
        if request.host not in hosts:
            abort(403)
        if request.headers.get("Sec-Fetch-Site") not in (None, "same-origin", "none") and request.path.startswith(("/api", "/media")):
            abort(403)
        if request.method not in ("GET", "HEAD"):
            origin = request.headers.get("Origin")
            if request.headers.get("X-Paperlamp") != "1" or (origin and origin.split("//")[-1] not in hosts):
                abort(403)

    @app.after_request
    def headers(r):
        r.headers["Content-Security-Policy"] = CSP
        r.headers["X-Content-Type-Options"] = "nosniff"
        r.headers["Referrer-Policy"] = "no-referrer"
        r.headers["Cross-Origin-Resource-Policy"] = "same-origin"
        if request.path.startswith("/api"):
            r.headers["Cache-Control"] = "no-store"
        return r

    def find(key):
        if key.startswith("sample-"):
            return next((s for s in samples() if s["key"] == key), None), SAMPLES / key[7:], True
        if not re.fullmatch(r"[A-Za-z0-9._-]{4,40}", key) or ".." in key:
            abort(404)
        j = config.read_json(config.LIBRARY / key / "job.json")
        return (j and {**j, "key": key}), config.LIBRARY / key, False

    @app.get("/")
    def home():
        return send_from_directory(WEB, "index.html")

    @app.get("/web/<path:name>")
    def web(name):
        return send_from_directory(WEB, name)

    @app.get("/fonts/<name>")
    def fonts(name):
        if name == "STIXTwoMath-Regular.ttf":       # comes with ziamath
            import ziamath
            return send_from_directory(next(Path(ziamath.__file__).parent.rglob(name)).parent, name, max_age=86400)
        return send_from_directory(FONTS, name, max_age=86400)

    @app.get("/api/state")
    def state():
        s = config.settings()
        mine = [{**j, "key": f.parent.name} for f in config.LIBRARY.glob("*/job.json") if (j := config.read_json(f))]
        mine.sort(key=lambda j: j.get("created", ""), reverse=True)
        need_key = s["provider"] == "gemini" and not config.load_key("gemini")
        u = llm.usage()
        return jsonify(version=__version__, papers=[_short(j) for j in mine], samples=[_short(j, True) for j in samples()], need_key=need_key, provider=s["provider"],
                       big=s["big"], deep=s["deep"], voice=s["voice"], voices=voice.choices(), used=sum(u["requests"].values()), spent=u["spent"],
                       reset=llm.next_reset().isoformat(), free_gb=round(shutil.disk_usage(config.APP).free / 1e9, 1))

    @app.post("/api/papers")
    def new():
        d = request.get_json(silent=True) or {}
        try:
            n = lambda k: None if d.get(k) is None else max(0, min(5, int(d[k])))
            big, deep = n("big"), n("deep")
            if big == 0 and deep == 0:
                return jsonify(error="Choose at least one video."), 400
            v = d.get("voice") if d.get("voice") in ("auto", "kokoro", "gemini", "basic") else None
            pid, fresh = engine.new(str(d.get("link") or ""), big, deep, v)
        except (TypeError, ValueError):
            return jsonify(error="That number of videos doesn't work."), 400
        except PaperError as e:
            return jsonify(error=str(e)), 400
        return jsonify(key=folder(pid).name, fresh=fresh)

    @app.get("/api/papers/<key>")
    def one(key):
        j, _, sample = find(key)
        return jsonify(_full(j, sample)) if j else (jsonify(error="That paper isn't here."), 404)

    @app.post("/api/papers/<key>/<what>")
    def act(key, what):
        j, _, sample = find(key)
        if not j or sample:
            abort(404)
        if what == "again":
            engine.again(j["id"])
        elif what == "pause":
            engine.stop(j["id"])
        elif what == "remove":
            if not engine.remove(j["id"]):
                return jsonify(error="Pause it first, and wait for the current step to finish."), 409
        else:
            abort(404)
        return jsonify(ok=True)

    @app.get("/media/<key>/<int:n>/<name>")
    def media(key, n, name):
        j, d, _ = find(key)
        if not j or name not in MEDIA:
            abort(404)
        r = send_from_directory(d / f"video-{n}", name, conditional=True)
        r.headers["Cache-Control"] = "no-cache"
        if name == "video.mp4" and request.args.get("save"):
            v = next((v for v in j["videos"] if v["n"] == n), {})
            r.headers["Content-Disposition"] = f'attachment; filename="{re.sub(r"[^A-Za-z0-9]+", "-", v.get("title", "video")).strip("-")}.mp4"'
        return r

    return app


def serve(open_page=True):
    import threading
    import webbrowser

    from waitress import create_server
    port = int(config.settings()["port"])
    try:
        srv = create_server(create_app(Engine(), port), host="127.0.0.1", port=port, threads=8, ident="paperlamp")
    except OSError:
        print(f"Something is already using port {port}. If Paperlamp is open in another terminal, use that one:\n  http://127.0.0.1:{port}\n"
              'Otherwise change "port" in settings.json.')
        return 1
    url = f"http://127.0.0.1:{port}"
    print(f"Paperlamp is open at {url}\nKeep this terminal open while videos are being made. Press Ctrl+C to stop; finished work is kept.")
    if open_page:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        srv.run()
    except KeyboardInterrupt:
        pass
    print("\nStopped. Finished videos are kept.")
    return 0
