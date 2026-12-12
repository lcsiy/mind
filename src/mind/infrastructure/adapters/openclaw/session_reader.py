"""OpenClaw ConversationSource implementation (read-only SQLite reader supporting event_zstd)."""
from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Iterable

from mind.domain.policies.time_window import make_tz

OPS_NOISE_PREFIXES = (
    "备份完成",
    "DSS ",
    "**DSS ",
    "# DSS",
    "上午场分钟采集",
    "下午场分钟采集",
    "📊 分钟采集",
    "今天这份补记落在",
    "【Mind",
)
IGNORED_ASSISTANT_TEXTS = {"", "NO_REPLY", "HEARTBEAT_OK"}

_RE_ACTIVE_MEM = re.compile(
    r"^\s*Context:\s*\n<active_memory_plugin>.*?</active_memory_plugin>\s*",
    re.DOTALL,
)
_RE_MSG_ID_LINE = re.compile(r"^\s*\[message_id:\s*[^\]]+\]\s*\n?")
_RE_OPEN_ID_PREFIX = re.compile(r"^\s*ou_[A-Za-z0-9_]+\s*:\s*")


@dataclass(frozen=True)
class ChatMessage:
    created_at: int
    seq: int
    kind: str  # "user" | "assistant" | "proactive"
    text: str


def _decompress_zstd(blob: bytes) -> str:
    try:
        from compression import zstd  # Python 3.14+
        return zstd.decompress(blob).decode("utf-8", errors="replace")
    except ImportError:
        pass
    try:
        import zstandard  # type: ignore[import-not-found]
        return zstandard.ZstdDecompressor().decompress(blob).decode("utf-8", errors="replace")
    except ImportError as exc:
        raise RuntimeError(
            "Cannot decode compressed session events: neither Python 3.14 compression.zstd nor zstandard is installed"
        ) from exc


def _decode_event(event_json: str | None, event_zstd: bytes | None) -> dict | None:
    raw = event_json
    if not raw and event_zstd:
        raw = _decompress_zstd(bytes(event_zstd))
    if not raw:
        return None
    try:
        obj = json.loads(raw)
        return obj if isinstance(obj, dict) else None
    except json.JSONDecodeError:
        return None


def _extract_content_text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        has_image = False
        for blk in content:
            if not isinstance(blk, dict):
                continue
            btype = blk.get("type")
            if btype == "text":
                t = blk.get("text")
                if isinstance(t, str) and t.strip():
                    parts.append(t)
            elif btype in ("image", "image_url"):
                has_image = True
        text = "\n".join(parts).strip()
        if not text and has_image:
            return "[图片]"
        return text
    return ""


def _clean_user_text(raw: str) -> str:
    text = _RE_ACTIVE_MEM.sub("", raw or "")
    text = _RE_MSG_ID_LINE.sub("", text)
    text = _RE_OPEN_ID_PREFIX.sub("", text)
    return text.strip()


def _normalize_multiline(text: str, max_chars: int) -> str:
    lines = [ln.rstrip() for ln in text.strip().splitlines()]
    compact: list[str] = []
    blank = False
    for ln in lines:
        if not ln:
            if not blank:
                compact.append("")
            blank = True
        else:
            compact.append(ln)
            blank = False
    out = "\n".join(compact).strip()
    if max_chars > 0 and len(out) > max_chars:
        out = out[:max_chars].rstrip() + "…（后略）"
    return out


def _is_ops_noise(text: str, extra_prefixes: Iterable[str] = ()) -> bool:
    head = text.lstrip()
    return any(head.startswith(p) for p in (*OPS_NOISE_PREFIXES, *extra_prefixes))


def _format_age(now_ms: int, then_ms: int) -> str:
    diff_min = max(0, int((now_ms - then_ms) // 60_000))
    if diff_min < 60:
        return f"约 {diff_min} 分钟前"
    hours, mins = divmod(diff_min, 60)
    if hours < 24:
        return f"约 {hours} 小时 {mins} 分钟前" if mins else f"约 {hours} 小时前"
    days, rem_h = divmod(hours, 24)
    return f"约 {days} 天 {rem_h} 小时前" if rem_h else f"约 {days} 天前"


def _format_model_spec(provider: str | None, model: str | None) -> str | None:
    m = (model or "").strip() if isinstance(model, str) else ""
    if not m:
        return None
    if "/" in m:
        return m
    p = (provider or "").strip() if isinstance(provider, str) else ""
    return f"{p}/{m}" if p else m


class OpenClawSessionReader:
    """Safe read-only ConversationSource backed by OpenClaw agent SQLite database."""

    def __init__(
        self,
        db_path: Path | str,
        main_session_key: str,
        owner_id: str,
        *,
        owner_name: str = "Owner",
        agent_name: str = "Assistant",
        tz_offset_hours: int = 8,
    ) -> None:
        self.db_path = Path(db_path) if str(db_path).strip() else None
        self.main_session_key = main_session_key
        self.owner_id = owner_id
        self.owner_name = owner_name or "Owner"
        self.agent_name = agent_name or "Assistant"
        self.tz_offset_hours = tz_offset_hours

    def _open_ro(self) -> sqlite3.Connection | None:
        if self.db_path is None or not self.db_path.is_file():
            return None
        try:
            return sqlite3.connect(f"file:{self.db_path}?mode=ro", uri=True, timeout=5.0)
        except (sqlite3.Error, OSError):
            return None

    def _resolve_session_ids(
        self, db: sqlite3.Connection, max_windows: int = 3
    ) -> list[str]:
        if not self.main_session_key:
            return []
        sids: list[str] = []
        try:
            row = db.execute(
                "SELECT current_session_id FROM session_nodes WHERE session_key = ?",
                (self.main_session_key,),
            ).fetchone()
            if row and row[0]:
                sids.append(str(row[0]))
        except sqlite3.Error:
            pass
        try:
            rows = db.execute(
                "SELECT session_id FROM session_windows "
                "WHERE session_key = ? ORDER BY created_at DESC LIMIT ?",
                (self.main_session_key, max_windows),
            ).fetchall()
            for (sid,) in rows:
                if sid and str(sid) not in sids:
                    sids.append(str(sid))
        except sqlite3.Error:
            pass
        return sids

    def _is_owner_user_msg(self, msg: dict) -> bool:
        if msg.get("role") != "user":
            return False
        meta = msg.get("__openclaw") or {}
        if meta.get("senderIsOwner") is True:
            return True
        return bool(self.owner_id) and str(meta.get("senderId", "")).startswith(self.owner_id)

    def get_last_owner_active_ms(self) -> int:
        db = self._open_ro()
        if db is None:
            return 0
        try:
            cols = {
                r[1]
                for r in db.execute('PRAGMA table_info("transcript_events")').fetchall()
            }
            if not cols:
                return 0
            select_zstd = "event_zstd" if "event_zstd" in cols else "NULL AS event_zstd"
            has_role = "message_role" in cols
            where_role = "AND message_role = 'user'" if has_role else ""
            sids = self._resolve_session_ids(db)
            best = 0
            if sids:
                for sid in sids:
                    rows = db.execute(
                        f"SELECT created_at, event_json, {select_zstd} "
                        f"FROM transcript_events "
                        f"WHERE session_id = ? {where_role} "
                        f"ORDER BY seq DESC LIMIT 200",
                        (sid,),
                    ).fetchall()
                    for created_at, ej, ez in rows:
                        ev = _decode_event(ej, ez)
                        msg = ev.get("message") if ev else None
                        if isinstance(msg, dict) and self._is_owner_user_msg(msg):
                            best = max(best, int(created_at or 0))
                            break
                return best

            where_only = "WHERE message_role = 'user'" if has_role else ""
            rows = db.execute(
                f"SELECT created_at, event_json, {select_zstd} "
                f"FROM transcript_events {where_only} "
                f"ORDER BY created_at DESC LIMIT 500"
            ).fetchall()
            for created_at, ej, ez in rows:
                ev = _decode_event(ej, ez)
                msg = ev.get("message") if ev else None
                if isinstance(msg, dict) and self._is_owner_user_msg(msg):
                    return int(created_at or 0)
            return 0
        except sqlite3.Error:
            return 0
        finally:
            db.close()

    def get_main_session_model(self) -> str | None:
        if not self.main_session_key:
            return None
        db = self._open_ro()
        if db is None:
            return None
        try:
            row = db.execute(
                "SELECT entry_json FROM session_nodes WHERE session_key = ?",
                (self.main_session_key,),
            ).fetchone()
        except sqlite3.Error:
            return None
        finally:
            db.close()
        if not row or not row[0]:
            return None
        try:
            entry = json.loads(row[0])
        except (TypeError, json.JSONDecodeError):
            return None
        if not isinstance(entry, dict):
            return None
        return _format_model_spec(
            entry.get("providerOverride"), entry.get("modelOverride")
        ) or _format_model_spec(entry.get("modelProvider"), entry.get("model"))

    def fetch_recent_chat(
        self,
        now_ms: int,
        max_interactive: int = 16,
        max_proactive: int = 5,
        proactive_fallback_hours: int = 12,
        scan_limit: int = 300,
    ) -> list[ChatMessage]:
        db = self._open_ro()
        if db is None:
            return []
        try:
            sids = self._resolve_session_ids(db)
            if not sids:
                return []
            cols = {
                r[1]
                for r in db.execute('PRAGMA table_info("transcript_events")').fetchall()
            }
            select_zstd = "event_zstd" if "event_zstd" in cols else "NULL AS event_zstd"
            where_role = (
                "AND message_role IN ('user', 'assistant')"
                if "message_role" in cols
                else ""
            )

            interactive: list[ChatMessage] = []
            proactive: list[ChatMessage] = []

            for sid in sids:
                if len(interactive) >= max_interactive and len(proactive) >= max_proactive:
                    break
                rows = db.execute(
                    f"SELECT seq, created_at, event_json, {select_zstd} "
                    f"FROM transcript_events "
                    f"WHERE session_id = ? {where_role} "
                    f"ORDER BY seq DESC LIMIT ?",
                    (sid, scan_limit),
                ).fetchall()
                for seq, created_at, ej, ez in rows:
                    ev = _decode_event(ej, ez)
                    if not ev:
                        continue
                    msg = ev.get("message")
                    if not isinstance(msg, dict):
                        continue
                    role = msg.get("role")
                    ca = int(created_at or 0)
                    if role == "user":
                        if not self._is_owner_user_msg(msg):
                            continue
                        text = _clean_user_text(_extract_content_text(msg.get("content")))
                        if text and len(interactive) < max_interactive:
                            interactive.append(ChatMessage(ca, int(seq), "user", text))
                    elif role == "assistant":
                        if msg.get("stopReason") == "toolUse":
                            continue
                        text = _extract_content_text(msg.get("content")).strip()
                        if text in IGNORED_ASSISTANT_TEXTS:
                            continue
                        model = str(msg.get("model") or "")
                        provider = str(msg.get("provider") or "")
                        if model == "automation-result":
                            if not _is_ops_noise(text) and len(proactive) < max_proactive * 3:
                                proactive.append(ChatMessage(ca, int(seq), "proactive", text))
                        elif model == "command" or provider == "openclaw":
                            continue
                        else:
                            if len(interactive) < max_interactive:
                                interactive.append(ChatMessage(ca, int(seq), "assistant", text))
        except sqlite3.Error:
            return []
        finally:
            db.close()

        if interactive:
            earliest = min(m.created_at for m in interactive)
            cutoff = earliest - 30 * 60_000
        else:
            cutoff = now_ms - proactive_fallback_hours * 3600 * 1000
        proactive_kept = [m for m in proactive if m.created_at >= cutoff][:max_proactive]
        merged = interactive + proactive_kept
        merged.sort(key=lambda m: (m.created_at, m.seq))
        return merged

    def format_recent_chat(
        self,
        now_ms: int,
        max_interactive: int = 16,
        max_proactive: int = 5,
        max_total_chars: int = 5000,
    ) -> str:
        msgs = self.fetch_recent_chat(
            now_ms=now_ms,
            max_interactive=max_interactive,
            max_proactive=max_proactive,
        )
        if not msgs:
            return "（主会话暂无近期对话记录）"
        tz = make_tz(self.tz_offset_hours)
        now_str = datetime.fromtimestamp(now_ms / 1000, tz).strftime("%Y-%m-%d %H:%M")
        last_user = max((m.created_at for m in msgs if m.kind == "user"), default=0)
        if last_user:
            lu_str = datetime.fromtimestamp(last_user / 1000, tz).strftime("%m-%d %H:%M")
            header = (
                f"（主会话近期原话，按时间正序；当前 {now_str}，"
                f"{self.owner_name} 最后发言于 {lu_str}，{_format_age(now_ms, last_user)}）"
            )
        else:
            header = (
                f"（主会话近期记录，按时间正序；当前 {now_str}，"
                f"近期窗口内 {self.owner_name} 尚未发言）"
            )

        entries: list[str] = []
        for m in msgs:
            ts_str = datetime.fromtimestamp(m.created_at / 1000, tz).strftime("%m-%d %H:%M")
            if m.kind == "user":
                speaker, body = self.owner_name, _normalize_multiline(m.text, 600)
            elif m.kind == "assistant":
                speaker, body = self.agent_name, _normalize_multiline(m.text, 450)
            else:
                speaker = f"{self.agent_name}（主动消息）"
                body = _normalize_multiline(m.text, 240)
            entries.append(f"- [{ts_str}] {speaker}: " + body.replace("\n", "\n  "))

        selected: list[str] = []
        total = len(header) + 1
        for entry in reversed(entries):
            cost = len(entry) + 1
            if selected and total + cost > max_total_chars:
                break
            selected.append(entry)
            total += cost
        selected.reverse()
        return "\n".join([header, *selected])
