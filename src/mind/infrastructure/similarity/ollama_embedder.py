"""Ollama embedding similarity engine with difflib fallback and circuit breaker."""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from difflib import SequenceMatcher
from http.client import HTTPException

from mind.domain.models import normalize_text, valid_embedding


def cosine_similarity(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = sum(x * x for x in a) ** 0.5
    nb = sum(y * y for y in b) ** 0.5
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / (na * nb)


class OllamaSimilarityEngine:
    def __init__(
        self,
        enabled: bool = True,
        url: str = "http://localhost:11434/api/embeddings",
        model: str = "qwen3-embedding:0.6b",
        timeout_sec: float = 2.0,
        cooldown_sec: float = 300.0,
        cold_start_timeout_sec: float = 10.0,
        on_health: Callable[[str, str], None] | None = None,
    ) -> None:
        self.enabled = enabled
        self.url = url
        self.model = model
        self.timeout_sec = timeout_sec
        self.cooldown_sec = cooldown_sec
        self.cold_start_timeout_sec = max(timeout_sec, cold_start_timeout_sec)
        self.on_health = on_health
        self._warm = False
        self._broken_until = 0.0
        self._cache: dict[str, list[float]] = {}

    @property
    def model_name(self) -> str:
        return self.model

    def embed(self, text: str) -> list[float] | None:
        if not self.enabled:
            return None
        key = normalize_text(text)
        if key in self._cache:
            return self._cache[key]
        if time.monotonic() < self._broken_until:
            return None
        timeout = self.timeout_sec if self._warm else self.cold_start_timeout_sec
        try:
            body = json.dumps({"model": self.model, "prompt": text}).encode("utf-8")
            req = urllib.request.Request(
                self.url, data=body, headers={"Content-Type": "application/json"}
            )
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            emb = data.get("embedding") if isinstance(data, dict) else None
        except urllib.error.URLError as exc:
            self._degrade("timeout" if isinstance(exc.reason, TimeoutError) else "service_error")
            return None
        except TimeoutError:
            self._degrade("timeout")
            return None
        except (OSError, HTTPException):
            self._degrade("service_error")
            return None
        except (ValueError, OverflowError):
            self._degrade("invalid_response")
            return None

        if not valid_embedding(emb):
            self._degrade("invalid_vector")
            return None
        self._cache[key] = emb
        if not self._warm and self.on_health:
            self.on_health("ok", "")
        self._warm = True
        return emb

    def _degrade(self, reason: str) -> None:
        self._warm = False
        self._broken_until = time.monotonic() + self.cooldown_sec
        if self.on_health:
            self.on_health("degraded", reason)

    def score(
        self,
        text_a: str,
        text_b: str,
        vec_a: list[float] | None = None,
        vec_b: list[float] | None = None,
    ) -> float:
        if self.enabled and vec_a and vec_b and len(vec_a) == len(vec_b):
            return cosine_similarity(vec_a, vec_b)
        return SequenceMatcher(None, normalize_text(text_a), normalize_text(text_b)).ratio()
