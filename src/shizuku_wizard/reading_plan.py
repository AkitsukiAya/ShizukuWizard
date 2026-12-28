"""Local, read-only-source reading plan for one activity's chapter list.

A plan is produced from one OCR sweep of the rows ShizukuWizard currently displays
(SKIP chapters and the newest unread chapter(s), not necessarily all chapters).
It is stored under work/ (local evidence only) so another process can resume
the recorded chapters without re-scanning the list for every chapter. When
that snapshot is exhausted the caller takes a new one because the game may
then reveal more chapters. It never changes game data and is not a claim that
the game itself has saved a particular dialogue position.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

PLAN_SCHEMA_VERSION = 1
PLAN_FILENAME = "reading_plan.json"
VALID_STATUSES = frozenset({"skip", "unread", "read", "locked"})


class ReadingPlanError(ValueError):
    """The local reading plan cannot be read or does not match its schema."""


@dataclass(slots=True)
class ReadingPlan:
    schema_version: int
    device: str
    event_title: str
    captured_at: str
    chapters: dict[int, str]
    queue: list[int]
    active_target: int | None = None

    @classmethod
    def from_inventory(
        cls,
        *,
        device: str,
        event_title: str,
        statuses: dict[int, str],
        visual_order: list[int],
        now: datetime | None = None,
    ) -> ReadingPlan:
        if not statuses:
            raise ReadingPlanError("章节盘点为空，不能建立阅读计划")
        if any(status not in VALID_STATUSES for status in statuses.values()):
            raise ReadingPlanError("章节盘点含有未知状态")
        ordered = list(dict.fromkeys(number for number in visual_order if number in statuses))
        for number in sorted(statuses):
            if number not in ordered:
                ordered.append(number)
        skip_chapters = sorted(number for number, status in statuses.items() if status == "skip")
        unread_chapters = [number for number in ordered if statuses[number] == "unread"]
        captured = (now or datetime.now().astimezone()).isoformat(timespec="seconds")
        return cls(
            schema_version=PLAN_SCHEMA_VERSION,
            device=device,
            event_title=event_title,
            captured_at=captured,
            chapters=dict(sorted(statuses.items())),
            queue=skip_chapters + unread_chapters,
        )

    @property
    def next_target(self) -> int | None:
        return self.queue[0] if self.queue else None

    @property
    def read_chapters(self) -> list[int]:
        return sorted(number for number, status in self.chapters.items() if status == "read")

    @property
    def skip_chapters(self) -> list[int]:
        return sorted(number for number, status in self.chapters.items() if status == "skip")

    @property
    def unread_chapters(self) -> list[int]:
        return [number for number in self.queue if self.chapters.get(number) == "unread"]

    @property
    def locked_chapters(self) -> list[int]:
        return sorted(number for number, status in self.chapters.items() if status == "locked")

    def consume(self, chapter: int) -> None:
        """Mark the selected chapter read and remove it from the pending queue."""
        if chapter not in self.chapters:
            raise ReadingPlanError(f"计划中没有第 {chapter} 话")
        self.chapters[chapter] = "read"
        self.queue = [number for number in self.queue if number != chapter]
        if self.active_target == chapter:
            self.active_target = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "device": self.device,
            "event_title": self.event_title,
            "captured_at": self.captured_at,
            "chapters": {str(number): status for number, status in sorted(self.chapters.items())},
            "queue": list(self.queue),
            "active_target": self.active_target,
        }

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(path.name + ".tmp")
        temporary.write_text(
            json.dumps(self.to_dict(), ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
            newline="\n",
        )
        temporary.replace(path)

    @classmethod
    def load(cls, path: Path) -> ReadingPlan | None:
        if not path.exists():
            return None
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise ReadingPlanError(f"阅读计划读取失败：{exc}") from exc
        return cls.from_dict(payload)

    @classmethod
    def from_dict(cls, payload: Any) -> ReadingPlan:
        if not isinstance(payload, dict):
            raise ReadingPlanError("阅读计划顶层必须是 JSON 对象")
        try:
            schema_version = payload["schema_version"]
            device = payload["device"]
            event_title = payload["event_title"]
            captured_at = payload["captured_at"]
            raw_chapters = payload["chapters"]
            raw_queue = payload["queue"]
            active_target = payload.get("active_target")
        except KeyError as exc:
            raise ReadingPlanError(f"阅读计划缺少字段：{exc}") from exc
        if schema_version != PLAN_SCHEMA_VERSION:
            raise ReadingPlanError(f"不支持的阅读计划版本：{schema_version!r}")
        if not isinstance(device, str) or not isinstance(event_title, str) or not captured_at:
            raise ReadingPlanError("阅读计划的设备、活动名或盘点时间格式不对")
        if not isinstance(raw_chapters, dict) or not raw_chapters:
            raise ReadingPlanError("阅读计划没有章节状态")
        chapters: dict[int, str] = {}
        for raw_number, status in raw_chapters.items():
            try:
                number = int(raw_number)
            except (TypeError, ValueError) as exc:
                raise ReadingPlanError(f"阅读计划章节号不是数字：{raw_number!r}") from exc
            if number <= 0 or number in chapters:
                raise ReadingPlanError(f"阅读计划章节号无效或重复：{raw_number!r}")
            if status not in VALID_STATUSES:
                raise ReadingPlanError(f"阅读计划第 {number} 话状态未知：{status!r}")
            chapters[number] = status
        if not isinstance(raw_queue, list):
            raise ReadingPlanError("阅读计划队列必须是数组")
        queue: list[int] = []
        for raw_number in raw_queue:
            if not isinstance(raw_number, int) or isinstance(raw_number, bool) or raw_number in queue:
                raise ReadingPlanError("阅读计划队列章节号无效或重复")
            if raw_number not in chapters:
                raise ReadingPlanError(f"阅读计划队列含不在盘点里的第 {raw_number} 话")
            queue.append(raw_number)
        if active_target is not None and active_target not in queue:
            raise ReadingPlanError("阅读计划的活动目标不在待读队列里")
        return cls(
            schema_version=schema_version,
            device=device,
            event_title=event_title,
            captured_at=captured_at,
            chapters=chapters,
            queue=queue,
            active_target=active_target,
        )
