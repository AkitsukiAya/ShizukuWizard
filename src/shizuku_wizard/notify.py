"""Optional Bark push notifications for error / abnormal-stop alerts.

Uses only the Python standard library (``urllib.request``).  Secrets such as
the Bark key are read from the git-ignored ``work/notify.json`` file, the
``ShizukuWizard_STORY_AUTO_BARK_KEY`` environment variable, or an explicit CLI option,
never hard-coded in source files.
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .i18n import t

NOTIFY_CONFIG_FILENAME = "notify.json"
DEFAULT_BARK_BASE_URL = "https://api.day.app"
BARK_ENV_VAR = "SHIZUKU_WIZARD_BARK_KEY"


@dataclass(frozen=True, slots=True)
class BarkConfig:
    """Resolved Bark push endpoint (either a bare key or a full custom URL)."""

    endpoint: str
    group: str = "shizuku-wizard"
    enabled: bool = True

    @property
    def push_url(self) -> str:
        raw = self.endpoint.strip().rstrip("/")
        if raw.startswith(("http://", "https://")):
            return raw
        return f"{DEFAULT_BARK_BASE_URL}/{raw}"


def load_bark_config(work_dir: Path, *, explicit_key: str | None = None) -> BarkConfig | None:
    """Load Bark configuration with priority: CLI arg > env var > work/notify.json."""
    if explicit_key and explicit_key.strip():
        return BarkConfig(endpoint=explicit_key.strip())
    env_key = os.environ.get(BARK_ENV_VAR, "").strip()
    if env_key:
        return BarkConfig(endpoint=env_key)
    cfg_path = work_dir / NOTIFY_CONFIG_FILENAME
    if not cfg_path.is_file():
        return None
    try:
        data = json.loads(cfg_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    if data.get("enabled") is False:
        return None
    endpoint = str(data.get("bark_url") or data.get("bark_key") or "").strip()
    if not endpoint:
        return None
    group = str(data.get("group") or "shizuku-wizard").strip() or "shizuku-wizard"
    return BarkConfig(endpoint=endpoint, group=group, enabled=True)


def send_bark_notification(
    config: BarkConfig,
    *,
    title: str,
    body: str,
    level: str = "timeSensitive",
    timeout: float = 12.0,
    retries: int = 2,
    retry_delay: float = 2.0,
) -> tuple[bool, str]:
    """Send one Bark push notification via HTTPS POST JSON with transient retry.

    Never raises network exceptions: returns ``(ok, detail)`` so notification
    failures cannot mask the underlying automation result.
    """
    if not config.enabled or not config.endpoint.strip():
        return False, t("notify.bark_disabled")
    payload: dict[str, Any] = {
        "title": title[:120],
        "body": body[:600],
        "group": config.group,
        "level": level,
    }
    encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        config.push_url,
        data=encoded,
        headers={"Content-Type": "application/json; charset=utf-8"},
        method="POST",
    )
    attempts = max(1, int(retries) + 1)
    last_error = "unknown error"
    for attempt in range(attempts):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                status = getattr(resp, "status", 200)
                if 200 <= int(status) < 300:
                    return True, "ok"
                last_error = f"HTTP {status}"
        except (urllib.error.URLError, OSError, TimeoutError) as exc:
            last_error = str(exc)
        if attempt + 1 < attempts and retry_delay > 0:
            time.sleep(retry_delay)
    return False, last_error


def notify_problem(
    work_dir: Path,
    *,
    title: str,
    body: str,
    explicit_key: str | None = None,
) -> bool:
    """Best-effort Bark alert for errors or abnormal stops; never raises."""
    cfg = load_bark_config(work_dir, explicit_key=explicit_key)
    if cfg is None:
        return False
    ok, detail = send_bark_notification(cfg, title=title, body=body, level="timeSensitive")
    if ok:
        print(t("notify.alert_sent"), flush=True)
    else:
        print(t("notify.alert_failed", detail=detail), flush=True)
    return ok


def format_progress_line(
    *,
    goal_mode: str,
    goal_count: int,
    completed_events: int,
    completed_chapters: int,
    partial_events: int = 0,
) -> str | None:
    """Return a progress line tailored to each goal mode."""
    total_events = completed_events + partial_events
    if goal_mode == "events" and goal_count > 0:
        return t("notify.progress_events", events=total_events, count=goal_count)
    if goal_mode == "chapters" and goal_count > 0:
        return t(
            "notify.progress_chapters",
            chapters=completed_chapters,
            count=goal_count,
            events=total_events,
        )
    if goal_mode == "all":
        return t("notify.progress_all", events=total_events)
    return None


def format_battery_status(
    percent: int | None,
    temp_c: float | None,
    is_charging: bool | None = None,
) -> str | None:
    """Format battery percent & temperature for Bark/console display."""
    parts: list[str] = []
    if percent is not None:
        charge_tag = t("notify.battery_charging_tag") if is_charging else ""
        parts.append(t("notify.battery_percent", percent=percent, charge_tag=charge_tag))
    if temp_c is not None:
        parts.append(t("notify.battery_temp", temp=f"{temp_c:.1f}"))
    return " · ".join(parts) if parts else None


def notify_event_completed(
    work_dir: Path,
    *,
    finished_event: str,
    next_event: str | None,
    goal_mode: str,
    goal_count: int,
    completed_events: int,
    completed_chapters: int,
    partial_events: int = 0,
    completion_rate: str | None = None,
    battery_text: str | None = None,
    explicit_key: str | None = None,
) -> bool:
    """Send a Bark progress notification after completing an entire event."""
    cfg = load_bark_config(work_dir, explicit_key=explicit_key)
    if cfg is None:
        return False
    lines = [t("notify.event_done_finished", event=finished_event or t("notify.event_done_unknown"))]
    if next_event:
        lines.append(t("notify.event_done_next", next_event=next_event))
    else:
        lines.append(t("notify.event_done_next_none"))
    progress_line = format_progress_line(
        goal_mode=goal_mode,
        goal_count=goal_count,
        completed_events=completed_events,
        completed_chapters=completed_chapters,
        partial_events=partial_events,
    )
    if progress_line:
        lines.append(progress_line)
    if completion_rate:
        lines.append(t("notify.event_done_completion_rate", rate=completion_rate))
    if battery_text:
        lines.append(t("notify.event_done_device", battery=battery_text))
    ok, detail = send_bark_notification(
        cfg,
        title=t("notify.event_done_title", event=finished_event or t("notify.event_done_fallback")),
        body="\n".join(lines),
        level="active",
    )
    if ok:
        print(t("notify.event_done_sent"), flush=True)
    else:
        print(t("notify.event_done_failed", detail=detail), flush=True)
    return ok


def notify_run_summary(
    work_dir: Path,
    *,
    stop_reason: str,
    goal_label: str,
    goal_mode: str,
    goal_count: int,
    completed_events: int,
    completed_chapters: int,
    at_home: bool,
    skipped_current_chapter: bool = False,
    partial_events: int = 0,
    completion_rate: str | None = None,
    battery_text: str | None = None,
    slept_after_finish: bool = False,
    explicit_key: str | None = None,
) -> bool:
    """Send a Bark summary notification on normal completion, low battery, or manual stop."""
    cfg = load_bark_config(work_dir, explicit_key=explicit_key)
    if cfg is None:
        return False
    if stop_reason == "goal_reached":
        title = t("notify.run_title_goal_reached")
        level = "active"
    elif stop_reason == "no_available_content":
        title = t("notify.run_title_no_content")
        level = "active"
    elif stop_reason == "low_battery":
        title = t("notify.run_title_low_battery")
        level = "timeSensitive"
    elif stop_reason == "user_stopped":
        title = t("notify.run_title_user_stopped")
        level = "active" if at_home else "timeSensitive"
    elif stop_reason == "safety_limit":
        title = t("notify.run_title_safety_limit")
        level = "timeSensitive"
    else:
        title = t("notify.run_title_error")
        level = "timeSensitive"

    total_events = completed_events + partial_events
    if goal_mode == "chapters":
        summary_line = t(
            "notify.run_summary_chapters",
            chapters=completed_chapters,
            events=total_events,
        )
    else:
        summary_line = t("notify.run_summary_events", events=total_events)

    lines = [
        t("notify.run_goal_line", goal=goal_label),
        summary_line,
    ]
    if completion_rate:
        lines.append(t("notify.event_done_completion_rate", rate=completion_rate))
    if goal_mode != "all":
        progress_line = format_progress_line(
            goal_mode=goal_mode,
            goal_count=goal_count,
            completed_events=completed_events,
            completed_chapters=completed_chapters,
            partial_events=partial_events,
        )
        if progress_line:
            lines.append(progress_line)
    if battery_text:
        lines.append(t("notify.event_done_device", battery=battery_text))
    if stop_reason == "low_battery":
        sleep_suffix = t("notify.run_low_battery_sleep_suffix") if slept_after_finish else ""
        lines.append(t("notify.run_low_battery_line", sleep_suffix=sleep_suffix))
    elif stop_reason == "user_stopped":
        skip_text = t("notify.run_user_stop_skip_yes") if skipped_current_chapter else t("notify.run_user_stop_skip_no")
        home_text = t("notify.run_user_stop_home_yes") if at_home else t("notify.run_user_stop_home_no")
        lines.append(t("notify.run_user_stop_line", skip_text=skip_text, home_text=home_text))
    elif stop_reason == "target_not_confirmed":
        lines.append(t("notify.run_target_not_confirmed_line"))
    elif stop_reason == "safety_limit":
        lines.append(t("notify.run_safety_limit_line"))
    elif not at_home:
        lines.append(t("notify.run_not_home_line"))
    if slept_after_finish and stop_reason != "low_battery":
        lines.append(t("notify.run_sleep_line"))

    ok, detail = send_bark_notification(cfg, title=title, body="\n".join(lines), level=level)
    if ok:
        print(t("notify.run_sent"), flush=True)
    else:
        print(t("notify.run_failed", detail=detail), flush=True)
    return ok


def notify_start_gate_waiting(
    work_dir: Path,
    *,
    goal_label: str,
    explicit_key: str | None = None,
) -> bool:
    """Send a one-shot Bark reminder when the phone stays off-game at startup."""
    cfg = load_bark_config(work_dir, explicit_key=explicit_key)
    if cfg is None:
        return False
    ok, detail = send_bark_notification(
        cfg,
        title=t("notify.start_gate_wait_title"),
        body=t("notify.start_gate_wait_body", goal=goal_label),
        level="timeSensitive",
    )
    if ok:
        print(t("notify.start_gate_wait_sent"), flush=True)
    else:
        print(t("notify.start_gate_wait_failed", detail=detail), flush=True)
    return ok


def notify_reset_recovered(
    work_dir: Path,
    *,
    explicit_key: str | None = None,
) -> bool:
    """Send a quiet Bark note after automatic daily-reset/title-return recovery."""
    cfg = load_bark_config(work_dir, explicit_key=explicit_key)
    if cfg is None:
        return False
    ok, detail = send_bark_notification(
        cfg,
        title=t("notify.reset_recovered_title"),
        body=t("notify.reset_recovered_body"),
        level="passive",
    )
    if ok:
        print(t("notify.reset_recovered_sent"), flush=True)
    else:
        print(t("notify.reset_recovered_failed", detail=detail), flush=True)
    return ok
