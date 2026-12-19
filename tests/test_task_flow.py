from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace

from PIL import Image

from shizuku_wizard.reading_plan import ReadingPlan
from shizuku_wizard.reading_task import (
    ChapterChoice,
    GoalMode,
    ReadingGoal,
    TaskProgress,
)
from shizuku_wizard.story_runner import (
    SKIP_CONFIRM_BUTTON,
    STORY_MENU_BUTTON,
    Observation,
    ReadResult,
    RunOutcome,
    StoryAutomation,
)


def _plan(
    statuses: dict[int, str], visual_order: list[int] | None = None, event_title: str = "Test Memories"
) -> ReadingPlan:
    return ReadingPlan.from_inventory(
        device="test-device",
        event_title=event_title,
        statuses=statuses,
        visual_order=visual_order or list(statuses),
    )


def _dummy_obs(label: str) -> Observation:
    return Observation(image=None, lines=[], path=Path(label))  # type: ignore[arg-type]


@dataclass
class EvidenceProbe(StoryAutomation):
    """Exercise the one-frame confirmation without a phone or OCR."""

    progress: TaskProgress
    events: list[tuple[str, dict]] = field(default_factory=list)
    frame_statuses: dict[int, str] = field(default_factory=dict)
    settled: bool = False

    def log(self, event: str, **data: object) -> None:
        self.events.append((event, data))

    def _settle_to_chapter_list(self) -> Observation:
        self.settled = True
        return _dummy_obs("settled")

    def _scan_inventory(self) -> tuple[ReadingPlan, Observation]:
        raise AssertionError("after-read confirmation must not rescan the event")

    def _statuses_in_frame(self, obs: Observation) -> dict[int, str]:
        return self.frame_statuses


def _evidence_probe() -> EvidenceProbe:
    return EvidenceProbe(
        progress=TaskProgress.new(device="test-device", goal=ReadingGoal(GoalMode.CHAPTERS, 1))
    )


def test_confirmation_uses_only_the_returned_frame_and_never_rescans() -> None:
    probe = _evidence_probe()
    probe.frame_statuses = {5: "skip", 4: "read", 3: "read"}
    obs = probe._confirm_chapter_without_rescan(ChapterChoice(4, "skip", False))
    assert obs is not None
    assert probe.settled is True
    assert probe.events[-1][0] == "chapter-confirmation-seen"
    assert probe.events[-1][1]["verification"] == "current_frame_only_no_scan"
    assert probe.events[-1][1]["observed_after_read"] == "read"


def test_pending_or_unseen_target_on_returned_frame_is_not_counted() -> None:
    for statuses in ({5: "skip", 4: "skip"}, {4: "unread"}, {5: "skip", 3: "read"}):
        probe = _evidence_probe()
        probe.frame_statuses = statuses
        assert probe._confirm_chapter_without_rescan(ChapterChoice(4, "skip", False)) is None


@dataclass
class GoalProbe(StoryAutomation):
    """Exercise one-inventory-per-entry queue processing without touching UI."""

    progress: TaskProgress
    entry_results: deque[bool] = field(default_factory=deque)
    next_event_plans: deque[tuple[ReadingPlan, Observation]] = field(default_factory=deque)
    started: list[ChapterChoice] = field(default_factory=list)
    conclusions: list[tuple[str, bool]] = field(default_factory=list)
    saved_events: list[str] = field(default_factory=list)
    scan_calls: int = 0
    confirm_result: bool = True

    def log(self, event: str, **data: object) -> None:
        self.saved_events.append(event)

    def _check_user_stop(self) -> None:
        return None

    def _safety_limit_reached(self) -> bool:
        return False

    def _save_task(self, event: str, **data: object) -> None:
        self.saved_events.append(event)

    def _start_chosen_chapter(self, choice: ChapterChoice, snapshot_obs: Observation) -> ReadResult:
        self.started.append(choice)
        return ReadResult("left_story", 12, 6.0, "other_button", Path("after.png"))

    def _confirm_chapter_without_rescan(self, choice: ChapterChoice) -> Observation | None:
        return _dummy_obs("after-read") if self.confirm_result else None

    def apply_unread_filter_and_enter(self) -> bool:
        return self.entry_results.popleft()

    def _scan_inventory(self) -> tuple[ReadingPlan, Observation]:
        self.scan_calls += 1
        return self.next_event_plans.popleft()

    def _conclude_at_list(self, reason: str, *, finished: bool) -> RunOutcome:
        self.conclusions.append((reason, finished))
        return RunOutcome(
            self.progress.completed_events,
            self.progress.completed_chapters,
            reason,
            at_home=True,
        )


def _goal_probe(
    goal: ReadingGoal,
    *,
    entries: list[bool] | None = None,
    next_plans: list[ReadingPlan] | None = None,
    confirm_result: bool = True,
) -> GoalProbe:
    return GoalProbe(
        progress=TaskProgress.new(device="test-device", goal=goal),
        entry_results=deque(entries or []),
        next_event_plans=deque((plan, _dummy_obs("bottom")) for plan in (next_plans or [])),
        confirm_result=confirm_result,
    )


def test_chapters_goal_reads_initial_inventory_in_order_without_any_rescan() -> None:
    goal = ReadingGoal(GoalMode.CHAPTERS, 3)
    probe = _goal_probe(goal)
    initial = _plan({20: "unread", 4: "skip", 5: "skip", 19: "skip"}, visual_order=[20, 19, 5, 4])
    outcome = probe._run_goal(initial, _dummy_obs("bottom"))
    assert outcome.stop_reason == "goal_reached"
    assert [(c.chapter, c.expected_status, c.continuous) for c in probe.started] == [
        (4, "skip", False),
        (5, "skip", False),
        (19, "skip", False),
    ]
    assert probe.progress.completed_chapters == 3
    assert probe.progress.completed_events == 0
    assert probe.scan_calls == 0
    assert initial.queue == [20]
    assert probe.conclusions == [("goal_reached", True)]


def test_chapters_goal_stops_at_n_even_when_initial_queue_still_has_targets() -> None:
    goal = ReadingGoal(GoalMode.CHAPTERS, 2)
    probe = _goal_probe(goal)
    initial = _plan({20: "unread", 19: "skip", 5: "skip", 4: "skip"})
    outcome = probe._run_goal(initial, _dummy_obs("bottom"))
    assert outcome.stop_reason == "goal_reached"
    assert probe.progress.completed_chapters == 2
    assert probe.progress.completed_events == 0
    assert [(c.chapter, c.continuous) for c in probe.started] == [(4, False), (5, False)]
    assert probe.scan_calls == 0


def test_one_initial_inventory_then_read_all_skips_and_move_to_next_event() -> None:
    goal = ReadingGoal(GoalMode.ALL)
    probe = _goal_probe(
        goal,
        entries=[True, False],
        next_plans=[_plan({30: "unread"})],
    )
    initial = _plan({19: "skip", 4: "skip", 5: "skip"})
    outcome = probe._run_goal(initial, _dummy_obs("bottom"))
    assert outcome.stop_reason == "no_available_content"
    assert [(c.chapter, c.continuous) for c in probe.started] == [
        (4, False),
        (5, False),
        (19, False),
        (30, True),
    ]
    assert probe.progress.completed_chapters == 4
    assert probe.progress.completed_events == 2
    assert probe.scan_calls == 1  # only for the newly entered second event
    assert probe.conclusions == [("no_available_content", True)]


def test_events_goal_counts_event_after_last_unread_continuous_read() -> None:
    goal = ReadingGoal(GoalMode.EVENTS, 1)
    probe = _goal_probe(goal, entries=[False])
    outcome = probe._run_goal(_plan({20: "unread"}), _dummy_obs("bottom"))
    assert outcome.stop_reason == "goal_reached"
    assert [(c.chapter, c.expected_status, c.continuous) for c in probe.started] == [(20, "unread", True)]
    assert probe.progress.completed_chapters == 1
    assert probe.progress.completed_events == 1
    assert probe.scan_calls == 0


def test_continuous_read_same_event_on_reentry_is_not_counted_twice() -> None:
    goal = ReadingGoal(GoalMode.EVENTS, 1)
    probe = _goal_probe(
        goal,
        entries=[True, False],
        next_plans=[_plan({21: "unread"})],
    )
    outcome = probe._run_goal(_plan({20: "unread"}), _dummy_obs("bottom"))
    assert outcome.stop_reason == "goal_reached"
    assert [(c.chapter, c.continuous) for c in probe.started] == [(20, True), (21, True)]
    assert probe.progress.completed_events == 1  # not two for the same title
    assert probe.progress.completed_chapters == 2
    assert probe.scan_calls == 1  # only after truly leaving and re-entering the event


def test_continuous_read_counts_previous_event_when_next_entry_has_other_title() -> None:
    goal = ReadingGoal(GoalMode.EVENTS, 1)
    probe = _goal_probe(
        goal,
        entries=[True],
        next_plans=[_plan({7: "unread"}, event_title="Another Event")],
    )
    outcome = probe._run_goal(_plan({20: "unread"}), _dummy_obs("bottom"))
    assert outcome.stop_reason == "goal_reached"
    assert probe.progress.completed_events == 1
    assert [(c.chapter, c.continuous) for c in probe.started] == [(20, True)]
    assert probe.scan_calls == 1
    assert len(probe.next_event_plans) == 0


def test_unconfirmed_target_does_not_increment_or_rescan() -> None:
    goal = ReadingGoal(GoalMode.CHAPTERS, 1)
    probe = _goal_probe(goal, confirm_result=False)
    outcome = probe._run_goal(_plan({4: "skip"}), _dummy_obs("bottom"))
    assert outcome.stop_reason == "target_not_confirmed"
    assert probe.progress.completed_chapters == 0
    assert probe.progress.completed_events == 0
    assert probe.scan_calls == 0


def test_chapters_goal_counts_completed_event_when_no_unread_or_skip_left() -> None:
    goal = ReadingGoal(GoalMode.CHAPTERS, 2)
    probe = _goal_probe(goal)
    initial = _plan({1: "skip", 2: "unread"}, visual_order=[2, 1])
    outcome = probe._run_goal(initial, _dummy_obs("bottom"))
    assert outcome.stop_reason == "goal_reached"
    assert probe.progress.completed_chapters == 2
    assert probe.progress.completed_events == 1
    assert outcome.partial_events == 0
    assert probe.scan_calls == 0


class _FakeClient:
    def __init__(self) -> None:
        self.taps: list[tuple[int, int]] = []

    def screenshot(self) -> Image.Image:
        return Image.new("RGB", (2388, 1080))

    def tap(self, x: int, y: int) -> None:
        self.taps.append((x, y))


@dataclass
class CleanupProbe(StoryAutomation):
    client: _FakeClient
    active_target_value: int = 4
    skip_calls: int = 0
    normal_home_calls: int = 0

    def __post_init__(self) -> None:
        self._in_user_cleanup = False
        self._user_stop_skip_used = False
        self._active_target = self.active_target_value
        self.progress = TaskProgress.new(device="test-device", goal=ReadingGoal(GoalMode.CHAPTERS, 1))

    def log(self, event: str, **data: object) -> None:
        return None

    def _return_home_normally(self) -> bool:
        self.normal_home_calls += 1
        return True

    def _skip_current_chapter(self, *, frame_kind: str = "story") -> None:
        self.skip_calls += 1
        self._user_stop_skip_used = True


def test_user_stop_in_story_is_the_only_cleanup_which_uses_game_skip(monkeypatch) -> None:
    import shizuku_wizard.story_runner as runner

    probe = CleanupProbe(client=_FakeClient())
    monkeypatch.setattr(runner, "classify_reading_frame", lambda _image: "story")
    skipped, at_home = probe._cleanup_after_user_stop()
    assert skipped is True
    assert at_home is True
    assert probe.skip_calls == 1
    assert probe.normal_home_calls == 1
    assert probe._in_user_cleanup is False


def test_user_stop_in_chapter_list_returns_normally_without_game_skip(monkeypatch) -> None:
    import shizuku_wizard.story_runner as runner

    probe = CleanupProbe(client=_FakeClient())
    monkeypatch.setattr(runner, "classify_reading_frame", lambda _image: "other_button")
    probe.observe = lambda _label: _kind_observation("chapter_list")  # type: ignore[method-assign]
    skipped, at_home = probe._cleanup_after_user_stop()
    assert skipped is False
    assert at_home is True
    assert probe.skip_calls == 0
    assert probe.normal_home_calls == 1


def _kind_observation(kind: str) -> SimpleNamespace:
    return SimpleNamespace(kind=kind, path=Path(f"{kind}.png"))


def test_confirm_user_stop_skip_taps_the_measured_button_and_accepts_return_to_list() -> None:
    client = _FakeClient()
    probe = CleanupProbe(client=client)
    probe._in_user_cleanup = True
    probe._active_target = 4
    probe.observe = lambda _label: _kind_observation("chapter_list")  # type: ignore[method-assign]
    probe._confirm_user_stop_skip()
    assert client.taps == [SKIP_CONFIRM_BUTTON]
    assert probe._user_stop_skip_used is True


def test_skip_current_chapter_taps_the_story_menu_before_using_its_skip_entry() -> None:
    client = _FakeClient()
    probe = CleanupProbe(client=client)
    probe._in_user_cleanup = True
    seen: list[str] = []
    probe._wait_kind = lambda wanted, label, timeout=12.0: (  # type: ignore[method-assign]
        _kind_observation("story_pause_menu")
    )
    probe._skip_from_pause_menu = lambda: seen.append("pause-menu-skip")  # type: ignore[method-assign]
    probe._skip_current_chapter = StoryAutomation._skip_current_chapter.__get__(  # type: ignore[method-assign]
        probe, CleanupProbe
    )
    probe._skip_current_chapter()
    assert client.taps == [STORY_MENU_BUTTON]
    assert seen == ["pause-menu-skip"]
