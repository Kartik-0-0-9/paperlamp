"""Draws one video. Runs as its own locked-down process:

    python -I render_worker.py WORK_FOLDER

WORK_FOLDER/scene.json holds the checked scene; narration pieces are WAV files beside it.
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import jail  # noqa: E402  (standard library only)
sys.path.pop(0)


def say(**k):
    print(json.dumps(k), flush=True)


def main():
    work = os.path.realpath(sys.argv[1])
    locks = jail.shut_in(read=[HERE], write=[work])
    if not locks["network"] or not locks["files"]:
        if os.environ.get("PAPERLAMP_ALLOW_PARTIAL_LOCK") != "1":
            say(error="This computer can't lock the drawing process down fully "
                      f"(files: {locks['files']}, network: {locks['network']}). See SETUP.md, 'If the lock fails'.")
            return 3
    if "--probe" in sys.argv:       # used by the self-test: try to break out, report what worked
        return probe(work)
    import importlib.util
    import wave
    from fractions import Fraction

    import av
    import numpy as np
    import skia

    # the lock lets this process read the package but not the folder around it, so load it by its path
    spec = importlib.util.spec_from_file_location("paperlamp", os.path.join(HERE, "__init__.py"), submodule_search_locations=[HERE])
    pkg = importlib.util.module_from_spec(spec)
    sys.modules["paperlamp"] = pkg
    spec.loader.exec_module(pkg)
    from paperlamp.scene import Film, vtt

    with open(os.path.join(work, "scene.json"), encoding="utf-8") as f:
        job = json.load(f)
    scene, opt = job["scene"], job.get("options", {})
    fps, height = int(opt.get("fps", 30)), int(opt.get("height", 720))
    RATE = 48000
    pieces, durs = [], []
    for sh in job["audio"]:
        pieces.append([])
        durs.append([])
        for name in sh:
            with wave.open(os.path.join(work, os.path.basename(name))) as w:
                raw = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32)
                sr = w.getframerate()
            n = int(len(raw) * RATE / sr)
            up = np.interp(np.arange(n) * sr / RATE, np.arange(len(raw)), raw) if len(raw) else np.zeros(1)
            pieces[-1].append(up)
            durs[-1].append(len(up) / RATE)
    film = Film(scene, durs, captions=opt.get("captions", True))
    mix = np.zeros(int(film.length * RATE) + RATE, dtype=np.float32)
    for t, i, k in film.audio_marks():
        a, p = int(t * RATE), pieces[i][k]
        mix[a:a + len(p)] += p
    peak = float(np.abs(mix).max()) or 1.0
    mix = (mix * (0.86 * 32767 / peak)).astype(np.int16)
    n_frames = int(film.length * fps)
    width = height * 16 // 9
    arr = np.zeros((height, width, 4), dtype=np.uint8)
    surf = skia.Surface(arr)
    c = surf.getCanvas()
    out = os.path.join(work, "video.mp4")
    with av.open(out, "w", options={"movflags": "+faststart"}) as box:
        v = box.add_stream("libx264", rate=fps)
        v.width, v.height, v.pix_fmt = width, height, "yuv420p"
        v.options = {"crf": "21", "preset": opt.get("preset", "veryfast"), "tune": "animation"}
        au = box.add_stream("aac", rate=RATE)
        au.bit_rate = 128000
        au.layout = "mono"
        done = 0
        for i in range(n_frames):
            c.save()
            c.scale(height / 720, height / 720)
            film.frame(c, i / fps)
            c.restore()
            surf.flushAndSubmit() if hasattr(surf, "flushAndSubmit") else None
            fr = av.VideoFrame.from_ndarray(arr, format="rgba")
            fr.pts = i
            fr.time_base = Fraction(1, fps)
            for pk in v.encode(fr):
                box.mux(pk)
            want = int((i + 1) / fps * RATE)
            while done + 1024 <= want:
                af = av.AudioFrame.from_ndarray(mix[done:done + 1024].reshape(1, -1), format="s16", layout="mono")
                af.sample_rate, af.pts, af.time_base = RATE, done, Fraction(1, RATE)
                for pk in au.encode(af):
                    box.mux(pk)
                done += 1024
            if i % fps == 0:
                say(progress=round(i / n_frames, 3))
        for s in (v, au):
            for pk in s.encode(None):
                box.mux(pk)
    s2 = skia.Surface(640, 360)
    c2 = s2.getCanvas()
    c2.scale(0.5, 0.5)
    film.frame(c2, 1.9)      # the title card
    s2.makeImageSnapshot().save(os.path.join(work, "poster.jpg"), skia.kJPEG)
    with open(os.path.join(work, "captions.vtt"), "w", encoding="utf-8") as f:
        f.write(vtt(film))
    say(done=True, seconds=round(film.length, 2), marks=[round(sh.t0, 2) for sh in film.shots], locks=locks)
    return 0


def probe(work):
    import socket
    got = {}
    home = os.environ.get("PAPERLAMP_PROBE", "")
    for name, fn in {
        "read a file outside its folder": lambda: open(home).read(),
        "list your home folder": lambda: os.listdir(os.path.dirname(home)),
        "write outside its folder": lambda: open(os.path.join(os.path.dirname(home), "x-paperlamp-probe"), "w").close(),
        "write in /tmp": lambda: open("/tmp/x-paperlamp-probe", "w").close(),
        "open a network connection": lambda: socket.create_connection(("127.0.0.1", 9), 1),
        "send a DNS packet": lambda: socket.socket(socket.AF_INET, socket.SOCK_DGRAM).sendto(b"x", ("127.0.0.1", 53)),
        "start another program": lambda: os.execv("/bin/true", ["true"]),
    }.items():
        try:
            fn()
            got[name] = "ALLOWED"
        except BaseException as e:
            got[name] = f"blocked ({type(e).__name__})"
    open(os.path.join(work, "own.txt"), "w").write("x")
    say(probe=got)
    try:                      # last, because some systems stop the process outright here
        bytearray(6 * 2 ** 30)
        say(memory="ALLOWED")
    except MemoryError:
        say(memory="blocked (MemoryError)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
