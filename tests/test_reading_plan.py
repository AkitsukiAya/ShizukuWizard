from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest

from shizuku_wizard.reading_plan import ReadingPlan, ReadingPlanError


def _plan() -> ReadingPlan:
    statuses = {6: "read", 5: "skip", 4: "unread", 3: "unread", 2: "skip", 1: "read"}
    visual_order = [6, 5, 4, 3, 2, 1]
    return ReadingPlan.from_inventory(
        device="test-device",
        event_title="Test Memories",
        statuses=statuses,
        visual_order=visual_order,
        now=datetime(2026, 12, 17, 23, 0, tzinfo=UTC),
    )


def test_inventory_queue_is_skip_ascending_then_unread_in_visual_order() -> None:
    plan = _plan()
    assert plan.read_chapters == [1, 6]
    assert plan.skip_chapters == [2, 5]
    assert plan.unread_chapters == [4, 3]
    assert plan.queue == [2, 5, 4, 3]
    assert plan.next_target == 2


def test_inventory_accepts_only_the_rows_the_game_currently_shows() -> None:
    # ShizukuWizard can expose only SKIP rows and the newest unread row. Do not require
    # a contiguous 1..20 list or treat hidden chapters as missing/read.
    plan = ReadingPlan.from_inventory(
        device="test-device",
        event_title="Test Memories",
        statuses={19: "skip", 12: "skip", 7: "skip", 20: "unread"},
        visual_order=[20, 19, 12, 7],
    )
    assert plan.chapters == {7: "skip", 12: "skip", 19: "skip", 20: "unread"}
    assert plan.queue == [7, 12, 19, 20]
    assert plan.read_chapters == []


def test_consume_removes_only_the_finished_target_and_updates_status() -> None:
    plan = _plan()
    plan.active_target = 2
    plan.consume(2)
    assert plan.chapters[2] == "read"
    assert plan.active_target is None
    assert plan.queue == [5, 4, 3]
    assert plan.read_chapters == [1, 2, 6]


def test_plan_roundtrips_through_local_json(work_tmp) -> None:
    path = work_tmp / "reading_plan.json"
    original = _plan()
    original.active_target = 2
    original.save(path)
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["chapters"]["2"] == "skip"
    assert saved["queue"] == [2, 5, 4, 3]
    loaded = ReadingPlan.load(path)
    assert loaded == original
    assert loaded is not None
    assert loaded.event_title == "Test Memories"


@pytest.mark.parametrize(
    "mutate",
    [
        lambda p: p.update(schema_version=99),
        lambda p: p.update(chapters={}),
        lambda p: p.update(chapters={"1": "mystery"}),
        lambda p: p.update(queue=[2, 2]),
        lambda p: p.update(queue=[999]),
        lambda p: p.update(active_target=999),
    ],
)
def test_bad_saved_plan_is_rejected_not_guessed(work_tmp, mutate) -> None:
    path = work_tmp / "reading_plan.json"
    payload = _plan().to_dict()
    mutate(payload)
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(ReadingPlanError):
        ReadingPlan.load(path)
