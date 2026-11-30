"""Small multi-model router (same idea as the Flash AI router).

Tries free models best-first. A model that fails (rate limit, server error, timeout,
bad key or an answer that the caller cannot use) is put on cooldown and the next
one is tried. Per-minute limits are respected by waiting between calls.
"""

from __future__ import annotations

import logging
import os
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional, TypeVar

import requests
import yaml

log = logging.getLogger(__name__)
T = TypeVar("T")

COOLDOWN_LIMIT = 90.0      # seconds after a 429
COOLDOWN_ERROR = 300.0     # seconds after other errors
TIMEOUT = 75


@dataclass
class Model:
    provider: str
    id: str
    base_url: str
    key_env: str
    vision: bool
    rpm: int
    last_call: float = 0.0
    cooldown_until: float = 0.0
    errors: list = field(default_factory=list)

    @property
    def name(self) -> str:
        return f"{self.provider}:{self.id}"

    @property
    def key(self) -> str:
        return os.environ.get(self.key_env, "").strip()


class NoModelAvailable(RuntimeError):
    pass


def _short(msg: str) -> str:
    """One readable line for the console (full error stays in report.md)."""
    low = msg.lower()
    if "503" in msg or "high demand" in low or "overloaded" in low:
        return "busy right now"
    if "429" in msg or "rate limit" in low or "quota" in low:
        return "free limit reached"
    if "402" in msg or "subscription" in low or "credit" in low:
        return "needs payment (not free any more)"
    if "401" in msg or "403" in msg:
        return "key not accepted"
    if "timed out" in low or "timeout" in low:
        return "no answer in time"
    return msg.splitlines()[0][:120]


class Router:
    def __init__(self, path: Optional[Path] = None):
        path = path or Path(__file__).with_name("models.yaml")
        cfg = yaml.safe_load(path.read_text(encoding="utf-8"))
        self.models: list[Model] = []
        for m in cfg["models"]:
            p = cfg["providers"][m["provider"]]
            base = re.sub(r"\{(\w+)\}", lambda g: os.environ.get(g.group(1), ""), p["base_url"])
            self.models.append(Model(m["provider"], m["id"], base.rstrip("/"), p["key_env"],
                                     bool(m.get("vision")), int(m.get("rpm", 10))))
        self.attempts: list[dict] = []   # for the report

    def available(self, vision: Optional[bool] = None) -> list[Model]:
        out = []
        for m in self.models:
            if not m.key or "{" in m.base_url or m.base_url.endswith("accounts//ai/v1"):
                continue
            if vision is not None and m.vision != vision:
                continue
            out.append(m)
        return out

    def _post(self, m: Model, messages: list, max_tokens: int, temperature: float) -> str:
        wait = m.last_call + 60.0 / max(1, m.rpm) - time.time()
        if wait > 0:
            time.sleep(wait)
        m.last_call = time.time()
        body = {"model": m.id, "messages": messages, "max_tokens": max_tokens, "temperature": temperature}
        r = requests.post(f"{m.base_url}/chat/completions", json=body, timeout=TIMEOUT,
                          headers={"Authorization": f"Bearer {m.key}", "Content-Type": "application/json"})
        if r.status_code == 429:
            m.cooldown_until = time.time() + COOLDOWN_LIMIT
            raise RuntimeError(f"429 rate limit: {r.text[:200]}")
        if r.status_code >= 400:
            m.cooldown_until = time.time() + COOLDOWN_ERROR
            raise RuntimeError(f"HTTP {r.status_code}: {r.text[:300]}")
        data = r.json()
        content = data["choices"][0]["message"].get("content") or ""
        if isinstance(content, list):  # some providers return content parts
            content = "".join(part.get("text", "") for part in content if isinstance(part, dict))
        if not content.strip():
            raise RuntimeError("empty answer")
        return content

    def ask(self, build_messages: Callable[[Model], list], parse: Callable[[str], T], *,
            vision_first: bool = True, max_tokens: int = 4000, temperature: float = 0.4,
            allow_text_only: bool = True) -> tuple[T, Model]:
        """Ask models in order until one returns an answer that `parse` accepts.

        `build_messages(model)` builds the request for that model (with or without images).
        `parse(text)` must raise on an unusable answer.
        """
        order = self.available(True) if vision_first else []
        if allow_text_only:
            order += self.available(False)
        if not order:
            raise NoModelAvailable("no model has an API key set")
        for m in order:
            if m.cooldown_until > time.time():
                continue
            t0 = time.time()
            try:
                text = self._post(m, build_messages(m), max_tokens, temperature)
                result = parse(text)
            except Exception as exc:  # noqa: BLE001 - any failure means: try the next model
                if m.cooldown_until < time.time():
                    m.cooldown_until = time.time() + COOLDOWN_ERROR
                msg = str(exc)[:300]
                m.errors.append(msg)
                self.attempts.append({"model": m.name, "ok": False, "seconds": round(time.time() - t0, 1),
                                      "error": msg})
                log.warning("%s: %s - trying the next model", m.name, _short(msg))
                continue
            self.attempts.append({"model": m.name, "ok": True, "seconds": round(time.time() - t0, 1)})
            log.info("model %s answered in %.1fs", m.name, time.time() - t0)
            return result, m
        raise NoModelAvailable("every model failed or is cooling down")
