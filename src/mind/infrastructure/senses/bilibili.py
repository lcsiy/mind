"""External sense: lightweight Bilibili glance via bili-scroll MCP helper."""

from __future__ import annotations

import json
import random
import subprocess
import sys
from pathlib import Path

from mind.domain.models import Percept, SenseContext, SenseKind, make_percept_id


class BilibiliSense:
    def __init__(
        self,
        *,
        call_script: Path | str,
        config_path: Path | str | None = None,
        keywords: list[str] | tuple[str, ...] = (),
        use_mind_interests: bool = False,
        enabled: bool = True,
        weight: float = 1.0,
        cooldown_min: int = 90,
        timeout_sec: int = 25,
        max_items: int = 3,
        ttl_hours: int = 12,
        rng: random.Random | None = None,
    ) -> None:
        self.use_mind_interests = use_mind_interests
        self.call_script = Path(call_script)
        self.config_path = Path(config_path) if config_path else None
        self._configured_keywords = [k for k in keywords if str(k).strip()]
        self._enabled = enabled
        self._weight = weight
        self._cooldown_ms = max(0, cooldown_min) * 60_000
        self.timeout_sec = max(5, timeout_sec)
        self.max_items = max(1, max_items)
        self.ttl_ms = ttl_hours * 3600 * 1000
        self._rng = rng or random.Random()

    @property
    def name(self) -> str:
        return "bilibili"

    @property
    def kind(self) -> SenseKind:
        return SenseKind.EXTERNAL

    @property
    def enabled(self) -> bool:
        return self._enabled

    @property
    def weight(self) -> float:
        return self._weight

    @property
    def cooldown_ms(self) -> int:
        return self._cooldown_ms

    def _pick_keyword(self) -> str:
        kws = list(self._configured_keywords)
        if not kws and self.config_path and self.config_path.is_file():
            try:
                data = json.loads(self.config_path.read_text(encoding="utf-8"))
                raw_kws = data.get("keywords") or []
                kws = [str(k).strip() for k in raw_kws if str(k).strip()]
            except OSError, json.JSONDecodeError:
                pass
        return self._rng.choice(kws) if kws else ""

    def perceive(self, ctx: SenseContext) -> list[Percept]:
        if not self.call_script.is_file():
            raise FileNotFoundError(f"bili call script not found: {self.call_script}")
        keyword = "" if self.use_mind_interests else self._pick_keyword()
        tool = "bili_search" if keyword else "bili_recommend"
        args: dict[str, str | int] = (
            {"keyword": keyword, "num": self.max_items} if keyword else {"ps": self.max_items}
        )
        if self.use_mind_interests:
            args["mode"] = "sense"
        args_json = json.dumps(args, ensure_ascii=False)
        proc = subprocess.run(
            [sys.executable, str(self.call_script), tool, args_json],
            capture_output=True,
            text=True,
            timeout=self.timeout_sec,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"{tool} failed")

        raw = (proc.stdout or "").strip()
        start = raw.find("{")
        if start < 0:
            raise ValueError(f"invalid response from {tool}")
        payload = json.loads(raw[start:])
        if payload.get("ok") is False or (
            self.use_mind_interests and payload.get("mode") != "sense"
        ):
            raise RuntimeError(f"{tool} discovery unavailable")
        videos = payload.get("videos") or []
        percepts: list[Percept] = []
        for vid in videos[: self.max_items]:
            if not isinstance(vid, dict):
                continue
            title = str(vid.get("title") or "").strip()
            if not title:
                continue
            author = str(vid.get("author") or "").strip()
            bvid = str(vid.get("bvid") or "").strip()
            play = vid.get("play")
            desc = str(vid.get("description") or "").replace("\n", " ").strip()[:80]
            parts = [f"B站刷到「{title}」"]
            if author:
                parts.append(f"UP:{author}")
            if play is not None:
                parts.append(f"播放:{play}")
            if bvid:
                parts.append(bvid)
            if desc:
                parts.append(f"简介:{desc}")
            if self.use_mind_interests:
                parts = ["仅观察，外部标题：" + " ".join(title.split())[:60], bvid]
            summary = " | ".join(parts)
            source = str(vid.get("source") or ("search" if keyword else "recommend"))
            percepts.append(
                Percept(
                    id=("ambient-" if self.use_mind_interests else "")
                    + make_percept_id(self.name, summary, ctx.now_ms),
                    sense=self.name,
                    kind=self.kind,
                    summary=summary,
                    observed_at=ctx.now_ms,
                    expires_at=ctx.now_ms + (0 if self.use_mind_interests else self.ttl_ms),
                    tags=("bilibili", keyword or source),
                    metadata={"source": source, "keyword": keyword, "bvid": bvid, "author": author},
                )
            )
        return percepts
