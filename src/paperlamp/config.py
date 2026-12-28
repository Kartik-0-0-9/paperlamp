"""Where things live, the settings file, and the key store."""
from __future__ import annotations

import json
import os
import stat
import tempfile
from pathlib import Path

APP = Path(__file__).resolve().parents[2]
LIBRARY = Path(os.environ.get("PAPERLAMP_LIBRARY") or APP / "library")
PRIVATE = Path(os.environ.get("PAPERLAMP_PRIVATE") or Path.home() / ".config" / "paperlamp")   # never inside the app folder
VOICES = Path(os.environ.get("PAPERLAMP_VOICES") or Path.home() / ".local" / "share" / "paperlamp" / "voices")

DEFAULTS = {
    "provider": "gemini",                # gemini, ollama, or openai (any service with an OpenAI-style address)
    # tried in this order; the next one is used when a day's free requests run out
    "gemini_models": ["gemini-3.8-flash", "gemini-3.6-flash", "gemini-3.5-flash-lite", "gemini-3.1-flash-lite"],
    "ollama_url": "http://127.0.0.1:11434",
    "ollama_model": "qwen3:14b",
    "openai_url": "",
    "openai_model": "",
    "voice": "auto",                     # auto, kokoro, basic, gemini
    "kokoro_voice": "af_heart",
    "kokoro_speed": 1.0,
    "gemini_tts_model": "gemini-3.8-flash-lite-tts",
    "gemini_voice": "Kore",
    "big": 3,                            # big-picture videos for each paper (0 to 5)
    "deep": 3,                           # deep-maths videos for each paper (0 to 5)
    "audience": "a science student who is comfortable with calculus, linear algebra and probability",
    "height": 720,                       # 720 or 1080
    "fps": 30,
    "captions": True,
    "port": 8765,
}


def write_json(path: Path, data):
    """Write whole files only, so a crash never leaves half a file behind."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.chmod(tmp, 0o644)
    os.replace(tmp, path)


def read_json(path: Path, default=None):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def settings() -> dict:
    s = dict(DEFAULTS)
    s.update({k: v for k, v in (read_json(APP / "settings.json", {}) or {}).items() if k in DEFAULTS})
    return s


def save_setting(key, value):
    cur = read_json(APP / "settings.json", {}) or {}
    cur[key] = value
    write_json(APP / "settings.json", cur)


# ---- the key. It lives in one file that only this user can read, outside the app folder.
def _key_file(name):
    return PRIVATE / f"{name}.key"


def save_key(name: str, key: str):
    PRIVATE.mkdir(parents=True, exist_ok=True)
    os.chmod(PRIVATE, 0o700)
    f = _key_file(name)
    fd = os.open(f, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as h:
        h.write(key.strip())
    os.chmod(f, 0o600)


def load_key(name: str) -> str | None:
    try:
        return _key_file(name).read_text().strip() or None
    except FileNotFoundError:
        return None


def forget_key(name: str) -> bool:
    try:
        _key_file(name).unlink()
        return True
    except FileNotFoundError:
        return False


def key_is_private(name: str) -> bool:
    try:
        return stat.S_IMODE(_key_file(name).stat().st_mode) & 0o077 == 0
    except FileNotFoundError:
        return True
