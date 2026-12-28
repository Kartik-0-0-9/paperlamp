"""What ./paperlamp can do. Run it with "help" to see the list."""
from __future__ import annotations

import getpass
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from pathlib import Path

from . import __version__, config

HELP = """Paperlamp turns an arXiv paper into short narrated videos, on this computer.

  ./paperlamp              open the page (start here)
  ./paperlamp key          add or change your free Google key
  ./paperlamp check        say plainly what works and what is missing
  ./paperlamp voice        download the natural offline voice (about 140 MB, once)
  ./paperlamp sample       make the sample videos again, with the best voice you have
  ./paperlamp make LINK    make videos from the terminal, without the page
  ./paperlamp forget-key   delete the key from this computer
  ./paperlamp test         run the app's own tests"""


def _size(p):
    return f"{p.stat().st_size / 1e6:.0f} MB"


# ---------------------------------------------------------------- key
def key():
    print("""Your key stays on this computer, in a file only your user can read:
  """ + str(config.PRIVATE / "gemini.key") + """
It is sent to Google and nowhere else.

To get one: open https://aistudio.google.com/apikey, sign in with your Google account,
press "Create API key", and copy it. Leave billing off, so nothing can ever be charged.
""")
    k = getpass.getpass("Paste the key and press Enter (nothing shows while you paste): ").strip()
    if not k:
        print("Nothing was saved.")
        return 1
    if len(k) < 20 or not k.isprintable() or " " in k:
        print("That doesn't look like a key. Nothing was saved.")
        return 1
    ok, msg, models = _try_key(k)
    if ok is False:
        print(f"Google didn't accept it: {msg}\nNothing was saved.")
        return 1
    config.save_key("gemini", k)
    print("Saved, and Google accepts it." if ok else f"Saved, but I couldn't test it: {msg}")
    _say_models(models)
    print("Now run: ./paperlamp")
    return 0


def _try_key(k):
    """Lists the models the key can use. This doesn't use up a free request. (True/False/None, why, models)"""
    from .llm import GEMINI, _hide
    models, token = [], ""
    try:
        for _ in range(5):
            req = urllib.request.Request(GEMINI + "models?pageSize=1000" + (f"&pageToken={token}" if token else ""), headers={"x-goog-api-key": k})
            with urllib.request.urlopen(req, timeout=30) as r:
                d = json.loads(r.read())
            models += [m.get("name", "").removeprefix("models/") for m in d.get("models", [])]
            token = d.get("nextPageToken", "")
            if not token:
                break
        return True, "", models
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read(5000)).get("error", {}).get("message", "")
        except (json.JSONDecodeError, AttributeError):
            msg = ""
        msg = _hide(msg.replace(k, "[key]"))[:200] or f"error {e.code}"
        return (False if e.code in (400, 401, 403) else None), msg, []
    except (urllib.error.URLError, TimeoutError, ConnectionError):
        return None, "I can't reach Google just now.", []


def _say_models(models):
    if not models:
        return
    want = config.settings()["gemini_models"]
    gone = [m for m in want if m not in models]
    if len(gone) == len(want):
        print("None of the models in the settings are offered any more. Put current names in settings.json, under gemini_models. Offered now:")
        print("  " + ", ".join(m for m in models if "flash" in m and not any(x in m for x in ("tts", "image", "live", "audio")))[:900])
    elif gone:
        print("Not offered any more, so skipped: " + ", ".join(gone))


# ---------------------------------------------------------------- voice
def voice():
    from .voice import KOKORO_BASE, KOKORO_FILES, Kokoro, _write
    try:
        import kokoro_onnx  # noqa: F401
    except ImportError:
        print("Installing the voice program (kokoro-onnx) into the app's own folder...")
        if subprocess.call([sys.executable, "-m", "pip", "install", "--quiet", "--disable-pip-version-check", "-r", str(config.APP / "requirements-voice.txt")]):
            print("That didn't work. The basic voice still does.")
            return 1
    config.VOICES.mkdir(parents=True, exist_ok=True)
    for name, least in KOKORO_FILES:
        f = config.VOICES / name
        if f.exists() and f.stat().st_size > least:
            print(f"{name} is already here ({_size(f)})")
            continue
        tmp = f.with_suffix(f.suffix + ".part")
        try:
            with urllib.request.urlopen(urllib.request.Request(KOKORO_BASE + name, headers={"User-Agent": "Paperlamp"}), timeout=60) as r, open(tmp, "wb") as out:
                total, got = int(r.headers.get("Content-Length") or 0), 0
                while chunk := r.read(1 << 18):
                    out.write(chunk)
                    got += len(chunk)
                    print(f"\r{name}: {got / 1e6:.0f} of {total / 1e6:.0f} MB" if total else f"\r{name}: {got / 1e6:.0f} MB", end="", flush=True)
            print()
            if got < least or (total and got != total):
                raise OSError("the download was cut short")
            tmp.replace(f)
        except (urllib.error.URLError, OSError) as e:
            tmp.unlink(missing_ok=True)
            print(f"\nCouldn't download {name} ({e}). Run ./paperlamp voice again later. The basic voice still works.")
            return 1
    s = config.settings()
    try:
        x, sr = Kokoro(s["kokoro_voice"], s["kokoro_speed"]).make("This is the voice that will explain your papers.")
        f = config.VOICES / "hello.wav"
        _write(f, x, sr)
    except Exception as e:
        print(f"The voice downloaded but doesn't run here ({type(e).__name__}: {e}). The basic voice still works.")
        return 1
    print(f"The natural voice works. Hear it: {f}\nNew videos will use it. To remake the sample with it: ./paperlamp sample")
    return 0


# ---------------------------------------------------------------- check
def check():
    bad = []

    def line(ok, text, fix=""):
        print(f"  {'ok     ' if ok else 'missing' if ok is False else 'note   '}  {text}")
        if fix and not ok:
            print(f"            {fix}")
        if ok is False:
            bad.append(text)

    print(f"Paperlamp {__version__}\n\nNeeded")
    line(sys.version_info >= (3, 10), f"Python {platform.python_version()}", "Paperlamp needs Python 3.10 or newer.")
    for mod, name in (("skia", "drawing"), ("ziamath", "maths"), ("av", "video"), ("wasmtime", "basic voice"), ("flask", "page"), ("waitress", "page server"),
                      ("bs4", "reading arXiv pages"), ("pypdf", "reading PDFs"), ("latex2mathml", "written maths")):
        try:
            __import__(mod)
            line(True, name)
        except ImportError as e:
            fix = "Run: sudo apt install libegl1 libgl1 libfontconfig1" if "lib" in str(e) and ".so" in str(e) else "Run: ./install.sh"
            line(False, f"{name} ({str(e)[:90]})", fix)
    if not bad:
        got = probe()
        if got is None:
            line(False, "the lock on the drawing process", "See SETUP.md, 'If the lock fails'.")
        else:
            leaks = [k for k, v in got.items() if v == "ALLOWED"]
            line(not leaks, "the drawing process is locked in: no internet, no other files, no other programs" if not leaks else "the lock lets through: " + ", ".join(leaks), "See SETUP.md, 'If the lock fails'.")
    free = shutil.disk_usage(config.APP).free / 1e9
    line(free > 2, f"{free:.0f} GB of free space (each video takes about 4 MB)", "Free up some space first.")

    print("\nFor new papers")
    s = config.settings()
    if s["provider"] == "gemini":
        k = config.load_key("gemini")
        if not k:
            line(False, "Google key", "Run: ./paperlamp key")
        else:
            line(config.key_is_private("gemini"), "the key file is private to you", f"Run: chmod 600 {config.PRIVATE / 'gemini.key'}")
            ok, msg, models = _try_key(k)
            line(ok if ok is not None else None, "Google accepts the key" if ok else f"Google key: {msg}", "Run: ./paperlamp key")
            _say_models(models)
    elif s["provider"] == "ollama":
        try:
            with urllib.request.urlopen(s["ollama_url"].rstrip("/") + "/api/tags", timeout=5) as r:
                names = [m["name"] for m in json.loads(r.read()).get("models", [])]
            line(s["ollama_model"] in names or s["ollama_model"] + ":latest" in names, f"local model {s['ollama_model']}", f"Run: ollama pull {s['ollama_model']}")
        except (urllib.error.URLError, OSError, ValueError):
            line(False, "Ollama isn't running", "Start Ollama, or set provider back to gemini in settings.json.")
    else:
        line(bool(s["openai_url"] and s["openai_model"]), f"model service {s['openai_url'] or '(no address)'}", "Fill in openai_url and openai_model in settings.json.")
    try:
        with urllib.request.urlopen(urllib.request.Request("https://arxiv.org/robots.txt", headers={"User-Agent": "Paperlamp/1.0"}), timeout=15):
            line(True, "arXiv can be reached")
    except (urllib.error.URLError, OSError):
        line(False, "arXiv can't be reached", "Check your internet connection.")

    print("\nVoice")
    from .voice import Kokoro
    line(True if Kokoro.ready() else None, "natural offline voice" if Kokoro.ready() else "only the basic, robotic voice so far", "For the natural one, run: ./paperlamp voice")
    print("\nAll set. Run: ./paperlamp" if not bad else f"\n{len(bad)} thing{'s' if len(bad) > 1 else ''} to fix, listed above.")
    return 1 if bad else 0


def probe():
    """Try to break out of the drawing lock. Returns what each attempt did."""
    with tempfile.TemporaryDirectory(prefix="paperlamp-") as d:
        secret = Path.home() / ".paperlamp-probe"
        secret.write_text("x")
        try:
            r = subprocess.run([sys.executable, "-I", "-B", str(Path(__file__).parent / "render_worker.py"), d, "--probe"], capture_output=True, text=True, timeout=60,
                               env={"PATH": "/usr/bin:/bin", "HOME": d, "PAPERLAMP_PROBE": str(secret), **({"LD_LIBRARY_PATH": os.environ["LD_LIBRARY_PATH"]} if os.environ.get("LD_LIBRARY_PATH") else {})})
        except subprocess.TimeoutExpired:
            return None
        finally:
            secret.unlink(missing_ok=True)
            (Path.home() / "x-paperlamp-probe").unlink(missing_ok=True)
    for ln in r.stdout.splitlines():
        try:
            m = json.loads(ln)
        except json.JSONDecodeError:
            continue
        if "probe" in m:
            return m["probe"]
    return None


# ---------------------------------------------------------------- sample, make, test
def sample(which=None, voice_id=None):
    from . import pipeline
    from . import voice as vo
    s = config.settings()
    for d in sorted((config.APP / "samples").iterdir()):
        got = config.read_json(d / "checked.json")
        if not got:
            continue
        P = got["paper"]
        new = {}
        for n, v in enumerate(got["videos"], 1):
            if which and str(n) not in which:
                continue
            work = d / f"video-{n}"
            work.mkdir(exist_ok=True)
            print(f"{n} of {len(got['videos'])}: {v['scene']['title']}", flush=True)
            audio, used = vo.narrate(v["scene"], work, voice_id or s["voice"], s, print)
            r = pipeline.draw(v["scene"], audio, work, s)
            for f in [*work.glob("say-*.wav"), work / "scene.json", work / "draw.log"]:
                f.unlink(missing_ok=True)
            new[n] = {"n": n, "level": v["level"], "title": v["scene"]["title"], "goal": v["goal"], "state": "done", "note": "", "progress": 1,
                      "seconds": r["seconds"], "voice": used, "model": "Claude, by hand, for this sample", "takeaway": v["scene"]["takeaway"], "maths": v["maths"],
                      "where": v["where"], "notes": v["notes"], "script": pipeline.script(v["scene"], r["marks"]), "made": pipeline.now()}
        old = {**{v["n"]: v for v in (config.read_json(d / "job.json") or {}).get("videos", [])}, **new}
        config.write_json(d / "job.json", {**{k: P[k] for k in ("id", "version", "title", "authors", "url", "published")}, "source": "sample", "state": "done", "created": "",
                                           "videos": [old[k] for k in sorted(old)]})
    print("Done. Open the page with: ./paperlamp")
    return 0


def make(args):
    from . import arxiv, pipeline
    from .llm import LLMError
    if not args:
        print("Add a link, for example: ./paperlamp make arxiv.org/abs/1706.03762")
        return 1
    try:
        pid, ver = arxiv.paper_id(args[0])
        if not pipeline.job(pid):
            pipeline.update(pid, id=pid, link=pid + ver, title="", authors=[], created=pipeline.now(), videos=[], state="queued", note="", error="")
        print("Working. The first video takes a few minutes.")
        pipeline.run(pid)
    except (arxiv.PaperError, LLMError) as e:
        print(e)
        return 1
    for v in pipeline.job(pid)["videos"]:
        print(f"  {v['n']}. {v['title']}: {v['state']} {v.get('note', '')}")
        if v["state"] == "done":
            print(f"     {pipeline.folder(pid) / ('video-' + str(v['n'])) / 'video.mp4'}")
    return 0


def main(argv=None):
    a = sys.argv[1:] if argv is None else argv
    cmd, rest = (a[0] if a else "start"), a[1:]
    if cmd == "start":
        from .server import serve
        return serve(open_page="--no-browser" not in rest)
    if cmd == "--no-browser":
        from .server import serve
        return serve(open_page=False)
    if cmd == "forget-key":
        print("The key is deleted from this computer. To cancel it at Google too, open https://aistudio.google.com/apikey" if config.forget_key("gemini") else "There was no key.")
        return 0
    if cmd == "sample":
        return sample([x for x in rest if x.isdigit()], next((x for x in rest if x in ("basic", "kokoro", "gemini")), None))
    if cmd == "test":
        return subprocess.call([sys.executable, "-W", "ignore", "-m", "unittest", "discover", "-s", str(config.APP / "tests"), "-t", str(config.APP), *rest],
                               env={**os.environ, "PYTHONPATH": str(config.APP / "src")})
    if cmd in ("key", "check", "voice"):
        return {"key": key, "check": check, "voice": voice}[cmd]()
    if cmd == "make":
        return make(rest)
    print(HELP)
    return 0 if cmd in ("help", "-h", "--help") else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\nStopped.")
        sys.exit(130)
