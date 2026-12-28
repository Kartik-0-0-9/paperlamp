"""The whole path from link to video, with recorded answers in place of a model and invented web pages in place of arXiv."""
import json
import os
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from paperlamp import arxiv, config, llm, pipeline

from .fixtures import Web, good_shot, j, plan, scene

KEY = "AIzaTESTTESTTESTTESTTESTTESTTEST1234567"


class Box(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.d = Path(t.name)
        old = config.LIBRARY, config.PRIVATE, config.APP, config.VOICES, arxiv.fetch, arxiv.get_paper
        config.LIBRARY, config.PRIVATE, config.APP, config.VOICES = self.d / "lib", self.d / "priv", self.d / "app", self.d / "voices"
        (self.d / "app").mkdir()
        real = arxiv.get_paper
        self.web = Web()
        arxiv.get_paper = lambda link, note=lambda s: None: real(link, get=self.web, note=note)

        def back():
            config.LIBRARY, config.PRIVATE, config.APP, config.VOICES, arxiv.fetch, arxiv.get_paper = old
            os.environ.pop("PAPERLAMP_REPLAY", None)
        self.addCleanup(back)
        config.write_json(self.d / "app" / "settings.json", {"height": 360, "fps": 10, "voice": "basic", "big": 1, "deep": 1})

    def answers(self, *a):
        r = self.d / "replay"
        r.mkdir(exist_ok=True)
        for f in r.iterdir():
            f.unlink()
        for i, x in enumerate(a):
            (r / f"{i:02}.json").write_text(j(x))
        os.environ["PAPERLAMP_REPLAY"] = str(r)

    def start(self):
        pipeline.update("2601.01234", id="2601.01234", link="2601.01234", videos=[], state="queued")


class Whole(Box):
    def test_repair_drop_pause_and_carry_on(self):
        wrong = good_shot(1)
        wrong["steps"][0]["say"] = "The error falls from 2.0 to 0.3 millimetres."
        broken = {"kind": "flow", "heading": "Broken", "origin": "illustration", "data": {"nodes": [{"id": "a", "label": "A"}], "edges": [{"from": "a", "to": "zz"}]}, "steps": [{"say": "This can't be drawn."}]}
        self.answers(plan(), scene(good_shot(0), wrong), "```json\n" + j(scene(good_shot(0), good_shot(1))) + "\n```", "OUT_OF_FREE_USE")
        self.start()
        with self.assertRaises(llm.OutOfFreeUse):
            pipeline.run("2601.01234")
        a, b = pipeline.job("2601.01234")["videos"]
        self.assertEqual((a["state"], b["state"]), ("done", "waiting"))
        self.assertEqual(a["notes"], [])
        made = (pipeline.folder("2601.01234") / "video-1" / "video.mp4").stat().st_mtime_ns
        # the next day: only the missing video is asked for, and a picture that never works is left out
        deep = scene(good_shot(0), broken, good_shot(2), title="The best weight")
        self.answers(deep, deep, deep)
        pipeline.run("2601.01234")
        job = pipeline.job("2601.01234")
        a, b = job["videos"]
        self.assertEqual((job["state"], a["state"], b["state"]), ("done", "done", "done"))
        self.assertEqual((pipeline.folder("2601.01234") / "video-1" / "video.mp4").stat().st_mtime_ns, made)
        self.assertTrue(any("left out" in n["text"] for n in b["notes"]) and any(n.get("kind") == "added" for n in b["notes"]))
        self.assertEqual(len(b["script"]), 2)
        import av
        with av.open(str(pipeline.folder("2601.01234") / "video-2" / "video.mp4")) as f:
            self.assertEqual(sorted(s.type for s in f.streams), ["audio", "video"])
            self.assertGreater(f.duration / 1e6, 8)
        self.assertEqual(sum("/html/" in u for u in self.web.asked), 1, "the paper is fetched once")

    def test_nonsense_never_becomes_a_video(self):
        self.answers(plan(1), "sorry, I can't", "[]", "{\"shots\": 3}")
        self.start()
        pipeline.run("2601.01234")
        job = pipeline.job("2601.01234")
        self.assertEqual((job["state"], job["videos"][0]["state"]), ("error", "skipped"))


class Google(Box):
    """A stand-in for Google's service on this computer."""

    def setUp(self):
        super().setUp()
        self.seen, self.script = [], []
        outer = self

        class H(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                outer.seen.append((self.path, self.headers.get("x-goog-api-key"), body))
                code, d = outer.script.pop(0)
                self.send_response(code)
                self.end_headers()
                self.wfile.write(json.dumps(d).encode())

            def log_message(self, *a):
                pass
        srv = HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        old, llm.GEMINI = llm.GEMINI, f"http://127.0.0.1:{srv.server_port}/"
        self.addCleanup(lambda: setattr(llm, "GEMINI", old))
        config.save_key("gemini", KEY)

    OK = (200, {"candidates": [{"content": {"parts": [{"text": "thinking", "thought": True}, {"text": "{\"a\": 1}"}]}}]})
    DAY = (429, {"error": {"message": "quota", "details": [{"violations": [{"quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier"}]}]}})

    def test_moves_to_the_next_model_when_a_day_is_used_up(self):
        w = llm.GeminiWriter({"gemini_models": ["one", "two"]})
        self.script = [self.DAY, self.OK, self.OK, self.DAY]
        self.assertEqual(w.ask("s", "u"), ('{"a": 1}', "two"))
        self.assertEqual(w.ask("s", "u")[1], "two")
        self.assertEqual([p for p, *_ in self.seen], ["/models/one:generateContent", "/models/two:generateContent", "/models/two:generateContent"])
        with self.assertRaises(llm.OutOfFreeUse):
            w.ask("s", "u")
        self.assertTrue(all(k == KEY and KEY not in p for p, k, _ in self.seen))

    def test_waits_when_told_and_hides_the_key(self):
        naps = []
        self.script = [(429, {"error": {"message": "slow", "details": [{"retryDelay": "7s"}]}}), self.OK]
        llm.gemini_call("one", {}, sleep=naps.append)
        self.assertEqual(naps, [8.0])
        self.script = [(403, {"error": {"message": f"bad key {KEY}"}})]
        with self.assertRaises(llm.LLMError) as e:
            llm.gemini_call("one", {})
        self.assertNotIn(KEY, str(e.exception))

    def test_key_file_is_private_and_can_be_forgotten(self):
        f = config.PRIVATE / "gemini.key"
        self.assertEqual(f.stat().st_mode & 0o777, 0o600)
        self.assertTrue(config.forget_key("gemini"))
        self.assertFalse(f.exists())

    def test_same_question_is_never_asked_twice(self):
        w = llm.GeminiWriter({"gemini_models": ["one"]})
        self.script = [self.OK]
        for _ in range(2):
            self.assertEqual(llm.ask_json(w, "s", "u", self.d / "c")[0], {"a": 1})
        self.assertEqual(len(self.seen), 1)

    def test_latex_with_single_backslashes_survives(self):
        self.assertEqual(llm.mend_tex(llm._loads(r'{"tex": "\frac{a}{b}\cdot\text{x}\,\sum"}'))["tex"], r"\frac{a}{b}\cdot\text{x}\,\sum")


class Page(Box):
    def setUp(self):
        super().setUp()
        from paperlamp import server
        config.save_key("gemini", KEY)
        self.engine = pipeline.Engine()
        server.SAMPLES = self.d / "samples"
        self.c = server.create_app(self.engine, 8765).test_client()
        self.at = {"base_url": "http://127.0.0.1:8765"}
        self.h = {"X-Paperlamp": "1", "Origin": "http://127.0.0.1:8765"}

    def test_only_this_page_may_use_it(self):
        self.assertEqual(self.c.get("/api/state", base_url="http://evil.example:8765").status_code, 403)
        self.assertEqual(self.c.get("/api/state", headers={"Sec-Fetch-Site": "cross-site"}, **self.at).status_code, 403)
        for h in ({}, {"X-Paperlamp": "1", "Origin": "https://evil.example"}):
            self.assertEqual(self.c.post("/api/papers", json={"link": "2601.01234"}, headers=h, **self.at).status_code, 403)

    def test_no_wandering_and_no_key(self):
        for u in ("/media/..%2f..%2fpriv/1/gemini.key", "/web/../config.py", "/web/..%2fconfig.py", "/fonts/..%2f..%2fsetup", "/api/papers/..%2fpriv", "/media/2601.01234/1/paper.json"):
            self.assertIn(self.c.get(u, **self.at).status_code, (404, 400, 405), u)
        for u in ("/", "/api/state", "/web/app.js"):
            r = self.c.get(u, **self.at)
            self.assertEqual(r.status_code, 200)
            self.assertNotIn(KEY.encode(), r.data)
            self.assertIn("default-src 'none'", r.headers["Content-Security-Policy"])
            r.close()

    def test_link_to_video_through_the_page(self):
        self.answers(plan(1), scene(good_shot(0), good_shot(1)))
        self.assertEqual(self.c.post("/api/papers", json={"link": "https://example.com/x"}, headers=self.h, **self.at).status_code, 400)
        k = self.c.post("/api/papers", json={"link": "arxiv.org/abs/2601.01234"}, headers=self.h, **self.at).json["key"]
        for _ in range(200):
            p = self.c.get(f"/api/papers/{k}", **self.at).json
            if p["state"] in ("done", "error"):
                break
            time.sleep(0.2)
        self.assertEqual((p["state"], p["videos"][0]["state"]), ("done", "done"), p)
        r = self.c.get(f"/media/{k}/1/video.mp4", headers={"Range": "bytes=0-99"}, **self.at)
        self.assertEqual((r.status_code, len(r.data)), (206, 100))
        r.close()
        self.assertEqual(self.c.post(f"/api/papers/{k}/remove", json={}, headers=self.h, **self.at).status_code, 200)
        self.assertEqual(self.c.get(f"/api/papers/{k}", **self.at).status_code, 404)


class Lock(unittest.TestCase):
    def test_the_drawing_process_cannot_get_out(self):
        from paperlamp.cli import probe
        got = probe()
        self.assertTrue(got)
        self.assertEqual([k for k, v in got.items() if v == "ALLOWED"], [])


if __name__ == "__main__":
    unittest.main()
