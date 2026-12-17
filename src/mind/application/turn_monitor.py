"""Correlate one-shot host receipts with durable outputs under the instance lock."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from mind.domain.events import EventBus, TurnRecorded
from mind.domain.policies.time_window import day_key
from mind.domain.ports import Clock, Notifier, StateRepository

_STATE = "turn_health"
_NAMES = {"think": "思考", "report": "日报", "review": "选片", "exec": "执行", "ask": "请示"}


def turn_summary(states: StateRepository, day: str) -> dict:
    data = states.get_json(_STATE, {})
    today = data.get("counts", {}) if data.get("day") == day else {}
    return {
        "today": today,
        "pending": len(data.get("pending", [])),
        "latest": data.get("latest", {}),
        "consecutive_failures": data.get("failures", {}),
        "alerts": data.get("alerts", {}),
    }


class TurnMonitor:
    def __init__(
        self,
        states: StateRepository,
        events: EventBus,
        clock: Clock,
        receipts: Callable[[set[str]], dict[str, str]],
        inbox: Path,
        notifier: Notifier | None,
        tz_offset_hours: int,
    ):
        self.states = states
        self.events = events
        self.clock = clock
        self.receipts = receipts
        self.inbox = inbox
        self.notifier = notifier
        self.tz = tz_offset_hours

    def submitted(
        self,
        kind: str,
        key: str,
        job_id: str,
        scheduled: int,
        timeout: int,
        light: bool,
        accepted: bool,
    ) -> None:
        now = self.clock.now_ms()
        data = self.states.get_json(_STATE, {})
        record = {
            "kind": kind,
            "run_id": key,
            "job_id": job_id,
            "submitted_at": now,
            "deadline": max(scheduled, now) + timeout * 1000 + 60_000,
            "light": light,
        }
        if accepted:
            data.setdefault("pending", []).append(record)
            self._record(data, record, now, "submitted", "")
        else:
            self._record(data, record, now, "failed", "submission")
        self.states.set_json(_STATE, data, now)

    def _record(self, data: dict, job: dict, now: int, status: str, reason: str) -> None:
        kind = job["kind"]
        day = day_key(now, self.tz)
        if day != data.get("day"):
            data.update(day=day, counts={})
        counts = data["counts"].setdefault(kind, {})
        counts[status] = counts.get(status, 0) + 1
        row = dict(job, status=status, reason=reason, updated_at=now)
        data.setdefault("latest", {})[kind] = row
        if status != "submitted":
            data["history"] = [*data.get("history", [])[-63:], row]
            failures = data.setdefault("failures", {})
            if status in ("failed", "timeout"):
                failures[kind] = failures.get(kind, 0) + 1
            elif status == "succeeded":
                failures[kind] = 0
                data.setdefault("alerts", {}).pop(kind, None)
        self.events.publish(TurnRecorded(now, kind, job["run_id"], job["job_id"], status, reason))

    def _output(self, job: dict) -> str:
        key = job["run_id"]
        kind = job["kind"]
        if kind == "think":
            if key + ".json" in self.states.get_json("processed_inbox", {}).get("files", []):
                return "succeeded"
            if (self.inbox / "failed" / (key + ".json")).is_file():
                return "invalid_output"
        elif job["light"] and kind in ("report", "review"):
            field, match = ("report_draft", "day") if kind == "report" else ("video_review", "id")
            current = self.states.get_json(field, {})
            if current.get(match) == key:
                state = current.get("status")
                if state in ("sent", "declined"):
                    return "succeeded"
                if state in ("invalid", "cancelled", "unconfirmed", "expired", "failed"):
                    return state
        elif job.get("host_ok"):
            # Non-draft turns have separate execution / delivery accounting.
            return "succeeded"
        return ""

    def _cancel_waiting(self, job: dict, now: int, status: str) -> None:
        if not job["light"] or job["kind"] not in ("report", "review"):
            return
        field, match = (
            ("report_draft", "day") if job["kind"] == "report" else ("video_review", "id")
        )
        current = self.states.get_json(field, {})
        if current.get(match) == job["run_id"] and current.get("status") == "waiting":
            self.states.set_json(field, dict(current, status=status), now)

    def reconcile(self, now: int, *, poll: bool = True) -> None:
        data = self.states.get_json(_STATE, {})
        pending = data.get("pending", [])
        ids = {j["job_id"] for j in pending if j["job_id"] and not j.get("host_ok")}
        answers = {}
        if poll and ids:
            try:
                answers = self.receipts(ids)
            except Exception:
                # A missing history channel is not a model error.
                answers = {}
        keep = []
        dirty = False
        for job in pending:
            receipt = answers.get(job["job_id"], "")
            if receipt == "ok":
                job["host_ok"] = True
                dirty = True
            output = self._output(job)
            if receipt and receipt != "ok":
                status, reason = ("timeout" if receipt == "timeout" else "failed"), receipt
            elif output == "succeeded":
                # Files can become visible while the host is still finalizing the turn.
                if not job.get("host_ok"):
                    if now < job["deadline"]:
                        keep.append(job)
                        continue
                    status, reason = "timeout", "artifact_only"
                else:
                    status, reason = "succeeded", ""
            elif output == "cancelled":
                status, reason = "cancelled", "paused_or_stale"
            elif output == "expired" or now >= job["deadline"]:
                status, reason = "timeout", "missing_output" if job.get("host_ok") else "no_receipt"
            elif output:
                status, reason = "failed", output
            else:
                keep.append(job)
                continue
            if status in ("failed", "timeout"):
                self._cancel_waiting(job, now, status)
            self._record(data, job, now, status, reason)
            dirty = True
        if dirty:
            data["pending"] = keep
            self.states.set_json(_STATE, data, now)
        if poll:
            self._alert(data, now)

    def _alert(self, data: dict, now: int) -> None:
        if not self.notifier or not data.get("failures") or self.states.load_control().paused:
            return
        alerts = data.setdefault("alerts", {})
        kinds = [kind for kind, n in data["failures"].items() if n >= 2 and kind not in alerts]
        if not kinds:
            return
        for kind in kinds:
            alerts[kind] = "attempted"
        self.states.set_json(_STATE, data, now)
        names = "、".join(_NAMES[k] for k in kinds)
        try:
            result = self.notifier.send(
                f"Mind 运行异常，{names}回合连续失败或超时。请查看 mind status 的 turns 和宿主任务回执。"
            )
            ok = result.ok and bool(result.message_id)
        except Exception:
            ok = False
        for kind in kinds:
            alerts[kind] = "sent" if ok else "unconfirmed"
        self.states.set_json(_STATE, data, now)
