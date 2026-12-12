"""Ollama embedding similarity engine with difflib fallback and circuit breaker."""
from __future__ import annotations

import json
import time
import urllib.request
from difflib import SequenceMatcher

from mind.domain.models import normalize_text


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
    ) -> None:
        self.enabled = enabled
        self.url = url
        self.model = model
        self.timeout_sec = timeout_sec
        self.cooldown_sec = cooldown_sec
        self._broken_until = 0.0
        self._cache: dict[str, list[float]] = {}

    @property
    def model_name(self) -> str:
        return self.model

    def embed(self, text: str) -> list[float] | None:
        if not self.enabled or time.monotonic() < self._broken_until:
            return None
        key = normalize_text(text)
        if key in self._cache:
            return self._cache[key]
        try:
            body = json.dumps({"model": self.model, "prompt": text}).encode("utf-8")
            req = urllib.request.Request(
                self.url, data=body, headers={"Content-Type": "application/json"}
            )
            with urllib.request.urlopen(req, timeout=self.timeout_sec) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            emb = data.get("embedding")
            if isinstance(emb, list) and emb:
                self._cache[key] = emb
                return emb
        except Exception:
            self._broken_until = time.monotonic() + self.cooldown_sec
        return None

    def score(
        self,
        text_a: str,
        text_b: str,
        vec_a: list[float] | None = None,
        vec_b: list[float] | None = None,
    ) -> float:
        if vec_a and vec_b and len(vec_a) == len(vec_b):
            return cosine_similarity(vec_a, vec_b)
        return SequenceMatcher(None, normalize_text(text_a), normalize_text(text_b)).ratio()
