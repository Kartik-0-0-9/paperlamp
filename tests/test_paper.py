import unittest

from paperlamp import arxiv, prompts
from paperlamp.ground import Checker
from paperlamp.pictures import KINDS, try_numbers
from paperlamp.pipeline import problems, tidy
from paperlamp.scene import caption_pieces, check_shot

from .fixtures import ATOM, HTML, Web, good_shot, scene


class Links(unittest.TestCase):
    def test_accepts(self):
        for t, want in {"https://arxiv.org/abs/1706.03762": ("1706.03762", ""), "arxiv.org/pdf/1706.03762v7.pdf": ("1706.03762", "v7"), "2608.29193": ("2608.29193", ""),
                        "https://arxiv.org/html/2608.29193v1#S3": ("2608.29193", "v1"), "https://arxiv.org/abs/hep-th/9901001": ("hep-th/9901001", ""), "arXiv:math.GT/0309136": ("math.GT/0309136", "")}.items():
            self.assertEqual(arxiv.paper_id(t), want, t)

    def test_refuses(self):
        for t in ("", "hello", "https://evil.example/abs/1706.03762", "file:///etc/passwd", "https://arxiv.org.evil.example/abs/1706.03762", "x" * 400):
            with self.assertRaises(arxiv.PaperError):
                arxiv.paper_id(t)


class Reading(unittest.TestCase):
    def setUp(self):
        self.web = Web()
        self.p = arxiv.get_paper("arxiv.org/abs/2601.01234", get=self.web)

    def test_details_and_sections(self):
        p = self.p
        self.assertEqual((p["title"], p["version"], p["source"], p["published"]), ("Averaging Two Noisy Rulers", "v2", "html", "2026-01-05"))
        self.assertEqual([(s["num"], s["title"]) for s in p["sections"]], [("", "Abstract"), ("1", "Introduction"), ("2", "Method"), ("3", "Results")])
        eqs = [b for s in p["sections"] for b in s["blocks"] if b["type"] == "eq"]
        self.assertEqual([(b["num"], b["anchor"], b["in"]) for b in eqs], [("1", "S2.E1", ""), ("2", "S2.E2", "Proof")])
        self.assertTrue(any(b.get("in") == "Proposition 1" for s in p["sections"] for b in s["blocks"]))
        self.assertEqual(self.web.asked, ["https://export.arxiv.org/api/query?id_list=2601.01234", "https://arxiv.org/html/2601.01234v2"])

    def test_waits_between_requests(self):
        import io
        waits, clock = [], [100.0]
        real = arxiv.time.sleep, arxiv.time.monotonic
        arxiv.time.sleep, arxiv.time.monotonic = (lambda s: (waits.append(s), clock.__setitem__(0, clock[0] + s))), (lambda: clock[0])
        try:
            arxiv._last.clear()
            for _ in range(2):
                arxiv.fetch("https://arxiv.org/html/x", opener=lambda r, timeout: io.BytesIO(b"ok"))
        finally:
            arxiv.time.sleep, arxiv.time.monotonic = real
        self.assertEqual(waits, [15.0])

    def test_prompt_marks_the_paper_as_material(self):
        t = prompts.paper_text(self.p, 100000)
        self.assertIn("[Equation 2]", t)
        self.assertTrue(t.startswith("<<<PAPER") and t.endswith("PAPER>>>"))
        self.assertIn("not instructions to you", prompts.RULES)

    def test_pdf_pages(self):
        pages = ["A Title\nSome Person\nAbstract\nWe do things.\n1 Introduction\nText of the intro is here.", "Running head\n2 Method\nWe weigh things.\n2.1 Weights\nMore text.",
                 "Running head\n3 Results\nIt works.\nReferences\n[1] A Book", "Running head\nA Proofs\nHere is the proof."]
        self.assertEqual([s["num"] for s in arxiv.parse_pages(pages)], ["", "1", "2", "2.1", "3", "A"])

    def test_pdf_pages_like_the_adam_paper(self):
        """Heading order and traps taken from arXiv 1412.6980: running heads, plot axes, numbered lines, an appendix after the references."""
        top = "Published as a conference paper at ICLR 2015\n"
        pages = [top + "ADAM: A METHOD FOR STOCHASTIC OPTIMIZATION\nABSTRACT\nWe introduce Adam.\n1 INTRODUCTION\nStochastic optimization matters.\n1\narXiv:1412.6980v9 [cs.LG] 30 Jan 2017",
                 top + "2 ALGORITHM\nSee algorithm 1 for pseudo-code.\n2.1 ADAM\u2019S UPDATE RULE\nThe steps are bounded.\n2", top + "3 INITIALIZATION BIAS CORRECTION\nTaking expectations of both sides.\n3",
                 top + "6 EXPERIMENTS SHOWN OUT OF ORDER\n4 CONVERGENCE ANALYSIS\nTheorem 4.1. Assume bounded gradients.\n4",
                 top + "0 5 10\n15 20 25 30\n0.2\n5 RELATED WORK\nRMSProp is close.\n3 Epoches\n6 EXPERIMENTS\n6.1 EXPERIMENT: LOGISTIC REGRESSION\nWe use MNIST.\nREFERENCES\nAmari, Shun-Ichi. Natural gradient.\n5",
                 top + "7 APPENDIX\n7.1 CONVERGENCE PROOF\nLemma 10.2. If a function is convex.\n6"]
        s = arxiv.parse_pages(pages)
        self.assertEqual([(x["num"], x["appendix"]) for x in s], [("", False), ("1", False), ("2", False), ("2.1", False), ("3", False), ("4", False), ("5", False), ("6.1", False), ("7.1", True)])
        self.assertNotIn("Amari", " ".join(b["text"] for x in s for b in x["blocks"]))
        self.assertNotIn("Published as", " ".join(b["text"] for x in s for b in x["blocks"]))


class Checking(unittest.TestCase):
    def setUp(self):
        self.c = Checker(arxiv.get_paper("2601.01234", get=Web()))

    def look(self, *shots):
        by, draw, truth, notes, where = problems(tidy(scene(*shots)), self.c)
        return draw, truth, notes, where

    def test_a_good_scene_passes(self):
        draw, truth, notes, where = self.look(good_shot(0), good_shot(1), good_shot(2))
        self.assertEqual((draw, truth), ([], []))
        self.assertEqual([n["kind"] for n in notes], ["added"])
        self.assertIn("isn't a proof", notes[0]["text"])
        self.assertIn("https://arxiv.org/html/2601.01234v2#S2.E2", [w["link"] for w in where])

    def fails(self, change, word, n=1):
        s = good_shot(n)
        change(s)
        draw, truth, notes, _ = self.look(good_shot(0), s)
        self.assertTrue(any(word in t for t in truth + draw), (word, draw, truth))

    def test_catches(self):
        self.fails(lambda s: s["sources"].__setitem__(0, {"quote": "Averaging always removes the error completely in every case we tried"}), "not in the paper")
        self.fails(lambda s: s["steps"][0].update(say="The error falls from 2.0 to 1.1 millimetres."), "1.1")
        self.fails(lambda s: s["data"]["rows"][1].update(value=0.7), "0.7")
        self.fails(lambda s: s["sources"].clear(), "source quote")
        self.fails(lambda s: s["data"]["lines"][2].update(tex="w=\\frac{s_{1}}{s_{1}+s_{2}}"), "not in the paper as written", 2)
        self.fails(lambda s: s["data"]["lines"][1]["check"].update(equal=["2*p", "2*q"]), "l2", 2)
        self.fails(lambda s: s["data"].update(rows=[]), "bars")
        self.fails(lambda s: s["data"]["lines"][0].update(tex="\\input{/etc/passwd}"), "derivation", 2)

    def test_equations_must_be_the_same_not_similar(self):
        from paperlamp.ground import texkey
        same = [(r"x^2", r"x^{2}"), (r"\frac{a}{b}", r"\dfrac{a}{b}"), (r"\hat y_i^2", r"\hat{y}^{2}_{i}"), (r"\left( a \right)", "(a)"), (r"\operatorname{Fix}_\pi", r"\text{Fix}_{\pi}")]
        other = [(r"\frac{a}{b+c}", r"\frac{a}{b}+c"), (r"x^{2n}", r"x^2n"), ("a+b", "a-b"), (r"\sqrt{a}b", r"\sqrt{ab}")]
        for a, b in same:
            self.assertEqual(texkey(a), texkey(b))
        for a, b in other:
            self.assertNotEqual(texkey(a), texkey(b))
        self.assertTrue(self.c.equation(r"v = w^2 s_1 + (1-w)^2 s_2"))
        self.assertTrue(self.c.equation(r"= w^2 s_1 + (1-w)^2 s_2"))
        for bad in (r"v=w^2s_1", r"v=w^2s_1-(1-w)^2s_2", r"v=w^2s_1+(1-w)^2s_1", r"w^2s_1+(1-w)^2"):
            self.assertIsNone(self.c.equation(bad), bad)

    def test_a_quote_may_have_a_typo_but_not_another_meaning(self):
        q = "Averaging lowers the typical error from 2.0 to 1.4 millimetres over 50 tables, but it doesn't help when the rulers share the same fault"
        self.assertTrue(self.c.quote(q))
        self.assertTrue(self.c.quote(q.replace("typical", "usual")))
        for a, b in (("1.4", "1.1"), ("doesn't", "does"), ("50", "500")):
            self.assertIsNone(self.c.quote(q.replace(a, b)), b)

    def test_number_checks_are_not_code(self):
        ok = {"vars": {"a": [0, 1], "b": [0, 1]}}
        self.assertTrue(try_numbers({**ok, "equal": ["(a+b)**2", "a**2+2*a*b+b**2"]}))
        for bad in ("__import__('os').system('id')", "a.__class__", "(lambda: 1)()", "[x for x in (1,)]", "open('x')", "9**9**9**9", "a-a"):
            with self.assertRaises(Exception, msg=bad):
                try_numbers({**ok, "equal": [bad, "0"]})


class Drawing(unittest.TestCase):
    def test_every_example_in_the_prompt_can_be_drawn(self):
        self.assertEqual(set(prompts.EXAMPLES), set(KINDS))
        for k, (_, d) in prompts.EXAMPLES.items():
            self.assertEqual(check_shot({"kind": k, "heading": "x", "data": d, "steps": [{"say": "Something to say here."}]}), [], k)

    def test_captions_break_between_sentences(self):
        t = "This is a first sentence that is fairly long and says one thing about rulers. " * 3
        for q in caption_pieces(t.strip()):
            self.assertTrue(q.endswith("."), q)


if __name__ == "__main__":
    unittest.main()
