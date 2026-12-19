from __future__ import annotations

import json

import pytest

from shizuku_wizard.reading_task import (
    GoalMode,
    ReadingGoal,
    ReadingTaskError,
    TaskProgress,
    choose_next_chapter,
)


def test_all_mode_means_until_nothing_is_readable_not_an_idle_infinite_loop() -> None:
    goal = ReadingGoal(GoalMode.ALL)
    assert goal.count == 0
    assert "一直读" in goal.label
    assert goal.reached(completed_events=99, completed_chapters=999) is False


@pytest.mark.parametrize(
    ("mode", "count"),
    [
        (GoalMode.EVENTS, 0),
        (GoalMode.EVENTS, -1),
        (GoalMode.CHAPTERS, 0),
        (GoalMode.EVENTS, True),
    ],
)
def test_count_goals_need_a_positive_non_bool_count(mode: GoalMode, count: int) -> None:
    with pytest.raises(ReadingTaskError):
        ReadingGoal(mode, count)


def test_count_goals_report_reaching_their_own_counter() -> None:
    events = ReadingGoal(GoalMode.EVENTS, 2)
    chapters = ReadingGoal(GoalMode.CHAPTERS, 3)
    assert events.reached(completed_events=1, completed_chapters=100) is False
    assert events.reached(completed_events=2, completed_chapters=0) is True
    assert chapters.reached(completed_events=100, completed_chapters=2) is False
    assert chapters.reached(completed_events=0, completed_chapters=3) is True


@pytest.mark.parametrize("mode", [GoalMode.ALL, GoalMode.EVENTS, GoalMode.CHAPTERS])
def test_smallest_skip_wins_and_is_never_continuous(mode: GoalMode) -> None:
    goal = ReadingGoal(mode) if mode is GoalMode.ALL else ReadingGoal(mode, 3)
    choice = choose_next_chapter(skip_chapters=[19, 4, 7], unread_chapters=[20, 18], goal=goal)
    assert choice is not None
    assert choice.chapter == 4
    assert choice.expected_status == "skip"
    assert choice.continuous is False


def test_only_unread_uses_visual_top_order_and_mode_dependent_continuous() -> None:
    events = ReadingGoal(GoalMode.EVENTS, 1)
    chapters = ReadingGoal(GoalMode.CHAPTERS, 1)
    assert choose_next_chapter(skip_chapters=[], unread_chapters=[20, 18], goal=events).continuous is True
    all_choice = choose_next_chapter(
        skip_chapters=[], unread_chapters=[20, 18], goal=ReadingGoal(GoalMode.ALL)
    )
    assert all_choice is not None
    assert all_choice.chapter == 20
    assert all_choice.continuous is True
    chapter_choice = choose_next_chapter(skip_chapters=[], unread_chapters=[20, 18], goal=chapters)
    assert chapter_choice is not None
    assert chapter_choice.chapter == 20
    assert chapter_choice.expected_status == "unread"
    assert chapter_choice.continuous is False


@pytest.mark.parametrize("mode", [GoalMode.ALL, GoalMode.EVENTS, GoalMode.CHAPTERS])
def test_no_skip_and_no_unread_means_the_event_has_nothing_pending(mode: GoalMode) -> None:
    goal = ReadingGoal(mode) if mode is GoalMode.ALL else ReadingGoal(mode, 1)
    assert choose_next_chapter(skip_chapters=[], unread_chapters=[], goal=goal) is None


def test_progress_roundtrips_atomically_and_keeps_goal_and_counts(work_tmp) -> None:
    path = work_tmp / "reading_task.json"
    progress = TaskProgress.new(device="test-device", goal=ReadingGoal(GoalMode.CHAPTERS, 3))
    progress.completed_events = 1
    progress.completed_chapters = 2
    progress.save(path)
    assert not path.with_name(path.name + ".tmp").exists()
    loaded = TaskProgress.load(path)
    assert loaded == progress
    assert loaded is not None
    assert loaded.goal_reached is False
    assert json.loads(path.read_text(encoding="utf-8"))["goal"] == {"mode": "chapters", "count": 3}


def test_missing_progress_is_not_a_saved_resume(work_tmp) -> None:
    assert TaskProgress.load(work_tmp / "absent.json") is None


@pytest.mark.parametrize(
    "mutate",
    [
        lambda p: p.update(schema_version=99),
        lambda p: p.update(goal={"mode": "forever", "count": 1}),
        lambda p: p.update(goal={"mode": "events", "count": 0}),
        lambda p: p.update(completed_events=-1),
        lambda p: p.update(completed_chapters="2"),
        lambda p: p.update(finished="no"),
    ],
)
def test_bad_saved_progress_is_rejected_not_guessed(work_tmp, mutate) -> None:
    path = work_tmp / "reading_task.json"
    payload = TaskProgress.new(device="test-device", goal=ReadingGoal(GoalMode.EVENTS, 1)).to_dict()
    mutate(payload)
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(ReadingTaskError):
        TaskProgress.load(path)
