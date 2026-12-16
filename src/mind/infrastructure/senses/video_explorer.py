"""Bounded local requests to the optional video plugin. No shell or account data."""

import json
import subprocess
import sys
from pathlib import Path


class BilibiliExplorer:
    def __init__(self, script: Path):
        self.script = script

    def _call(self, **payload: str) -> dict:
        result = subprocess.run(
            [sys.executable, "-B", str(self.script)],
            input=json.dumps(payload, ensure_ascii=False),
            capture_output=True,
            text=True,
            timeout=42,
            check=True,
        )
        response = json.loads(result.stdout)
        if not isinstance(response, dict) or response.get("ok") is not True:
            raise RuntimeError("video plugin unavailable")
        return response

    def prepare(self, run_id: str, topic: str) -> list[dict]:
        videos = self._call(action="prepare", run_id=run_id, topic=topic)["videos"]
        if not isinstance(videos, list) or len(videos) > 2:
            raise ValueError("invalid video evidence")
        return videos

    def share(self, run_id: str, bvid: str, reason: str) -> bool:
        return (
            self._call(action="share", run_id=run_id, bvid=bvid, reason=reason).get("sent") is True
        )
