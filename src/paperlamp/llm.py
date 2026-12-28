"""Talks to the model that plans the videos. Swap the provider in settings.json."""
from __future__ import annotations

import hashlib
import json
import re
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import config

GEMINI = "https://generativelanguage.googleapis.com/v1beta/"


class LLMError(Exception):
    """A problem the user should read."""


class OutOfFreeUse(LLMError):
    """Every free model has used up its day. Work is kept and carries on later."""


class _Skip(Exception):
    """This model can't be used now; try the next one."""


def next_reset(now=None) -> datetime:
    """Google resets daily limits at midnight Pacific time."""
    now = now or datetime.now(timezone.utc)
    try:
        from zoneinfo import ZoneInfo
        z = ZoneInfo("America/Los_Angeles")
    except Exception:
        z = timezone(timedelta(hours=-8))
    p = now.astimezone(z)
    return (p.replace(hour=0, minute=0, second=0, microsecond=0, tzinfo=None) + timedelta(days=1, minutes=3)).replace(tzinfo=z).astimezone(timezone.utc)


def _hide(text: str) -> str:
    """No key may ever reach a log, an error or the page."""
    for n in ("gemini", "openai"):
        k = config.load_key(n)
        if k and len(k) > 5:
            text = text.replace(k, "[key]")
    return re.sub(r"(AIza|AQ\.|sk-)[\w\-.]{12,}", "[key]", text)


def _post(url: str, body: dict, headers: dict, timeout=300) -> dict:
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers={"Content-Type": "application/json", **headers})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


# ---------------------------------------------------------------- how many requests today
def _count(model):
    f = config.PRIVATE / "usage.json"
    day = (next_reset() - timedelta(days=1)).strftime("%Y-%m-%d")
    u = config.read_json(f, {}) or {}
    if u.get("day") != day:
        u = {"day": day, "requests": {}, "spent": []}
    if model:
        u["requests"][model] = u["requests"].get(model, 0) + 1
        config.write_json(f, u)
    return u


def usage():
    return _count(None)


def _mark_spent(model):
    u = _count(None)
    if model not in u["spent"]:
        u["spent"].append(model)
        config.write_json(config.PRIVATE / "usage.json", u)


def gemini_call(model: str, body: dict, sleep=time.sleep) -> dict:
    """One request to Google, waiting politely when it says to slow down."""
    key = config.load_key("gemini")
    if not key:
        raise LLMError("There is no Google key yet. In a terminal, run: ./paperlamp key")
    if model in usage()["spent"]:
        raise OutOfFreeUse(f"today's free requests for {model} are used up")
    waits = 0
    while True:
        try:
            _count(model)
            return _post(f"{GEMINI}models/{model}:generateContent", body, {"x-goog-api-key": key})
        except urllib.error.HTTPError as e:
            raw = e.read(20000).decode("utf-8", "replace")
            try:
                err = json.loads(raw)
                err = (err[0] if isinstance(err, list) else err).get("error", {})
            except (json.JSONDecodeError, AttributeError, IndexError):
                err = {}
            msg = _hide(str(err.get("message", ""))[:300])
            det = json.dumps(err.get("details", []))
            if e.code == 429:
                if "PerDay" in det or re.search(r"per day|daily", msg, re.I) or '"quotaValue": "0"' in det:
                    _mark_spent(model)
                    raise OutOfFreeUse(f"today's free requests for {model} are used up") from None
                m = re.search(r'"retryDelay": "(\d+(?:\.\d+)?)s"', det)
                waits += 1
                if waits > 6:
                    raise OutOfFreeUse("Google keeps asking to slow down") from None
                sleep(min(90, float(m.group(1)) + 1 if m else 15 * waits))
                continue
            if e.code in (500, 502, 503, 504):
                waits += 1
                if waits > 4:
                    raise _Skip(f"{model} is overloaded") from None
                sleep(6 * waits)
                continue
            if e.code == 404:
                raise _Skip(f"{model} isn't offered any more") from None
            if e.code in (401, 403) or "API key" in msg:
                raise LLMError(f"Google refused the key: {msg or e.code}. Check it with: ./paperlamp check") from None
            if e.code == 400 and "location" in msg.lower():
                raise LLMError("Google says the Gemini API isn't available where you are.") from None
            raise LLMError(f"Google answered with error {e.code}: {msg}") from None
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            waits += 1
            if waits > 3:
                raise LLMError("I can't reach Google. Check your internet connection.") from None
            sleep(4 * waits)


class GeminiWriter:
    chars = 420_000

    def __init__(self, s):
        self.models = s["gemini_models"]
        self.name = "Gemini"

    def ask(self, system, user) -> tuple[str, str]:
        why, spent = [], 0
        for m in self.models:
            body = {"systemInstruction": {"parts": [{"text": system}]}, "contents": [{"role": "user", "parts": [{"text": user}]}],
                    "generationConfig": {"responseFormat": {"text": {"mimeType": "APPLICATION_JSON"}}}}
            try:
                try:
                    r = gemini_call(m, body)
                except LLMError as e:
                    if isinstance(e, OutOfFreeUse) or "error 400" not in str(e):
                        raise
                    body.pop("generationConfig")      # an older model that doesn't know this option; the prompt asks for JSON anyway
                    r = gemini_call(m, body)
                c = (r.get("candidates") or [{}])[0]
                text = "".join(p.get("text", "") for p in (c.get("content") or {}).get("parts", []) if not p.get("thought"))
                if text.strip():
                    return text, m
                why.append(f"{m} gave no answer ({c.get('finishReason') or (r.get('promptFeedback') or {}).get('blockReason') or 'empty'})")
            except OutOfFreeUse as e:
                spent += 1
                why.append(str(e))
            except _Skip as e:
                why.append(str(e))
        if spent and spent + sum("offered" in w for w in why) >= len(self.models):
            raise OutOfFreeUse("Today's free Gemini requests are used up")
        raise LLMError("No Gemini model could answer: " + "; ".join(why))


class OllamaWriter:
    """A model that runs on this computer. Private and unlimited, but small models make more mistakes."""
    chars = 60_000

    def __init__(self, s):
        self.url, self.model, self.name = s["ollama_url"].rstrip("/"), s["ollama_model"], "a local model"

    def ask(self, system, user):
        try:
            r = _post(self.url + "/api/chat", {"model": self.model, "stream": False, "format": "json",
                                               "options": {"num_ctx": 32768, "temperature": 0.3},
                                               "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}, {}, timeout=3600)
        except urllib.error.HTTPError as e:
            raise LLMError(f"Ollama answered with error {e.code}. Is the model installed? Try: ollama pull {self.model}") from None
        except (urllib.error.URLError, TimeoutError, ConnectionError):
            raise LLMError("Ollama isn't running. Start it, or go back to Gemini in settings.json.") from None
        return r["message"]["content"], self.model


class OpenAIStyleWriter:
    chars = 120_000

    def __init__(self, s):
        self.url, self.model, self.name = s["openai_url"].rstrip("/"), s["openai_model"], s["openai_model"]
        if not self.url or not self.model:
            raise LLMError('Fill in "openai_url" and "openai_model" in settings.json first.')

    def ask(self, system, user):
        k = config.load_key("openai")
        try:
            r = _post(self.url + "/chat/completions", {"model": self.model, "response_format": {"type": "json_object"},
                                                       "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]},
                      {"Authorization": f"Bearer {k}"} if k else {})
        except urllib.error.HTTPError as e:
            if e.code == 429:
                raise OutOfFreeUse("The service says its limit is reached") from None
            raise LLMError(f"The service answered with error {e.code}: {_hide(e.read(400).decode('utf-8', 'replace'))}") from None
        except (urllib.error.URLError, TimeoutError, ConnectionError):
            raise LLMError("I can't reach the model's address in settings.json.") from None
        return r["choices"][0]["message"]["content"], self.model


class ReplayWriter:
    """Plays back recorded answers, for tests. It never pretends to be a real model."""
    chars = 420_000

    def __init__(self, folder):
        self.files = sorted(Path(folder).glob("*.json"))
        self.name, self.n = "a recorded test answer", 0

    def ask(self, system, user):
        if self.n >= len(self.files):
            raise LLMError("the recorded answers ran out")
        t = self.files[self.n].read_text(encoding="utf-8")
        self.n += 1
        if t.startswith("OUT_OF_FREE_USE"):
            raise OutOfFreeUse("Today's free Gemini requests are used up")
        return t, "recorded"


def writer(s: dict):
    import os
    if os.environ.get("PAPERLAMP_REPLAY"):
        return ReplayWriter(os.environ["PAPERLAMP_REPLAY"])
    p = s["provider"]
    return {"gemini": GeminiWriter, "ollama": OllamaWriter, "openai": OpenAIStyleWriter}[p](s)


def _loads(t: str):
    t = t.strip()
    m = re.search(r"```(?:json)?\s*(.*?)```", t, re.S)
    if m:
        t = m.group(1).strip()
    a = t.find("{")
    if a > 0:
        t = t[a:]
    try:
        return json.loads(t)
    except json.JSONDecodeError as first:
        # LaTeX written with single backslashes is the usual slip: double the ones JSON doesn't know
        fixed = re.sub(r'\\(?!["\\/bfnrtu])', r"\\\\", t)
        try:
            return json.loads(fixed)
        except json.JSONDecodeError:
            try:
                return json.JSONDecoder().raw_decode(fixed)[0]
            except json.JSONDecodeError:
                raise ValueError(f"that is not valid JSON ({first.msg} at character {first.pos})") from None


_CTRL = {"\t": "\\t", "\f": "\\f", "\b": "\\b", "\r": "\\r", "\n": "\\n"}


def mend_tex(x):
    """'\\text' in badly escaped JSON arrives as a tab plus 'ext'. Put the backslash back inside maths."""
    if isinstance(x, dict):
        return {k: (_mend(v) if k == "tex" and isinstance(v, str) else mend_tex(v)) for k, v in x.items()}
    if isinstance(x, list):
        return [mend_tex(v) for v in x]
    if isinstance(x, str) and "$" in x:
        return re.sub(r"\$[^$]*\$", lambda m: _mend(m.group()), x)
    return x


def _mend(t):
    return re.sub(r"[\t\f\b\r\n](?=[a-z])", lambda m: _CTRL[m.group()], t)


def ask_json(w, system, user, cache: Path, salt=""):
    """Ask once, keep the answer. The same question never costs a second free request."""
    k = hashlib.sha256((w.name + str(salt) + "\n" + system + "\n" + user).encode()).hexdigest()[:20]
    f = cache / f"{k}.json"
    got = config.read_json(f)
    if got is None:
        text, model = w.ask(system, user)
        got = {"model": model, "text": text}
        config.write_json(f, got)
    return mend_tex(_loads(got["text"])), got["model"]
