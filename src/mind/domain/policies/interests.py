"""Only explicit short, public search topics can enter the shared projection."""

from __future__ import annotations

import re

_TOPIC = re.compile(r"[A-Za-z0-9\u4e00-\u9fff +\-]{2,20}")
_PRIVATE = re.compile(
    r"\d{5}|(?:uid|token|secret|password|cookie|sessdata|apikey|BV[a-z0-9]{10})"
    r"|账号|密码|口令|密钥|验证码|住址|身份证|手机号|私信|聊天记录",
    re.I,
)
LIFETIME_MS = 72 * 3600_000


GAP_MS = 3600_000


def _topic(raw: object, names: tuple[str, ...]) -> str:
    if not isinstance(raw, str) or not _TOPIC.fullmatch(raw):
        return ""
    topic = " ".join(raw.split())
    if (
        len(topic) < 2
        or not any(c.isalpha() for c in topic)
        or re.search(r"[a-zA-Z0-9]{16}", topic)
        or _PRIVATE.search(topic.replace(" ", "").replace("-", ""))
        or any(len(n) >= 2 and n.casefold() in topic.casefold() for n in names)
    ):
        return ""
    return topic


def update_interests(
    previous: list[dict],
    proposed: object,
    now_ms: int,
    *,
    names: tuple[str, ...] = (),
    pulse_ms: int | None = None,
) -> list[dict]:
    """Only independent, dispatched pulses can add evidence. Never upgrade legacy rows."""
    by_topic: dict[str, dict] = {}
    for item in previous:
        if item.get("origin") != "self" or not _topic(item.get("topic"), names):
            continue
        history = [ts for ts in item.get("evidence", []) if 0 <= now_ms - ts < LIFETIME_MS]
        if history:
            by_topic[item["topic"].casefold().replace(" ", "")] = dict(item, evidence=history)
    if (
        isinstance(proposed, list)
        and pulse_ms is not None
        and 0 <= now_ms - pulse_ms <= 30 * 60_000
    ):
        for record in proposed[:2]:
            if not isinstance(record, dict) or record.get("origin") != "self":
                continue
            topic = _topic(record.get("topic"), names)
            if not topic:
                continue
            key = topic.casefold().replace(" ", "")
            history = by_topic.get(key, {}).get("evidence", [])
            if history and pulse_ms - history[-1] < GAP_MS:
                continue
            by_topic.pop(key, None)
            by_topic[key] = {
                "topic": topic,
                "origin": "self",
                "evidence": [*history[-2:], pulse_ms],
                "explore": record.get("explore") is True and bool(history),
            }
    # Keep independent evidence ahead of tentative ideas. Neither list is fed back to the model.
    return sorted(by_topic.values(), key=lambda x: (len(x["evidence"]) >= 2, x["evidence"][-1]))[
        -12:
    ]


def confirmed_interests(records: list[dict], now_ms: int) -> list[dict]:
    confirmed = []
    for item in update_interests(records, None, now_ms):
        history = item["evidence"]
        if len(history) >= 2:
            confirmed.append(
                {
                    "version": 2,
                    "topic": item["topic"],
                    "at_ms": history[-1],
                    "expires_ms": history[-2] + LIFETIME_MS,
                }
            )
    return confirmed[-6:]


def exploration_topic(records: list[dict], now_ms: int) -> str | None:
    eligible = {row["topic"] for row in confirmed_interests(records, now_ms)}
    for row in reversed(records):
        if (
            row.get("explore") is True
            and row.get("topic") in eligible
            and 0 <= now_ms - row["evidence"][-1] < 12 * GAP_MS
        ):
            return str(row["topic"])
    return None
