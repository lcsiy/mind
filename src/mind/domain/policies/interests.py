"""Only explicit short, public search topics can enter the shared projection."""

from __future__ import annotations

import re

_TOPIC = re.compile(r"[A-Za-z0-9\u4e00-\u9fff +\-]{2,20}")
_PRIVATE = re.compile(
    r"\d{5}|[a-z0-9]{16}|(?:uid|token|secret|password|cookie|sessdata|apikey|BV[a-z0-9]{10})"
    r"|账号|密码|口令|密钥|验证码|住址|身份证|手机号|私信|聊天记录",
    re.I,
)
LIFETIME_MS = 72 * 3600_000


def update_interests(
    previous: list[dict], proposed: object, now_ms: int, *, names: tuple[str, ...] = ()
) -> list[dict]:
    by_topic: dict[str, dict] = {}
    for item in previous:
        if 0 <= now_ms - item["at_ms"] < LIFETIME_MS:
            by_topic[item["topic"].casefold()] = item
    if isinstance(proposed, list):
        for raw in proposed[:2]:
            if not isinstance(raw, str) or not _TOPIC.fullmatch(raw):
                continue
            topic = " ".join(raw.split())
            if (
                len(topic) < 2
                or not any(c.isalpha() for c in topic)
                or _PRIVATE.search(topic.replace(" ", "").replace("-", ""))
                or any(len(n) >= 2 and n.casefold() in topic.casefold() for n in names)
            ):
                continue
            key = topic.casefold()
            by_topic.pop(key, None)
            by_topic[key] = {"topic": topic, "at_ms": now_ms}
    return list(by_topic.values())[-6:]
