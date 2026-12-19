"""User-facing reading goals and the durable progress of one task.

The game must always be observed afresh before choosing a chapter.  A saved
task only carries the user's goal and confirmed counts; it is not a command
list and never proves that a chapter was read.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from pathlib import Path
from typing import Any, Literal

from .i18n import t

TASK_STATE_FILENAME = "reading_task.json"
TASK_SCHEMA_VERSION = 1
ChapterStatus = Literal["skip", "unread"]
StopReason = Literal[
    "goal_reached",
    "no_available_content",
    "user_stopped",
    "safety_limit",
    "target_not_confirmed",
]


class ReadingTaskError(ValueError):
    """A goal or a saved task is invalid and must not be guessed around."""


class GoalMode(StrEnum):
    ALL = "all"
    EVENTS = "events"
    CHAPTERS = "chapters"


@dataclass(frozen=True, slots=True)
class ReadingGoal:
    """What this run is trying to finish.

    ALL means "keep reading while there is something readable", not an
    eternal idle loop.  EVENTS and CHAPTERS need a positive count.
    """

    mode: GoalMode
    count: int = 0

    def __post_init__(self) -> None:
        if self.mode is GoalMode.ALL:
            if self.count != 0:
                raise ReadingTaskError(t("goal.err_all_no_count"))
            return
        if not isinstance(self.count, int) or isinstance(self.count, bool) or self.count <= 0:
            raise ReadingTaskError(t("goal.err_positive_count"))

    @property
    def label(self) -> str:
        if self.mode is GoalMode.ALL:
            return t("goal.label_all")
        if self.mode is GoalMode.EVENTS:
            return t("goal.label_events", count=self.count)
        return t("goal.label_chapters", count=self.count)

    def reached(self, *, completed_events: int, completed_chapters: int) -> bool:
        if self.mode is GoalMode.EVENTS:
            return completed_events >= self.count
        if self.mode is GoalMode.CHAPTERS:
            return completed_chapters >= self.count
        return False


@dataclass(frozen=True, slots=True)
class ChapterChoice:
    """One chapter chosen from the latest complete observation."""

    chapter: int
    expected_status: ChapterStatus
    continuous: bool


def choose_next_chapter(
    *,
    skip_chapters: Sequence[int],
    unread_chapters: Sequence[int],
    goal: ReadingGoal,
) -> ChapterChoice | None:
    """Apply the agreed priority to a freshly observed inventory.

    * smallest numbered SKIP first, never continuous;
    * otherwise the newest unread row already ordered by the caller from the
      top of the game list; continuous unless the goal counts chapters;
    * otherwise this event has nothing pending.
    """

    if skip_chapters:
        return ChapterChoice(min(skip_chapters), "skip", False)
    if unread_chapters:
        return ChapterChoice(
            unread_chapters[0],
            "unread",
            goal.mode is not GoalMode.CHAPTERS,
        )
    return None


@dataclass(slots=True)
class TaskProgress:
    """Counts that survived a previous confirmed observation.

    ``completed_chapters`` counts targets this program normally read to the
    end and re-observed as cleared.  An interrupted or game-SKIPped chapter
    is deliberately not counted.
    """

    schema_version: int
    device: str
    goal: ReadingGoal
    completed_events: int = 0
    completed_chapters: int = 0
    finished: bool = False
    stop_reason: str | None = None
    updated_at: str = ""

    @classmethod
    def new(cls, *, device: str, goal: ReadingGoal) -> TaskProgress:
        return cls(
            schema_version=TASK_SCHEMA_VERSION,
            device=device,
            goal=goal,
            updated_at=_now(),
        )

    @property
    def goal_reached(self) -> bool:
        return self.goal.reached(
            completed_events=self.completed_events,
            completed_chapters=self.completed_chapters,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "device": self.device,
            "goal": {"mode": str(self.goal.mode), "count": self.goal.count},
            "completed_events": self.completed_events,
            "completed_chapters": self.completed_chapters,
            "finished": self.finished,
            "stop_reason": self.stop_reason,
            "updated_at": self.updated_at,
        }

    def save(self, path: Path) -> None:
        self.updated_at = _now()
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(path.name + ".tmp")
        temporary.write_text(
            json.dumps(self.to_dict(), ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
            newline="\n",
        )
        temporary.replace(path)

    @classmethod
    def load(cls, path: Path) -> TaskProgress | None:
        if not path.exists():
            return None
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise ReadingTaskError(t("goal.err_read_failed", error=exc)) from exc
        return cls.from_dict(payload)

    @classmethod
    def from_dict(cls, payload: Any) -> TaskProgress:
        if not isinstance(payload, dict):
            raise ReadingTaskError(t("goal.err_top_object"))
        if payload.get("schema_version") != TASK_SCHEMA_VERSION:
            raise ReadingTaskError(t("goal.err_schema_version", version=repr(payload.get("schema_version"))))
        goal_payload = payload.get("goal")
        if not isinstance(goal_payload, dict):
            raise ReadingTaskError(t("goal.err_missing_goal"))
        try:
            mode = GoalMode(goal_payload["mode"])
            count = goal_payload["count"]
            goal = ReadingGoal(mode=mode, count=count)
        except (KeyError, TypeError, ValueError) as exc:
            raise ReadingTaskError(t("goal.err_invalid_goal", error=exc)) from exc

        device = payload.get("device")
        if not isinstance(device, str) or not device.strip():
            raise ReadingTaskError(t("goal.err_missing_device"))
        counters: dict[str, int] = {}
        for field in ("completed_events", "completed_chapters"):
            value = payload.get(field)
            if not isinstance(value, int) or isinstance(value, bool) or value < 0:
                raise ReadingTaskError(t("goal.err_non_negative_int", field=field))
            counters[field] = value
        finished = payload.get("finished")
        if not isinstance(finished, bool):
            raise ReadingTaskError(t("goal.err_finished_bool"))
        stop_reason = payload.get("stop_reason")
        if stop_reason is not None and not isinstance(stop_reason, str):
            raise ReadingTaskError(t("goal.err_stop_reason_fmt"))
        updated_at = payload.get("updated_at")
        if not isinstance(updated_at, str):
            raise ReadingTaskError(t("goal.err_updated_at_fmt"))
        return cls(
            schema_version=TASK_SCHEMA_VERSION,
            device=device,
            goal=goal,
            completed_events=counters["completed_events"],
            completed_chapters=counters["completed_chapters"],
            finished=finished,
            stop_reason=stop_reason,
            updated_at=updated_at,
        )


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")
