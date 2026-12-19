"""Unit tests for optional Bark push notifications (strictly offline/mocked)."""

from __future__ import annotations

import json
import urllib.error
from pathlib import Path
from uuid import uuid4

from shizuku_wizard.notify import (
    BARK_ENV_VAR,
    NOTIFY_CONFIG_FILENAME,
    BarkConfig,
    load_bark_config,
    notify_event_completed,
    notify_problem,
    notify_run_summary,
    send_bark_notification,
)
from shizuku_wizard.paths import Paths


def _scratch_dir() -> Path:
    d = Paths.discover().work / "test-runs" / f"notify-{uuid4().hex}"
    d.mkdir(parents=True, exist_ok=True)
    return d


def test_bark_config_builds_default_and_custom_urls() -> None:
    assert BarkConfig(endpoint="dummyKey123").push_url == "https://api.day.app/dummyKey123"
    assert BarkConfig(endpoint="https://bark.example.com/myKey/").push_url == "https://bark.example.com/myKey"


def test_load_bark_config_respects_priority_and_disabled_flag(monkeypatch) -> None:
    monkeypatch.delenv(BARK_ENV_VAR, raising=False)
    work = _scratch_dir()
    cfg_file = work / NOTIFY_CONFIG_FILENAME
    assert load_bark_config(work) is None

    cfg_file.write_text(json.dumps({"enabled": True, "bark_key": "fileKey"}), encoding="utf-8")
    loaded = load_bark_config(work)
    assert loaded is not None and loaded.endpoint == "fileKey"

    monkeypatch.setenv(BARK_ENV_VAR, "envKey")
    loaded_env = load_bark_config(work)
    assert loaded_env is not None and loaded_env.endpoint == "envKey"

    loaded_cli = load_bark_config(work, explicit_key="cliKey")
    assert loaded_cli is not None and loaded_cli.endpoint == "cliKey"

    monkeypatch.delenv(BARK_ENV_VAR, raising=False)
    cfg_file.write_text(json.dumps({"enabled": False, "bark_key": "fileKey"}), encoding="utf-8")
    assert load_bark_config(work) is None


def test_send_bark_notification_posts_expected_json(monkeypatch) -> None:
    captured: dict[str, object] = {}

    class FakeResp:
        status = 200

        def __enter__(self) -> FakeResp:
            return self

        def __exit__(self, *_args: object) -> None:
            pass

    def fake_urlopen(req, timeout=8.0):  # type: ignore[no-untyped-def]
        captured["url"] = req.full_url
        captured["method"] = req.get_method()
        captured["body"] = json.loads(req.data.decode("utf-8"))
        captured["timeout"] = timeout
        return FakeResp()

    monkeypatch.setattr("shizuku_wizard.notify.urllib.request.urlopen", fake_urlopen)
    ok, detail = send_bark_notification(
        BarkConfig(endpoint="dummyKey123"),
        title="测试标题",
        body="测试正文",
    )
    assert ok is True
    assert detail == "ok"
    assert captured["url"] == "https://api.day.app/dummyKey123"
    assert captured["method"] == "POST"
    assert captured["body"] == {
        "title": "测试标题",
        "body": "测试正文",
        "group": "shizuku-wizard",
        "level": "timeSensitive",
    }


def test_notify_problem_swallows_network_errors_cleanly(monkeypatch) -> None:
    monkeypatch.setattr("shizuku_wizard.notify.time.sleep", lambda _s: None)
    work = _scratch_dir()
    (work / NOTIFY_CONFIG_FILENAME).write_text(
        json.dumps({"enabled": True, "bark_key": "dummyKey123"}),
        encoding="utf-8",
    )

    def fail_urlopen(_req, timeout=12.0):  # type: ignore[no-untyped-def]
        raise urllib.error.URLError("offline")

    monkeypatch.setattr("shizuku_wizard.notify.urllib.request.urlopen", fail_urlopen)
    assert notify_problem(work, title="故障", body="断网测试") is False


def test_send_bark_notification_retries_after_transient_timeout(monkeypatch) -> None:
    monkeypatch.setattr("shizuku_wizard.notify.time.sleep", lambda _s: None)
    calls = {"n": 0}

    class FakeResp:
        status = 200

        def __enter__(self) -> FakeResp:
            return self

        def __exit__(self, *_args: object) -> None:
            pass

    def flaky_urlopen(_req, timeout=12.0):  # type: ignore[no-untyped-def]
        calls["n"] += 1
        if calls["n"] < 3:
            raise TimeoutError("The handshake operation timed out")
        return FakeResp()

    monkeypatch.setattr("shizuku_wizard.notify.urllib.request.urlopen", flaky_urlopen)
    ok, detail = send_bark_notification(
        BarkConfig(endpoint="dummyKey123"),
        title="测试重试",
        body="前两次超时，第三次成功",
    )
    assert ok is True
    assert detail == "ok"
    assert calls["n"] == 3


def test_event_completed_and_summary_notifications_hide_progress_in_all_mode(monkeypatch) -> None:
    sent: list[dict[str, str]] = []

    def fake_send(_cfg, *, title: str, body: str, level: str = "timeSensitive", timeout: float = 8.0):  # type: ignore[no-untyped-def]
        sent.append({"title": title, "body": body, "level": level})
        return True, "ok"

    monkeypatch.setattr("shizuku_wizard.notify.send_bark_notification", fake_send)
    work = _scratch_dir()
    (work / NOTIFY_CONFIG_FILENAME).write_text(
        json.dumps({"enabled": True, "bark_key": "dummyKey123"}),
        encoding="utf-8",
    )

    notify_event_completed(
        work,
        finished_event="活动A",
        next_event="活动B",
        goal_mode="chapters",
        goal_count=5,
        completed_events=1,
        completed_chapters=3,
    )
    notify_event_completed(
        work,
        finished_event="活动A",
        next_event="活动B",
        goal_mode="all",
        goal_count=0,
        completed_events=1,
        completed_chapters=3,
    )
    notify_run_summary(
        work,
        stop_reason="user_stopped",
        goal_label="读完 5 个章节",
        goal_mode="chapters",
        goal_count=5,
        completed_events=1,
        completed_chapters=3,
        partial_events=1,
        at_home=True,
        skipped_current_chapter=True,
    )

    assert "活动A" in sent[0]["body"]
    assert "活动B" in sent[0]["body"]
    assert "3/5 个章节" in sent[0]["body"]
    assert sent[0]["level"] == "active"

    # Infinite ('all') mode reports completed events count without a target denominator.
    assert "活动A" in sent[1]["body"]
    assert "活动B" in sent[1]["body"]
    assert "累计已完读：1 个活动" in sent[1]["body"]
    assert "当前完成进度" not in sent[1]["body"]

    # Manual stop summary includes outcome, progress, partial events, and SKIP cleanup note.
    assert "本次成果：完成 3 个章节，完整完成 1 个活动，不完整完成 1 个活动" in sent[2]["body"]
    assert "3/5 个章节（完整完成 1 个活动，不完整完成 1 个活动）" in sent[2]["body"]
    assert "已用 SKIP 结束当前章" in sent[2]["body"]


def test_chapters_goal_switches_to_next_event_and_notifies_bark(monkeypatch) -> None:
    from PIL import Image

    from shizuku_wizard.reading_plan import ReadingPlan
    from shizuku_wizard.reading_task import GoalMode, ReadingGoal, TaskProgress
    from shizuku_wizard.story_runner import Observation, ReadResult, StoryAutomation

    notified: list[dict[str, object]] = []

    def fake_notify_event(_work, **kwargs: object) -> bool:
        notified.append(kwargs)
        return True

    monkeypatch.setattr("shizuku_wizard.story_runner.notify_event_completed", fake_notify_event)
    blank = Image.new("RGB", (1920, 1080), "white")
    obs = Observation(image=blank, lines=[], path=Path("obs.png"))

    class FakeClient:
        serial = "fake:5555"

    auto = StoryAutomation(Paths.discover(), FakeClient(), ocr=object())  # type: ignore[arg-type]
    auto.goal = ReadingGoal(mode=GoalMode.CHAPTERS, count=3)
    auto.progress = TaskProgress.new(device="fake:5555", goal=auto.goal)

    plan_a = ReadingPlan.from_inventory(
        device="fake:5555",
        event_title="第一场活动",
        statuses={1: "skip", 2: "skip"},
        visual_order=[1, 2],
    )
    plan_b = ReadingPlan.from_inventory(
        device="fake:5555",
        event_title="第二场活动",
        statuses={1: "skip", 2: "skip"},
        visual_order=[1, 2],
    )
    auto._start_chosen_chapter = lambda _choice, _obs: ReadResult(  # type: ignore[method-assign]
        status="left_story", taps=10, elapsed=5.0, last_kind="other_button", screenshot=Path("r.png")
    )
    auto._confirm_chapter_without_rescan = lambda _choice: obs  # type: ignore[method-assign]
    auto.apply_unread_filter_and_enter = lambda: True  # type: ignore[method-assign]
    auto._scan_inventory = lambda: (plan_b, obs)  # type: ignore[method-assign]
    auto._return_home_normally = lambda: True  # type: ignore[method-assign]

    outcome = auto._run_goal(plan_a, obs)
    assert outcome.stop_reason == "goal_reached"
    assert outcome.completed_events == 1
    assert outcome.completed_chapters == 3
    assert outcome.partial_events == 1
    assert outcome.at_home is True
    assert len(notified) == 1
    assert notified[0]["finished_event"] == "第一场活动"
    assert notified[0]["next_event"] == "第二场活动"
    assert notified[0]["completed_chapters"] == 2
    assert notified[0]["goal_count"] == 3
