"""The narrator. Three voices, all free:

  kokoro  offline, natural, downloaded once (about 140 MB). The best choice.
  basic   offline, robotic, comes with the app (Flite), so narration always works.
  gemini  Google's voice. Very natural, but only a handful of free requests a day.
"""
from __future__ import annotations

import base64
import hashlib
import importlib.util
import io
import re
import tempfile
import wave
from pathlib import Path

import numpy as np

from . import config

HERE = Path(__file__).parent
KOKORO_BASE = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.1/"
KOKORO_FILES = (("kokoro-v1.0.int8.onnx", 60_000_000), ("voices-v1.0.bin", 5_000_000))

_WORDS = [(r"\bAUROC\b", "A U rock"), (r"\bAUC\b", "A U C"), (r"\bLLMs\b", "L L M's"), (r"\bLLM\b", "L L M"), (r"\bMLLMs\b", "multimodal L L M's"),
          (r"\bMLLM\b", "multimodal L L M"), (r"\barXiv\b", "archive"), (r"\bvs\.?(?=\s)", "versus"), (r"\be\.g\.", "for example"),
          (r"\bi\.e\.", "that is"), (r"\bEq\.\s*", "equation "), (r"\bFig\.\s*", "figure "), (r"\bSec\.\s*", "section "),
          (r"%", " percent"), (r"\s*±\s*", " plus or minus "), (r"\s*×\s*", " times "), (r"\s*≈\s*", " about "), (r"\s*≤\s*", " at most "),
          (r"\s*≥\s*", " at least "), (r"\s*[→⇒]\s*", " to "), (r"\s*[–—]\s*", ", "), (r"(?<=\d),(?=\d{3})", ""), (r"[“”*_`]", ""), (r"’", "'"), (r"(?<=[a-z])(?=[A-Z])", " ")]


def spoken(text: str) -> str:
    for a, b in _WORDS:
        text = re.sub(a, b, text)
    return re.sub(r"\s+", " ", text).strip()


def _trim(x: np.ndarray, sr: int) -> np.ndarray:
    if not len(x):
        return x
    loud = np.flatnonzero(np.abs(x) > 0.012 * max(1e-9, float(np.abs(x).max())))
    if not len(loud):
        return x
    return x[max(0, loud[0] - int(0.03 * sr)):loud[-1] + int(0.12 * sr)]


def _write(path: Path, x: np.ndarray, sr: int):
    x = _trim(np.asarray(x, dtype=np.float32), sr)
    peak = float(np.abs(x).max()) if len(x) else 0
    if peak:
        x = x * (0.9 / peak)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes((x * 32767).astype(np.int16).tobytes())


def _read_wav(data: bytes):
    with wave.open(io.BytesIO(data)) as w:
        x = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32) / 32768
        return x.reshape(-1, w.getnchannels()).mean(axis=1), w.getframerate()


class Basic:
    """Flite, compiled to WebAssembly, so it runs inside its own box and needs nothing installed."""
    name = "basic"
    _mod = None

    def make(self, text):
        import wasmtime
        if Basic._mod is None:
            eng = wasmtime.Engine()
            Basic._mod = (eng, wasmtime.Module.from_file(eng, str(HERE / "voices" / "flite.wasm")))
        eng, mod = Basic._mod
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "in.txt").write_text(spoken(text), encoding="ascii", errors="ignore")
            ln = wasmtime.Linker(eng)
            ln.define_wasi()
            st = wasmtime.Store(eng)
            wc = wasmtime.WasiConfig()
            wc.argv = ["flite", "-voice", "slt", "--setf", "duration_stretch=1.06", "-f", "/w/in.txt", "-o", "/w/out.wav"]
            wc.preopen_dir(d, "/w")
            st.set_wasi(wc)
            try:
                ln.instantiate(st, mod).exports(st)["_start"](st)
            except wasmtime.ExitTrap as e:
                if e.code:
                    raise RuntimeError("the basic voice failed") from None
            return _read_wav((Path(d) / "out.wav").read_bytes())


class Kokoro:
    name = "kokoro"
    _eng = None

    def __init__(self, voice, speed):
        self.voice, self.speed = voice, speed

    @staticmethod
    def ready() -> bool:
        return importlib.util.find_spec("kokoro_onnx") is not None and all((config.VOICES / f).exists() for f, _ in KOKORO_FILES)

    def make(self, text):
        if Kokoro._eng is None:
            from kokoro_onnx import Kokoro as K
            Kokoro._eng = K(str(config.VOICES / KOKORO_FILES[0][0]), str(config.VOICES / KOKORO_FILES[1][0]))
        lang = "en-gb" if self.voice[:1] == "b" else "en-us"
        x, sr = Kokoro._eng.create(spoken(text), voice=self.voice, speed=float(self.speed), lang=lang)
        return np.asarray(x), sr


class Gemini:
    name = "gemini"

    def __init__(self, model, voice):
        self.model, self.voice = model, voice

    def make(self, text):
        from .llm import gemini_call
        r = gemini_call(self.model, {
            "contents": [{"role": "user", "parts": [{"text": spoken(text)}]}],
            "generationConfig": {"responseModalities": ["AUDIO"], "speechConfig": {"voiceConfig": {"voice": self.voice}}}})
        part = r["candidates"][0]["content"]["parts"][0]["inlineData"]
        data = base64.b64decode(part["data"])
        if data[:4] == b"RIFF":
            return _read_wav(data)
        return np.frombuffer(data, dtype=np.int16).astype(np.float32) / 32768, 24000


def choices() -> list[dict]:
    return [{"id": "kokoro", "name": "Natural, offline", "ready": Kokoro.ready()},
            {"id": "gemini", "name": "Google's voice (few a day)", "ready": bool(config.load_key("gemini"))},
            {"id": "basic", "name": "Basic, robotic", "ready": True}]


def pick(want: str, s: dict):
    if want == "gemini" and config.load_key("gemini"):
        return Gemini(s["gemini_tts_model"], s["gemini_voice"])
    if want in ("auto", "kokoro", "gemini") and Kokoro.ready():
        return Kokoro(s["kokoro_voice"], s["kokoro_speed"])
    return Basic()


def narrate(scene: dict, folder: Path, want: str, s: dict, note=lambda x: None):
    """Speak every step. Returns (file names per shot, voice used). One video never mixes voices."""
    from .llm import LLMError
    folder.mkdir(parents=True, exist_ok=True)
    order = [pick(want, s)]
    if order[0].name == "gemini":
        order.append(pick("auto", s))
    if order[-1].name != "basic":
        order.append(Basic())
    for v in order:
        out, ok = [], True
        tag = f"{v.name}-{getattr(v, 'voice', '')}-{getattr(v, 'speed', '')}"
        for sh in scene["shots"]:
            out.append([])
            for st in sh["steps"]:
                text = str(st.get("speak") or st["say"])
                f = folder / ("say-" + hashlib.sha256((tag + "|" + text).encode()).hexdigest()[:16] + ".wav")
                if not f.exists():
                    try:
                        _write(f, *v.make(text))
                    except LLMError as e:
                        note(f"Google's voice isn't available ({e}), so using another voice")
                        ok = False
                    except Exception as e:
                        if v.name == "basic":
                            raise
                        note(f"The {v.name} voice failed ({type(e).__name__}), so using another voice")
                        ok = False
                    if not ok:
                        break
                out[-1].append(f.name)
            if not ok:
                break
        if ok:
            return out, v.name
    raise RuntimeError("no voice worked")
