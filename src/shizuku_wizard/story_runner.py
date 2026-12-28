"""Real-device story automation for any landscape Android phone or tablet.

Only normal screen reading (OCR + pixel/colour heuristics) and ordinary touch
injection via ADB are used.  Zero game image assets or resolution overrides are
needed.  Every unknown screen stops the run with local evidence instead of
guessing.
"""

from __future__ import annotations

import atexit
import difflib
import json
import os
import re
import shutil
import threading
import time
import unicodedata
from collections import Counter
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from PIL import Image, ImageFilter

from .device_io import AdbClient
from .display_guard import (
    READING_SCREEN_TIMEOUT_MS,
    DisplaySnapshot,
    apply_reading_brightness,
    format_timeout_label,
    restore_reading_brightness,
)
from .event_catalog import ContinuousDialogueTracker, EventCatalog, EventDisambiguator
from .i18n import t
from .notify import (
    format_battery_status,
    notify_event_completed,
    notify_reset_recovered,
    notify_start_gate_waiting,
)
from .ocr_runtime import OcrEngine, OcrLine, any_term, compact, find_line
from .paths import Paths
from .reading_plan import ReadingPlan
from .reading_task import (
    TASK_STATE_FILENAME,
    ChapterChoice,
    ReadingGoal,
    TaskProgress,
    choose_next_chapter,
)
from .screen_layout import (
    _flattened_pixels,
    back_button_pos,
    continuous_checkbox_region,
    event_list_scroll_to_top_swipe,
    filter_button_pos,
    find_corner_white_circle,
    home_story_pos,
    is_supported_landscape,
    list_nudge_swipe,
    list_scroll_down_swipe,
    list_scroll_up_swipe,
    main_event_story_pos,
    notice_close_button_pos,
    pause_menu_skip_pos,
    reward_banner_tap,
    safe_story_tap,
    skip_confirm_button_pos,
    story_menu_button_pos,
    ui_scale,
)

TARGET_SIZE = (2388, 1080)
SAFE_TAP = (1200, 520)
READ_INTERVAL = 0.50
# Pause tapping during non-story transitions (loading / cutscenes / group logo animations).
# Normal chapter endings produce ``other_button`` and exit immediately, so a generous
# 35s grace covers long dark cutscenes and slow Memories openings without slowing down ends.
TRANSITION_GRACE_SECONDS = 35.0
STUCK_SCREEN_TIMEOUT_SECONDS = 120.0
STUCK_EARLY_PROBE_SECONDS = 25.0
STUCK_FRAME_DIFF_THRESHOLD = 1.5
MAX_RETAINED_RUN_DIRS = 20
_RUN_DIR_NAME_RE = re.compile(r"^\d{8}-\d{6}(?:-\d+)?$")
DIALOGUE_MATCH_INTERVAL_SECONDS = 6.0
DIALOGUE_MATCH_FAST_INTERVAL_SECONDS = 1.5
MAX_LIST_SCAN_PAGES = 24
SKIP_ROW_MAX_DISTANCE = 90
PJSK_JP_PACKAGE = "com.sega.pjsekai"
STALE_OBSERVATION_SECONDS = 15.0
RESET_DIALOG_LOOP_THRESHOLD = 4
MAX_RESET_APP_RESTARTS = 2
READING_KINDS = {"story", "narration"}
START_ALLOWED_KINDS = {
    "home",
    "story_menu",
    "event_list",
    "chapter_list",
    "filter_dialog",
    "reward",
    "notice_dialog",
}
START_KIND_LABEL_KEYS = {
    "home": "runner.kind_home",
    "story_menu": "runner.kind_story_menu",
    "event_list": "runner.kind_event_list",
    "chapter_list": "runner.kind_chapter_list",
    "filter_dialog": "runner.kind_filter_dialog",
    "reward": "runner.kind_reward",
    "notice_dialog": "runner.kind_notice_dialog",
}
START_KIND_LABELS = {k: t(v) for k, v in START_KIND_LABEL_KEYS.items()}
LIST_SCROLL_DOWN = (1700, 760, 1700, 420, 900)
LIST_SCROLL_UP = (1700, 420, 1700, 760, 900)
LIVE_PREVIEW_FILENAME = "latest_preview.jpg"
LIVE_PREVIEW_META_FILENAME = "latest_preview.json"
LIVE_PREVIEW_MIN_INTERVAL_S = 1.2


def may_advance_reading(kind: str) -> bool:
    """Only stable story/narration frames permit another dialogue tap.

    Loading/unknown/other_button frames must never be tapped: they can mean
    the game has already left the story and is showing the chapter list.
    """

    return kind in READING_KINDS


# Coordinates were measured on the test phone's actual 2388x1080 screenshots.
HOME_STORY = (1590, 970)
MAIN_EVENT_STORY = (700, 400)
FILTER_BUTTON = (1895, 68)
CONTINUOUS_CHECKBOX = (982, 708)
BACK_BUTTON = (145, 55)
STORY_MENU_BUTTON = (2235, 63)
STORY_SKIP_BUTTON = (2105, 450)
SKIP_CONFIRM_BUTTON = (1372, 633)


class StoryAutomationError(RuntimeError):
    """The run stopped safely and needs a human to inspect the screen."""


class _UserStopRequested(Exception):
    """Internal control flow: only an explicit user stop raises this."""


class _DailyResetRecovered(Exception):
    """Internal control flow: daily reset/title return recovered to home; re-enter goal loop."""


class _ResumeReadingAfterLongTransition(Exception):
    """Internal control flow: long cutscene/loading ended back in story; resume reading."""


@dataclass(slots=True)
class Observation:
    image: Image.Image
    lines: list[OcrLine]
    path: Path
    captured_at: float = field(default_factory=time.monotonic)

    @property
    def joined(self) -> str:
        return compact(" ".join(line.text for line in self.lines))

    @property
    def kind(self) -> str:
        text = self.joined
        upper = text.upper()
        if any_term(
            self.lines,
            "メンテナンス",
            "アップデート",
            "最新バージョン",
            "ストアへ",
            "アプリを更新",
        ):
            return "maintenance_or_update"
        if any_term(
            self.lines,
            "日付が変わりました",
            "日付が変更されました",
            "日付が更新されました",
            "タイトルへ戻ります",
            "タイトルに戻ります",
            "タイトル画面に戻ります",
            "タイトル画面へ戻ります",
            "新しいデータが配信されました",
            "イベントが終了しました",
            "セッションの有効期限",
            "セッションが切れ",
        ):
            return "daily_reset_dialog"
        if any_term(
            self.lines,
            "通信エラー",
            "接続に失敗",
            "ネットワークエラー",
            "通信に失敗",
            "タイムアウト",
        ):
            return "network_error_dialog"
        if "TAPTOSTART" in upper or any_term(self.lines, "TAP TO START", "画面をタップ", "キャッシュクリア"):
            return "title_screen"
        if any_term(self.lines, "読了状況", "未読/スキップ", "バーチャルライブ参加状況"):
            return "filter_dialog"
        if any_term(self.lines, "追加データ", "ダウンロードします") and any_term(self.lines, "ダウンロード"):
            return "download_dialog"
        if any_term(self.lines, "データダウンロード", "ダウンロード中", "ダウンロードしています"):
            return "downloading"
        if any_term(self.lines, "ボイスデータ", "次のストーリーを連続で読む"):
            return "start_dialog"
        if any_term(self.lines, "報酬を獲得しました", "を受け取りました", "アイテムを獲得"):
            return "reward"
        header_lines = [line for line in self.lines if line.cy <= self.image.size[1] * 0.16]
        if any_term(header_lines, "お知らせ") and any_term(header_lines, "一覧", "不具合", "関連サイト"):
            return "notice_dialog"
        if any_term(
            self.lines,
            "ストーリーをスキップしますか",
            "ストーリーをスキップして",
            "一覧に戻りますか",
            "ー覧に戻りますか",
        ) and any_term(self.lines, "キャンセル"):
            return "skip_confirm"
        skip_menu_markers = sum(
            1
            for term in ("スキップ", "連続再生", "早送り", "しおり", "オート", "非表示", "ログ")
            if any_term(self.lines, term)
        )
        if skip_menu_markers >= 4:
            return "story_pause_menu"
        if any_term(self.lines, "開催順", "ストーリー完読率", "完読率"):
            return "event_list"
        if "RECOMMEND" in upper or any_term(self.lines, "メイン／イベント", "メインイベント"):
            return "story_menu"
        chapter_title = any(re.search(r"第\s*[0-9０-９]+\s*話", line.text) for line in self.lines)
        world_link_tab = any_term(self.lines, "イベントストーリ")
        world_link_body = any_term(
            self.lines, "サイドストーリ", "CHAPTER", "オープニング", "エンディング", "フィナーレ"
        )
        world_link_list = (world_link_tab and world_link_body) or (
            any_term(self.lines, "CHAPTER")
            and any_term(self.lines, "オープニング", "エンディング", "フィナーレ", "前編", "後編")
        )
        if any_term(self.lines, "全話読む") or chapter_title or world_link_list:
            return "chapter_list"
        if any_term(self.lines, "ガチャ", "メンバー", "ライブ", "マイセカイ") and "GACHA" in upper:
            return "home"
        if "NOWLOADING" in upper or "LOADING" in upper or any_term(self.lines, "ロード中", "読み込み中"):
            return "loading"
        return "unknown"


_COMPLETION_RATE_RE = re.compile(r"(\d{1,3}(?:\.\d+)?)\s*[%％]")


def extract_story_completion_rate(obs: Observation) -> str | None:
    """Extract the top-bar ``ストーリー完読率`` percentage (e.g. ``'48%'``) from an event list frame."""
    w, h = obs.image.size
    header_lines = [line for line in obs.lines if line.cy <= h * 0.16]
    if not header_lines:
        return None

    def _parse_pct(text: str) -> str | None:
        m = _COMPLETION_RATE_RE.search(text)
        if not m:
            return None
        try:
            val = float(m.group(1))
        except ValueError:
            return None
        if 0.0 <= val <= 100.0:
            return f"{m.group(1)}%"
        return None

    label = find_line(header_lines, "完読率", "ストーリー完読", "読了率")
    if label is not None:
        direct = _parse_pct(label.text)
        if direct is not None:
            return direct
        max_dx = max(float(label.w), w * 0.08)
        candidates: list[tuple[float, str]] = []
        for line in header_lines:
            if line is label or line.cy < label.y:
                continue
            dx = abs(line.cx - label.cx)
            if dx > max_dx:
                continue
            pct = _parse_pct(line.text)
            if pct is not None:
                dy = max(0.0, line.cy - label.cy)
                candidates.append((dx + dy, pct))
        if candidates:
            candidates.sort(key=lambda item: item[0])
            return candidates[0][1]

    # Fallback: standalone percentage inside the top-center completion-rate badge region.
    for line in header_lines:
        if w * 0.44 <= line.cx <= w * 0.64 and line.cy <= h * 0.14:
            pct = _parse_pct(line.text)
            if pct is not None:
                return pct
    return None


@dataclass(slots=True)
class ReadResult:
    status: str
    taps: int
    elapsed: float
    last_kind: str
    screenshot: Path
    last_chapter: int | None = None


@dataclass(slots=True)
class RunOutcome:
    """What the run can honestly report after its final cleanup attempt."""

    completed_events: int
    completed_chapters: int
    stop_reason: str
    at_home: bool
    skipped_current_chapter: bool = False
    partial_events: int = 0
    completion_rate: str | None = None
    battery_text: str | None = None
    slept_after_finish: bool = False


@dataclass(frozen=True, slots=True)
class LockedDependency:
    """Single-run in-memory record for a condition-locked story/event (never persisted)."""

    event_title: str
    raw_condition: str
    prerequisite_title: str
    prerequisite_chapter: int | None
    is_story_dependency: bool


LOCKED_CARD_LUMA_THRESHOLD = 195.0

_UNIT_CANONICAL_NAMES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("Leo/need", ("leoneed", "レオニード", "レオニ")),
    ("MORE MORE JUMP!", ("moremorejump", "moremore", "モモジャン", "モアモアジャンプ")),
    ("Vivid BAD SQUAD", ("vividbadsquad", "vividbad", "ビビバス", "ビビッドバッドスクワッド")),
    ("ワンダーランズ×ショウタイム", ("ワンダーランズショウタイム", "ワンダーランズ", "ショウタイム", "ワンダショ", "wonderlandsxshowtime")),
    ("25時、ナイトコードで。", ("25時ナイトコードで", "ナイトコード", "ニーゴ", "25じナイトコードで", "25時")),
    ("VIRTUAL SINGER", ("virtualsinger", "バーチャルシンガー")),
)

_CONDITION_BUBBLE_TERMS: tuple[str, ...] = (
    "を読む",
    "をクリア",
    "解放条件",
    "未解放",
    "解放されていません",
    "メインストーリー第",
    "ユニットランク",
    "キャラクターランク",
)


def _norm_event_key(text: str) -> str:
    s = unicodedata.normalize("NFKC", text or "").lower()
    return re.sub(r"[\s\u3000・、。!！?？「」『』()（）\[\]【】×xX/\-—_~〜]+", "", s)


def _canonical_unit_name(text: str) -> str | None:
    key = _norm_event_key(text)
    if not key:
        return None
    for canonical, aliases in _UNIT_CANONICAL_NAMES:
        if _norm_event_key(canonical) in key or any(alias in key for alias in aliases):
            return canonical
    return None


def is_condition_bubble_line(text: str) -> bool:
    """Return True if an OCR line is an unlock-condition tooltip rather than a chapter header."""
    cleaned = compact(text)
    if not cleaned:
        return False
    return any(term in cleaned for term in _CONDITION_BUBBLE_TERMS)


def parse_unlock_dependency(
    bubble_text: str,
    *,
    catalog: EventCatalog | None = None,
) -> tuple[str, int | None, bool]:
    """Parse an unlock-condition tooltip into ``(prerequisite_title, chapter_no, is_story_dep)``."""
    raw = unicodedata.normalize("NFKC", bubble_text or "").strip()
    if not raw:
        return "", None, False

    ch_match = re.search(r"第\s*(\d+)\s*話", raw)
    ch_no = int(ch_match.group(1)) if ch_match else None

    non_story_terms = ("ランク", "ライブ", "楽曲", "エリア会話", "をクリア")
    has_read_verb = any(term in raw for term in ("を読む", "読了", "ストーリー"))
    if any(term in raw for term in non_story_terms) and "を読む" not in raw:
        return "", None, False

    # 1) Unit main story dependency: "<Unit>のメインストーリー第N話を読む"
    m_main = re.search(r"(.+?)のメインストーリー", raw)
    if m_main:
        prefix = m_main.group(1).strip()
        unit = _canonical_unit_name(prefix) or prefix
        return unit, ch_no, True

    # 2) Quoted event/story title: "「Title」...を読む"
    m_quoted = re.search(r"[「『]([^」』]+)[」』]", raw)
    if m_quoted and has_read_verb:
        quoted = m_quoted.group(1).strip()
        resolved = catalog.resolve_title(logo_hint=quoted) if catalog is not None else None
        return resolved or _canonical_unit_name(quoted) or quoted, ch_no, True

    # 3) Unquoted event/story dependency: "<Title>の(イベント)ストーリー...を読む" or "<Title>第N話を読む"
    m_story = re.search(r"(.+?)(?:のイベントストーリー|のストーリー|第\s*\d+\s*話)\s*(?:を)?読む", raw)
    if m_story:
        prefix = re.sub(r"^(?:イベント|ストーリー)\s*", "", m_story.group(1).strip())
        unit = _canonical_unit_name(prefix)
        if unit:
            return unit, ch_no, True
        resolved = catalog.resolve_title(logo_hint=prefix) if catalog is not None else None
        return resolved or prefix, ch_no, True

    if "を読む" in raw:
        unit = _canonical_unit_name(raw) or ""
        return unit, ch_no, True
    return "", None, False


def _is_locked_chapter_card(obs: Observation, chapter_line: OcrLine) -> bool:
    """Detect the dark-gray translucent overlay of a condition-locked chapter card.

    Normal unlocked cards have a bright white surface (mean luma ~247); locked
    cards are dimmed gray (mean luma ~123) with a white padlock icon.
    """
    if not is_supported_landscape(obs.image.size):
        return False
    width, height = obs.image.size
    scale = ui_scale(obs.image.size)
    x1 = min(width - 1, max(0, int(round(chapter_line.x + 210 * scale))))
    x2 = min(width, max(x1 + 1, int(round(chapter_line.x + 290 * scale))))
    y1 = max(0, int(round(chapter_line.y - 12 * scale)))
    y2 = min(height, max(y1 + 1, int(round(chapter_line.y + 68 * scale))))
    region = obs.image.convert("L").crop((x1, y1, x2, y2))
    pixels = _flattened_pixels(region)
    if not pixels:
        return False
    mean_luma = sum(pixels) / len(pixels)
    return mean_luma < LOCKED_CARD_LUMA_THRESHOLD


def _frame_fingerprint(image: Image.Image) -> bytes:
    """Compact 64x36 grayscale fingerprint for fast stuck-screen detection."""
    return image.convert("L").resize((64, 36), Image.Resampling.BILINEAR).tobytes()


def _left_column_fingerprint(image: Image.Image) -> bytes:
    """Compact grayscale fingerprint of only the left event carousel (x: 0..36%)."""
    w, h = image.size
    crop = image.crop((0, 0, max(1, int(round(w * 0.36))), h))
    return crop.convert("L").resize((32, 36), Image.Resampling.BILINEAR).tobytes()


def prune_old_run_dirs(runs_root: Path, *, keep_recent: int = MAX_RETAINED_RUN_DIRS) -> int:
    """Remove oldest timestamped ``work/runs/YYYYMMDD-HHMMSS`` directories beyond ``keep_recent``."""
    if keep_recent <= 0 or not runs_root.is_dir():
        return 0
    run_dirs = [
        p for p in runs_root.iterdir() if p.is_dir() and _RUN_DIR_NAME_RE.fullmatch(p.name)
    ]
    if len(run_dirs) <= keep_recent:
        return 0
    run_dirs.sort(key=lambda p: (p.stat().st_mtime, p.name), reverse=True)
    removed = 0
    for old_dir in run_dirs[keep_recent:]:
        try:
            shutil.rmtree(old_dir, ignore_errors=True)
            removed += 1
        except OSError:
            pass
    return removed


def _fingerprint_mad(a: bytes, b: bytes) -> float:
    """Mean absolute pixel difference (0..255) between two equal-length fingerprints."""
    if not a or len(a) != len(b):
        return 255.0
    return sum(abs(x - y) for x, y in zip(a, b, strict=False)) / len(a)


def classify_reading_frame(image: Image.Image) -> str:
    """Fast local pixel check (no OCR): story ellipsis / loading / other.

    Works across any supported landscape resolution using height-scaled corner
    white-circle detection and proportional pixel ratios.
    """
    if not is_supported_landscape(image.size):
        return "unsupported"
    width, height = image.size
    gray = image.convert("L")
    circle = find_corner_white_circle(gray, corner="top_right")
    if circle is not None:
        _center, light_ratio, dark_ratio = circle
        if light_ratio > 0.63 and 0.045 <= dark_ratio <= 0.150:
            return "story"
        if light_ratio > 0.47 and dark_ratio > 0.175:
            return "other_button"
    # Some opening passages are full-width narration in a dark letterbox:
    # no top-right ellipsis exists, but a tap in the safe centre advances the
    # text (confirmed on the real chapter 1 opening). Keep this conservative:
    # nearly all-black top/bottom bars plus a genuinely bright picture band.
    top = gray.crop(
        (int(width * 0.02), int(height * 0.02), int(width * 0.96), int(height * 0.14))
    ).histogram()
    bottom = gray.crop((int(width * 0.02), int(height * 0.79), int(width * 0.96), height)).histogram()
    middle = gray.crop(
        (int(width * 0.04), int(height * 0.24), int(width * 0.76), int(height * 0.65))
    ).histogram()
    top_dark = sum(top[:35]) / max(1, sum(top))
    bottom_dark = sum(bottom[:35]) / max(1, sum(bottom))
    middle_bright = sum(middle[51:]) / max(1, sum(middle))
    if top_dark >= 0.97 and bottom_dark >= 0.90 and middle_bright >= 0.20:
        return "narration"
    # The animated loading ring may be dark or on a bright white/pastel
    # background; in both cases there is no crisp three-dot bright button.
    if circle is None or circle[1] < 0.47:
        return "loading"
    return "unknown"


def checkbox_ticked(image: Image.Image, lines: list[OcrLine] | None = None) -> bool:
    """Detect the pink check mark in the continuous-reading checkbox on any resolution."""
    if not is_supported_landscape(image.size):
        raise StoryAutomationError(t("runner.err_unsupported_size", size=image.size))
    _center, box = continuous_checkbox_region(image.size, lines)
    region = image.convert("RGB").crop(box)
    pixels = _flattened_pixels(region)
    if not pixels:
        return False
    pink = sum(1 for r, g, b in pixels if r > 200 and g < 180 and b < 220 and r - g > 30)
    return (pink / len(pixels)) > 0.055


def desired_continuous_for_chapter(*, has_skip: bool, no_continuous: bool) -> bool:
    """Choose continuous reading for the normal rule or the explicit test mode.

    Normal mode keeps the user-specified rule: SKIP chapters are read one by
    one, red-badge chapters continue reading. Test mode only changes the
    red-badge branch so one chapter can be completed and stopped at the list.
    """
    return not has_skip and not no_continuous


def find_download_confirm_button(lines: list[OcrLine]) -> OcrLine | None:
    """Find the 'ダウンロード' confirm button without hitting body text lines."""
    exact = [line for line in lines if compact(line.text) == "ダウンロード"]
    if exact:
        return max(exact, key=lambda line: line.cy)
    fallback = [
        line
        for line in lines
        if "ダウンロード" in compact(line.text)
        and not any(word in compact(line.text) for word in ("します", "サイズ", "推奨"))
        and line.cy >= 600
    ]
    if fallback:
        return max(fallback, key=lambda line: line.cy)
    return None


def chapter_number_from_text(text: str) -> int | None:
    """Return the integer N from an OCR line such as 第20話 or 第１２話."""
    match = re.search(r"第\s*([0-9０-９]+)\s*話", text)
    if match is None:
        return None
    normalized = unicodedata.normalize("NFKC", match.group(1))
    return int(normalized)


def skip_chapters_in_frame(
    lines: list[OcrLine],
    *,
    scale: float = 1.0,
    chapter_lines: list[tuple[int, OcrLine]] | None = None,
) -> tuple[dict[int, OcrLine], list[OcrLine]]:
    """Map each visible SKIP chip to its chapter row; return unmapped chips separately.

    The game puts the SKIP chip in the thumbnail at the top of a chapter's row.
    Its centre is about ``35 * scale`` px above the OCR line centre for 第N話;
    matching by the nearest chapter title on the same frame is stable across
    resolutions and scrolling.
    """
    max_distance = SKIP_ROW_MAX_DISTANCE * scale
    chapters = (
        list(chapter_lines)
        if chapter_lines is not None
        else [(number, line) for line in lines if (number := chapter_number_from_text(line.text)) is not None]
    )
    matched: dict[int, OcrLine] = {}
    unmatched: list[OcrLine] = []
    for line in lines:
        if compact(line.text).upper() != "SKIP":
            continue
        candidates = [
            (abs(line.cy - chapter_line.cy), number, chapter_line) for number, chapter_line in chapters
        ]
        if not candidates:
            unmatched.append(line)
            continue
        distance, number, _chapter_line = min(candidates, key=lambda item: item[0])
        if distance > max_distance:
            unmatched.append(line)
            continue
        matched.setdefault(number, line)
    return matched, unmatched


def event_title_from_lines(lines: list[OcrLine], *, scale: float = 1.0) -> str:
    """Read the repeated chapter-list artwork title under chapter labels.

    The OCR line for e.g. 第19話 sits just above the longer event title
    (which ends with the same chapter number). Strip that number and take the
    most frequent reading across the visible rows. It is only a local identity
    key for our own plan; no game data is changed by it.
    """
    chapter_lines = [
        (number, line) for line in lines if (number := chapter_number_from_text(line.text)) is not None
    ]
    votes: list[str] = []
    for number, chapter_line in chapter_lines:
        candidates = []
        for line in lines:
            if line is chapter_line or chapter_number_from_text(line.text) is not None:
                continue
            delta_y = line.cy - chapter_line.cy
            if abs(line.x - chapter_line.x) <= 50 * scale and 10 * scale <= delta_y <= 70 * scale:
                candidates.append((abs(delta_y - 34 * scale), line))
        if not candidates:
            continue
        title = unicodedata.normalize("NFKC", compact(min(candidates, key=lambda item: item[0])[1].text))
        suffix = str(number)
        if title.endswith(suffix):
            title = title[: -len(suffix)]
        title = title.rstrip("0123456789 ")
        if len(title) >= 4:
            votes.append(title)
    if not votes:
        return ""
    return Counter(votes).most_common(1)[0][0]


def event_logo_from_chapter_list_lines(lines: list[OcrLine], size: tuple[int, int]) -> str:
    """Extract the left-side artwork logo text from ``chapter_list`` (helpful for World Link)."""
    width, height = size
    candidates = [
        line
        for line in lines
        if line.cx < width * 0.48
        and height * 0.30 <= line.cy <= height * 0.90
        and len(compact(line.text)) >= 2
        and not any(
            term in compact(line.text).upper()
            for term in ("書き下ろし楽曲", "WORLDLINK", "KEYSTORY", "キーストーリー")
        )
    ]
    if not candidates:
        return ""
    candidates.sort(key=lambda ln: (ln.cy, ln.x))
    return " ".join(ln.text.strip() for ln in candidates[:4]).strip()


def event_title_from_event_list_lines(lines: list[OcrLine], size: tuple[int, int]) -> str:
    """Extract the highlighted event's big logo title from the ``event_list`` screen.

    On ``event_list``, the selected event displays a large logo in the lower-centre
    area (``x ≈ 0.36..0.78``, ``y ≈ 0.42..0.92``). Reading it before pressing 決定
    gives normal story events (whose chapters each have distinct subtitles) a real
    event title instead of accidentally picking one chapter's subtitle.
    """
    width, height = size
    ignored = {"決定", "キーストーリー", "ユニット", "すべて", "開催順", "i", "I", "×"}
    picked: list[OcrLine] = []
    for line in lines:
        if line.score < 0.60:
            continue
        if not (width * 0.36 <= line.cx <= width * 0.78 and height * 0.42 <= line.cy <= height * 0.92):
            continue
        text = line.text.strip()
        if not text or len(compact(text)) < 2 or compact(text) in ignored:
            continue
        picked.append(line)
    if not picked:
        return ""
    picked.sort(key=lambda item: (item.cy, item.cx))
    return " ".join(item.text.strip() for item in picked).strip()


def _chapter_subtitle_pairs(lines: list[OcrLine], *, scale: float = 1.0) -> dict[int, str]:
    """Return ``{chapter_number: normalized_subtitle}`` for visible rows on a chapter list."""
    chapter_lines = [
        (number, line) for line in lines if (number := chapter_number_from_text(line.text)) is not None
    ]
    pairs: dict[int, str] = {}
    for number, chapter_line in chapter_lines:
        candidates = []
        for line in lines:
            if line is chapter_line or chapter_number_from_text(line.text) is not None:
                continue
            delta_y = line.cy - chapter_line.cy
            if abs(line.x - chapter_line.x) <= 50 * scale and 10 * scale <= delta_y <= 70 * scale:
                candidates.append((abs(delta_y - 34 * scale), line))
        if not candidates:
            continue
        title = unicodedata.normalize("NFKC", compact(min(candidates, key=lambda item: item[0])[1].text))
        suffix = str(number)
        if title.endswith(suffix):
            title = title[: -len(suffix)]
        title = title.rstrip("0123456789 ")
        if len(title) >= 4:
            pairs[number] = title
    return pairs


class StoryAutomation:
    """Drive the game's own menu/story UI using OCR plus normal ADB input."""

    def __init__(
        self,
        layout: Paths,
        client: AdbClient,
        *,
        ocr: OcrEngine | None = None,
        max_taps_per_read: int = 0,
        max_minutes: float = 0.0,
        stop_file: Path | None = None,
        manual_stop: threading.Event | None = None,
        task_path: Path | None = None,
        bark_key: str | None = None,
        dim_screen: bool = False,
        manage_timeout: bool = True,
        min_battery_percent: int = 15,
        sleep_on_complete: bool = False,
    ) -> None:
        self.layout = layout
        self.client = client
        self.ocr = ocr or OcrEngine(layout)
        self.max_taps_per_read = max_taps_per_read
        self.max_minutes = max_minutes
        self.stop_file = stop_file
        self.manual_stop = manual_stop if manual_stop is not None else threading.Event()
        self.bark_key = bark_key
        self.dim_screen = dim_screen
        self._manage_timeout = manage_timeout
        self.min_battery_percent = max(0, int(min_battery_percent))
        self.sleep_on_complete = bool(sleep_on_complete)
        self._saved_brightness: DisplaySnapshot | None = None
        self._saved_timeout_ms: int | None = None
        self._display_restore_lock = threading.Lock()
        self.started = time.monotonic()
        runs_root = layout.work / "runs"
        runs_root.mkdir(parents=True, exist_ok=True)
        prune_old_run_dirs(runs_root, keep_recent=MAX_RETAINED_RUN_DIRS)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        candidate_dir = runs_root / stamp
        if candidate_dir.exists():
            suffix = os.getpid()
            candidate_dir = runs_root / f"{stamp}-{suffix}"
            idx = 2
            while candidate_dir.exists():
                candidate_dir = runs_root / f"{stamp}-{idx}"
                idx += 1
        self.run_dir = candidate_dir
        self.run_dir.mkdir(parents=True, exist_ok=True)
        self._frame_no = 0
        self.log_path = self.run_dir / "actions.jsonl"
        self.task_path = task_path or (layout.work / TASK_STATE_FILENAME)
        self.goal: ReadingGoal | None = None
        self.progress: TaskProgress | None = None
        self._stop_notice_logged = False
        self._in_user_cleanup = False
        self._user_stop_skip_used = False
        self._active_target: int | None = None
        self.plan: ReadingPlan | None = None
        self._screen_size: tuple[int, int] = TARGET_SIZE
        self._network_error_retries = 0
        self._touched_events: set[str] = set()
        self._completed_event_titles: set[str] = set()
        self._pending_event_title: str = ""
        self._ambiguous_event_candidates: list[str] = []
        self._deferred_locked_events: dict[str, LockedDependency] = {}
        self._read_progress_since_defer: bool = False
        self._event_catalog: EventCatalog | None = None
        self._preview_lock = threading.Lock()
        self._last_preview_ts = 0.0
        self._last_completion_rate: str | None = None
        raw_dev_id = os.environ.get("SHIZUKU_WIZARD_DEVICE_ID", "").strip()
        self._preview_device_tag = re.sub(r"[^A-Za-z0-9_.-]+", "_", raw_dev_id).strip("_") if raw_dev_id else ""

    # ---------- observation / logging ----------
    def log(self, event: str, **data: Any) -> None:
        record = {"time": time.strftime("%H:%M:%S"), "event": event, **data}
        with self.log_path.open("a", encoding="utf-8", newline="\n") as fh:
            fh.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")
        print(f"[{record['time']}] {event} {data if data else ''}".rstrip(), flush=True)

    def _save(self, image: Image.Image, label: str) -> Path:
        self._frame_no += 1
        safe = "".join(ch if ch.isalnum() or ch in "-_" else "-" for ch in label)[:60] or "frame"
        path = self.run_dir / f"{self._frame_no:04d}-{safe}.png"
        image.save(path)
        return path

    def _update_live_preview(self, image: Image.Image, kind: str, *, force: bool = False) -> None:
        """Atomically overwrite a single lightweight JPEG preview for live GUI display."""
        layout = getattr(self, "layout", None)
        if layout is None:
            return
        now = time.monotonic()
        lock = getattr(self, "_preview_lock", None)
        if lock is None:
            return
        with lock:
            if not force and (now - self._last_preview_ts) < LIVE_PREVIEW_MIN_INTERVAL_S:
                return
            self._last_preview_ts = now
            try:
                work_dir = layout.work
                work_dir.mkdir(parents=True, exist_ok=True)
                preview = image.convert("RGB")
                max_w = 960
                if preview.width > max_w:
                    ratio = max_w / preview.width
                    preview = preview.resize(
                        (max_w, max(1, int(round(preview.height * ratio)))),
                        Image.Resampling.BILINEAR,
                    )
                tag = str(getattr(self, "_preview_device_tag", "") or "")
                img_name = f"latest_preview_{tag}.jpg" if tag else LIVE_PREVIEW_FILENAME
                meta_name = f"latest_preview_{tag}.json" if tag else LIVE_PREVIEW_META_FILENAME
                img_path = work_dir / img_name
                img_tmp = work_dir / f"{img_name}.tmp"
                preview.save(img_tmp, format="JPEG", quality=82)
                os.replace(img_tmp, img_path)

                meta_path = work_dir / meta_name
                meta_tmp = work_dir / f"{meta_name}.tmp"
                meta = {
                    "kind": kind,
                    "width": image.size[0],
                    "height": image.size[1],
                    "ts": time.time(),
                }
                meta_tmp.write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
                os.replace(meta_tmp, meta_path)
            except Exception:  # noqa: BLE001 - preview must never interrupt automation
                pass

    def _current_foreground_package(self) -> str | None:
        fn = getattr(self.client, "current_foreground_package", None)
        if not callable(fn):
            return None
        try:
            pkg = fn()
        except Exception:  # noqa: BLE001 - best-effort diagnostic guard
            return None
        return str(pkg).strip() if pkg else None

    def _get_event_catalog(self) -> EventCatalog | None:
        """Return the EventCatalog immediately using local cache + background async refresh."""
        catalog = getattr(self, "_event_catalog", None)
        if catalog is not None:
            return catalog
        layout = getattr(self, "layout", None)
        if layout is None:
            return None
        catalog = EventCatalog.load_or_fetch(layout.work, async_refresh=True)
        self._event_catalog = catalog
        return catalog

    def _ensure_fresh_observation(
        self,
        obs: Observation,
        label: str,
        *,
        max_age: float = STALE_OBSERVATION_SECONDS,
    ) -> Observation:
        """Re-capture the screen if ``obs`` is older than ``max_age`` so taps never hit stale coords."""
        age = time.monotonic() - getattr(obs, "captured_at", time.monotonic())
        if age <= max_age:
            return obs
        self.log("stale-observation-refresh", label=label, age_seconds=round(age, 1), frame=obs.path.name)
        return self.observe(label)

    def observe(self, label: str) -> Observation:
        image = self.client.screenshot()
        if not is_supported_landscape(image.size):
            self._update_live_preview(image, "unknown", force=True)
            path = self._save(image, "unexpected-size")
            fg_pkg = self._current_foreground_package()
            if fg_pkg and fg_pkg != PJSK_JP_PACKAGE:
                self.log("foreground-left-game", package=fg_pkg, size=image.size, frame=path.name)
                raise StoryAutomationError(
                    t("runner.err_left_game_unexpected_size", package=fg_pkg, size=image.size, path=path)
                )
            raise StoryAutomationError(t("runner.err_unexpected_size", size=image.size, path=path))
        self._screen_size = image.size
        lines = self.ocr.recognize(image)
        path = self._save(image, label)
        obs = Observation(image=image, lines=lines, path=path)
        if obs.kind == "event_list":
            rate = extract_story_completion_rate(obs)
            if rate is not None and rate != self._last_completion_rate:
                self._last_completion_rate = rate
                self.log("story-completion-rate", rate=rate)
        self._update_live_preview(image, obs.kind, force=True)
        return obs

    def _user_stop_requested(self) -> bool:
        if self._in_user_cleanup:
            return False
        requested = self.manual_stop.is_set()
        if not requested and self.stop_file is not None:
            try:
                requested = self.stop_file.exists()
            except OSError:
                requested = False
        if requested and not self._stop_notice_logged:
            self._stop_notice_logged = True
            self.log("user-stop-requested")
        return requested

    def _check_user_stop(self) -> None:
        """Abort ordinary work; the top-level handler decides how to clean up."""

        if self._user_stop_requested():
            raise _UserStopRequested

    def _safety_limit_reached(self) -> bool:
        """Automatic safety caps are never treated as an explicit user stop."""

        return self.max_minutes > 0 and time.monotonic() - self.started >= self.max_minutes * 60

    def _save_task(self, event: str, **data: Any) -> None:
        if self.progress is None:
            raise StoryAutomationError(t("runner.err_no_progress"))
        try:
            self.progress.save(self.task_path)
        except OSError as exc:
            raise StoryAutomationError(t("runner.err_save_progress", error=exc)) from exc
        self.log(
            event,
            goal_mode=str(self.progress.goal.mode),
            goal_count=self.progress.goal.count,
            completed_events=self.progress.completed_events,
            completed_chapters=self.progress.completed_chapters,
            stop_reason=self.progress.stop_reason,
            **data,
        )

    @staticmethod
    def _tap_line(client: AdbClient, line: OcrLine) -> None:
        client.tap(line.cx, line.cy)

    def _wait_kind(self, wanted: set[str], label: str, timeout: float = 12.0) -> Observation:
        deadline = time.monotonic() + timeout
        obs = self.observe(label)
        while obs.kind not in wanted:
            self._check_user_stop()
            if obs.kind == "maintenance_or_update":
                raise StoryAutomationError(t("runner.err_maintenance", path=obs.path))
            if obs.kind == "network_error_dialog":
                self._handle_network_error(obs)
                deadline = time.monotonic() + timeout
                obs = self.observe(f"{label}-after-net-retry")
                continue
            if not self._in_user_cleanup and obs.kind in {"daily_reset_dialog", "title_screen"}:
                self._recover_from_reset_to_home(obs)
                if "home" in wanted:
                    return self.observe(f"{label}-recovered-home")
                raise _DailyResetRecovered
            if not self._in_user_cleanup and obs.kind == "download_dialog":
                self._accept_download_dialog(obs)
                deadline = time.monotonic() + timeout
                obs = self.observe(f"{label}-after-download")
                continue
            if not self._in_user_cleanup and obs.kind == "downloading":
                self.log("downloading-wait", label=label, frame=obs.path.name)
                time.sleep(1.5)
                deadline = time.monotonic() + timeout
                obs = self.observe(f"{label}-downloading")
                continue
            if not self._in_user_cleanup and obs.kind == "notice_dialog":
                self._dismiss_notice_dialog(obs)
                deadline = time.monotonic() + timeout
                obs = self.observe(f"{label}-after-notice")
                continue
            if time.monotonic() >= deadline:
                raise StoryAutomationError(
                    t("runner.err_wait_timeout", wanted=sorted(wanted), kind=obs.kind, path=obs.path)
                )
            time.sleep(0.45)
            obs = self.observe(f"{label}-wait")
        self._network_error_retries = 0
        return obs

    def _preflight_device_check(self) -> None:
        """Read-only startup check for screen power state."""
        awake_fn = getattr(self.client, "is_screen_awake", None)
        if callable(awake_fn):
            awake = awake_fn()
            if awake is False:
                print(t("runner.preflight_asleep"), flush=True)
                self.log("preflight-screen-asleep")

    def _handle_network_error(self, obs: Observation) -> None:
        """Retry transient network error dialogs up to 3 consecutive times."""
        self._check_user_stop()
        self._network_error_retries += 1
        self.log(
            "network-error-seen",
            attempt=self._network_error_retries,
            frame=obs.path.name,
        )
        if self._network_error_retries > 3:
            raise StoryAutomationError(t("runner.err_network_retries", path=obs.path))
        retry_btn = find_line(obs.lines, "リトライ", "再試行", "OK", "ＯＫ", pick_bottom=True)
        if retry_btn is None:
            raise StoryAutomationError(t("runner.err_network_no_btn", path=obs.path))
        self.client.tap(retry_btn.cx, retry_btn.cy)
        self.log(
            "network-error-retry-tap", attempt=self._network_error_retries, x=retry_btn.cx, y=retry_btn.cy
        )
        time.sleep(3.0)

    def _wait_for_landscape_after_restart(self, *, timeout: float = 25.0) -> None:
        """Wait for Android to rotate back to landscape after cold-restarting the game."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self._check_user_stop()
            try:
                img = self.client.screenshot()
                if is_supported_landscape(img.size):
                    return
            except Exception:  # noqa: BLE001 - transient during app cold boot
                pass
            time.sleep(1.5)

    def _recover_from_reset_to_home(self, obs: Observation, *, timeout: float = 240.0) -> Observation:
        """Recover from a date-change/title-return popup back to the game home screen.

        Triggered strictly by detected popups (never by wall-clock time).
        If the game gets stuck in a client-side session-expired loop where tapping
        OK repeatedly returns the exact same dialog, automatically force-stop and
        relaunch the game so it can obtain a fresh session token cleanly.
        """
        self.log("reset-recovery-start", kind=obs.kind, frame=obs.path.name)
        started_at = time.monotonic()
        hard_deadline = started_at + max(timeout * 2.0, 480.0)
        deadline = started_at + timeout

        def _extend_deadline(extra: float = 90.0) -> None:
            nonlocal deadline
            deadline = min(hard_deadline, max(deadline, time.monotonic() + extra))

        current = obs
        unknown_streak = 0
        reset_dialog_taps = 0
        app_restarts = 0
        tapped_title = obs.kind == "title_screen"
        while time.monotonic() < deadline:
            self._check_user_stop()
            if self._safety_limit_reached():
                raise StoryAutomationError(t("runner.err_reset_time_limit"))
            if current.kind == "home":
                self._network_error_retries = 0
                self.log("reset-recovery-reached-home", frame=current.path.name)
                layout = getattr(self, "layout", None)
                if layout is not None:
                    notify_reset_recovered(layout.work, explicit_key=getattr(self, "bark_key", None))
                return current
            if current.kind == "maintenance_or_update":
                raise StoryAutomationError(t("runner.err_maintenance_relogin", path=current.path))
            if current.kind == "network_error_dialog":
                unknown_streak = 0
                self._handle_network_error(current)
                _extend_deadline(90.0)
                current = self.observe("reset-recovery-after-net")
                continue
            if current.kind == "download_dialog":
                unknown_streak = 0
                self._accept_download_dialog(current)
                _extend_deadline(120.0)
                current = self.observe("reset-recovery-after-dl")
                continue
            if current.kind in {"downloading", "loading"}:
                unknown_streak = 0
                time.sleep(1.5)
                current = self.observe("reset-recovery-downloading")
                continue
            if current.kind == "daily_reset_dialog":
                unknown_streak = 0
                reset_dialog_taps += 1
                restart_fn = getattr(self.client, "restart_app", None)
                if (
                    reset_dialog_taps >= RESET_DIALOG_LOOP_THRESHOLD
                    and app_restarts < MAX_RESET_APP_RESTARTS
                    and callable(restart_fn)
                ):
                    app_restarts += 1
                    self.log(
                        "reset-app-restart",
                        reason="session_expired_loop",
                        package=PJSK_JP_PACKAGE,
                        attempt=app_restarts,
                        dialog_taps=reset_dialog_taps,
                    )
                    restarted = bool(restart_fn(PJSK_JP_PACKAGE))
                    self.log(
                        "reset-app-restart-result",
                        ok=restarted,
                        package=PJSK_JP_PACKAGE,
                        attempt=app_restarts,
                    )
                    reset_dialog_taps = 0
                    unknown_streak = 0
                    tapped_title = False
                    _extend_deadline(max(timeout, 240.0))
                    time.sleep(4.0)
                    self._wait_for_landscape_after_restart()
                    current = self.observe("reset-recovery-after-restart")
                    continue
                btn = find_line(
                    current.lines,
                    "OK",
                    "ＯＫ",
                    "0K",
                    "タイトルへ",
                    "タイトルに戻る",
                    "タイトルへ戻る",
                    "確認",
                    "はい",
                    "決定",
                    "閉じる",
                    pick_bottom=True,
                )
                if btn is not None:
                    tx, ty = btn.cx, btn.cy
                else:
                    w, h = current.image.size
                    tx, ty = int(round(w * 0.50)), int(round(h * 0.68))
                self.client.tap(tx, ty)
                self.log("reset-dialog-confirm-tap", x=tx, y=ty)
                time.sleep(2.0)
                current = self.observe("reset-recovery-after-confirm")
                continue
            if current.kind == "title_screen":
                unknown_streak = 0
                tapped_title = True
                start_lbl = find_line(current.lines, "TAP TO START", "TAPTOSTART")
                tx, ty = (start_lbl.cx, start_lbl.cy) if start_lbl is not None else safe_story_tap(current.image.size)
                self.client.tap(tx, ty)
                self.log("reset-title-tap", x=tx, y=ty)
                _extend_deadline(120.0)
                time.sleep(3.0)
                current = self.observe("reset-recovery-after-title")
                continue
            if current.kind == "reward":
                unknown_streak = 0
                self._dismiss_reward(current)
                _extend_deadline(90.0)
                current = self.observe("reset-recovery-after-reward")
                continue
            if current.kind == "notice_dialog":
                unknown_streak = 0
                self._dismiss_notice_dialog(current)
                _extend_deadline(90.0)
                current = self.observe("reset-recovery-after-notice")
                continue
            # Dismiss common post-login notices / daily login bonuses safely.
            close_btn = find_line(
                current.lines, "閉じる", "OK", "ＯＫ", "受け取る", "次へ", "スキップ", pick_bottom=True
            )
            if close_btn is not None:
                unknown_streak = 0
                self.client.tap(close_btn.cx, close_btn.cy)
                self.log("reset-login-overlay-tap", text=close_btn.text, x=close_btn.cx, y=close_btn.cy)
                _extend_deadline(90.0)
                time.sleep(1.5)
                current = self.observe("reset-recovery-after-overlay")
                continue
            unknown_streak += 1
            if tapped_title and unknown_streak >= 3:
                # Tap blank lower area to dismiss tap-anywhere login bonus / daily stamp screens.
                tx, ty = reward_banner_tap(current.image.size)
                self.client.tap(tx, ty)
                self.log("reset-login-blank-tap", x=tx, y=ty, frame=current.path.name)
                unknown_streak = 0
                time.sleep(1.5)
            else:
                time.sleep(1.5)
            current = self.observe("reset-recovery-wait")
        raise StoryAutomationError(t("runner.err_reset_timeout", timeout=int(timeout), path=current.path))

    def _accept_download_dialog(self, obs: Observation, *, wait_timeout: float = 180.0) -> None:
        """Accept ShizukuWizard's additional-data download prompt and wait for download completion."""
        self._check_user_stop()
        confirm = find_download_confirm_button(obs.lines)
        if confirm is None:
            raise StoryAutomationError(t("runner.err_download_no_btn", path=obs.path))
        self.log("download-dialog-seen", frame=obs.path.name, x=confirm.cx, y=confirm.cy)
        self.client.tap(confirm.cx, confirm.cy)
        self.log("download-dialog-accepted", x=confirm.cx, y=confirm.cy)
        time.sleep(1.5)

        deadline = time.monotonic() + wait_timeout
        retried_confirm = False
        accepted_at = time.monotonic()
        while time.monotonic() < deadline:
            self._check_user_stop()
            if self._safety_limit_reached():
                raise StoryAutomationError(t("runner.err_download_time_limit"))
            if classify_reading_frame(self.client.screenshot()) in READING_KINDS:
                self.log("download-finished-in-story")
                return
            next_obs = self.observe("after-download-tap")
            if next_obs.kind == "download_dialog":
                if not retried_confirm and time.monotonic() - accepted_at >= 2.0:
                    retry_btn = find_download_confirm_button(next_obs.lines)
                    if retry_btn is not None:
                        retried_confirm = True
                        self.log("download-dialog-retry-tap", x=retry_btn.cx, y=retry_btn.cy)
                        self.client.tap(retry_btn.cx, retry_btn.cy)
                        accepted_at = time.monotonic()
                time.sleep(1.2)
                continue
            if next_obs.kind in {"downloading", "unknown"}:
                self.log("download-in-progress", kind=next_obs.kind, frame=next_obs.path.name)
                time.sleep(1.5)
                continue
            self.log("download-finished", next_kind=next_obs.kind, frame=next_obs.path.name)
            return
        raise StoryAutomationError(t("runner.err_download_timeout", timeout=int(wait_timeout)))

    # ---------- navigation ----------
    def ensure_event_list(self) -> Observation:
        """Reach the main-event carousel from the known normal screens."""
        story_hits = 0
        quiet_unknown = 0
        for _ in range(80):
            self._check_user_stop()
            if self._safety_limit_reached():
                raise StoryAutomationError(t("runner.err_time_limit"))
            obs = self.observe("navigate")
            self.log("navigate-state", kind=obs.kind, frame=obs.path.name)
            if obs.kind == "event_list":
                self._network_error_retries = 0
                return obs
            if obs.kind == "maintenance_or_update":
                raise StoryAutomationError(t("runner.err_maintenance", path=obs.path))
            if obs.kind == "network_error_dialog":
                story_hits = 0
                quiet_unknown = 0
                self._handle_network_error(obs)
                continue
            if obs.kind in {"daily_reset_dialog", "title_screen"}:
                story_hits = 0
                quiet_unknown = 0
                self._recover_from_reset_to_home(obs)
                continue
            if obs.kind == "download_dialog":
                story_hits = 0
                quiet_unknown = 0
                self._accept_download_dialog(obs)
                continue
            if obs.kind == "downloading":
                story_hits = 0
                quiet_unknown = 0
                self.log("navigate-downloading-wait", frame=obs.path.name)
                time.sleep(1.5)
                continue
            if obs.kind == "filter_dialog":
                story_hits = 0
                quiet_unknown = 0
                self._close_filter_dialog(obs)
                continue
            if obs.kind == "notice_dialog":
                story_hits = 0
                quiet_unknown = 0
                self._dismiss_notice_dialog(obs)
                continue
            if obs.kind == "start_dialog":
                raise StoryAutomationError(t("runner.err_unexpected_start_dialog", path=obs.path))
            if obs.kind == "story_menu":
                story_hits = 0
                quiet_unknown = 0
                self._check_user_stop()
                self.client.tap(*main_event_story_pos(obs.image.size, obs.lines))
                time.sleep(1.5)
                continue
            if obs.kind == "home":
                story_hits = 0
                quiet_unknown = 0
                self._check_user_stop()
                self.client.tap(*home_story_pos(obs.image.size, obs.lines))
                time.sleep(1.5)
                continue
            if obs.kind in {"chapter_list", "reward"}:
                story_hits = 0
                quiet_unknown = 0
                # From chapter list: back arrow returns to the event carousel.
                if obs.kind == "chapter_list":
                    self._check_user_stop()
                    self.client.tap(*back_button_pos(obs.image))
                    time.sleep(1.2)
                else:
                    self._dismiss_reward(obs)
                continue
            if obs.kind == "unknown":
                # Only check the pixel story classifier when OCR did not recognize
                # a known menu, and require two consecutive hits so a single fade-in
                # transition frame between screens is not misread as an active story.
                frame_kind = classify_reading_frame(obs.image)
                if frame_kind in READING_KINDS:
                    story_hits += 1
                    if story_hits >= 2:
                        raise StoryAutomationError(t("runner.err_nav_in_story"))
                    self.log("navigate-possible-story-recheck", frame=frame_kind)
                    time.sleep(0.8)
                    continue
                story_hits = 0
                quiet_unknown += 1
                if quiet_unknown >= 10:
                    raise StoryAutomationError(t("runner.err_unknown_screen", kind=obs.kind, path=obs.path))
                self.log("navigate-unknown-wait", attempt=quiet_unknown, frame=obs.path.name)
                time.sleep(0.9)
                continue
            raise StoryAutomationError(t("runner.err_unknown_screen", kind=obs.kind, path=obs.path))
        raise StoryAutomationError(t("runner.err_nav_too_many_steps"))

    def _close_filter_dialog(self, obs: Observation) -> None:
        self._check_user_stop()
        line = find_line(obs.lines, "キャンセル", "決定")
        if line is None:
            raise StoryAutomationError(t("runner.err_filter_no_btn", path=obs.path))
        self.client.tap(line.cx, line.cy)
        time.sleep(1.0)

    def _dismiss_notice_dialog(self, obs: Observation) -> None:
        """Close the in-game お知らせ notice modal via its top-right '×' button."""
        self.log("notice-dialog-seen", frame=obs.path.name)
        for attempt in range(1, 4):
            self._check_user_stop()
            tx, ty = notice_close_button_pos(obs.image.size, obs.lines)
            self.log("notice-dialog-close-tap", attempt=attempt, x=tx, y=ty)
            self.client.tap(tx, ty)
            time.sleep(1.0)
            obs = self.observe("after-notice-close")
            if obs.kind != "notice_dialog":
                return
        raise StoryAutomationError(t("runner.err_notice_stuck", path=obs.path))

    def _dismiss_reward(self, obs: Observation) -> Observation:
        """Dismiss known reward overlays conservatively; check again before each tap."""
        self.log("reward-seen", frame=obs.path.name)
        for _ in range(10):
            self._check_user_stop()
            line = find_line(obs.lines, "OK", "ＯＫ")
            if line is not None:
                self._tap_line(self.client, line)
            else:
                # The reward banner is touch-dismissed in its blank lower area.
                self.client.tap(*reward_banner_tap(obs.image.size))
            time.sleep(0.9)
            obs = self.observe("after-reward-tap")
            if obs.kind != "reward":
                return obs
        raise StoryAutomationError(t("runner.err_reward_stuck", path=obs.path))

    def _unit_sidebar_label(self, obs: Observation) -> OcrLine | None:
        """Find the left-side ``ユニット`` sidebar label on the event carousel, if present."""
        width, _height = obs.image.size
        candidates = [
            line
            for line in obs.lines
            if line.cx < width * 0.25 and ("ユニット" in compact(line.text) or "ユニッ" in compact(line.text))
        ]
        if not candidates:
            return None
        return min(candidates, key=lambda line: line.x)

    @staticmethod
    def _unit_sidebar_is_all(obs: Observation, unit_line: OcrLine) -> bool:
        """Return True if the text directly below ``ユニット`` reads ``すべて``."""
        scale = ui_scale(obs.image.size)
        for line in obs.lines:
            if line is unit_line:
                continue
            dx = abs(line.cx - unit_line.cx)
            dy = line.cy - unit_line.cy
            if dx <= 120 * scale and 10 * scale <= dy <= 100 * scale:
                text = compact(line.text)
                if "すべて" in text or "すべ" in text:
                    return True
        return False

    def _ensure_unit_filter_all(self, obs: Observation) -> Observation:
        """Ensure the left-side ``ユニット`` filter on ``event_list`` is set to ``すべて``."""
        unit_line = self._unit_sidebar_label(obs)
        if unit_line is None:
            return obs
        if self._unit_sidebar_is_all(obs, unit_line):
            self.log("unit-filter-already-all", frame=obs.path.name)
            return obs

        width, _height = obs.image.size
        scale = ui_scale(obs.image.size)
        # Tap the '>' chevron right above the ユニット label on the left sidebar tab.
        arrow_x = unit_line.cx
        arrow_y = max(10, int(round(unit_line.cy - 45 * scale)))
        for attempt in range(1, 3):
            self._check_user_stop()
            self.log("unit-sidebar-open", attempt=attempt, x=arrow_x, y=arrow_y)
            self.client.tap(arrow_x, arrow_y)
            time.sleep(0.8)
            drawer_obs = self.observe("unit-sidebar-opened")
            all_candidates = [
                line
                for line in drawer_obs.lines
                if line.cx < width * 0.45 and ("すべて" in compact(line.text) or "すべ" in compact(line.text))
            ]
            if not all_candidates:
                continue
            # Pick the topmost 「すべて」 option in the opened unit sidebar.
            top_all = min(all_candidates, key=lambda line: line.cy)
            self._check_user_stop()
            self.log("unit-filter-select-all", attempt=attempt, x=top_all.cx, y=top_all.cy)
            self.client.tap(top_all.cx, top_all.cy)
            time.sleep(1.0)
            after_obs = self.observe("unit-filter-after-select")
            after_unit = self._unit_sidebar_label(after_obs)
            if after_unit is not None and self._unit_sidebar_is_all(after_obs, after_unit):
                self.log("unit-filter-reset-confirmed", frame=after_obs.path.name)
                return after_obs
            obs = after_obs
        raise StoryAutomationError(t("runner.err_unit_filter_reset", path=obs.path))

    @staticmethod
    def _has_event_card_above_selected(obs: Observation) -> bool:
        """Return True if another event card is visible above the currently selected event."""
        width, height = obs.image.size
        x1, y1 = int(width * 0.13), int(height * 0.16)
        x2, y2 = int(width * 0.27), int(height * 0.36)
        # 1) OCR text inside the slot directly above the selected card means an event banner sits there.
        for line in obs.lines:
            if x1 <= line.cx <= x2 and y1 <= line.cy <= y2 and compact(line.text):
                return True
        # 2) Fallback pixel contrast check for banner artwork without OCR text.
        gray = obs.image.convert("L").crop((x1, y1, x2, y2))
        vals = _flattened_pixels(gray)
        if not vals:
            return False
        mean = sum(vals) / len(vals)
        variance = sum((v - mean) * (v - mean) for v in vals) / len(vals)
        std = variance**0.5
        edges = _flattened_pixels(gray.filter(ImageFilter.FIND_EDGES))
        edge_mean = (sum(edges) / len(edges)) if edges else 0.0
        return std >= 33.0 and edge_mean >= 18.0

    def _ensure_top_event_selected(self, obs: Observation) -> Observation:
        """Scroll the left event carousel back to the very first (topmost) event if not already there."""
        if not self._has_event_card_above_selected(obs):
            self.log("event-list-already-at-top", frame=obs.path.name)
            return obs
        swipe = event_list_scroll_to_top_swipe(obs.image.size)
        for step in range(1, 13):
            self._check_user_stop()
            self.log("event-list-scroll-to-top", step=step)
            self.client.swipe(*swipe)
            time.sleep(0.65)
            obs = self._wait_kind({"event_list"}, "event-list-scroll-top")
            if not self._has_event_card_above_selected(obs):
                self.log("event-list-scrolled-to-top", steps=step, frame=obs.path.name)
                return obs
        return obs

    @staticmethod
    def _selected_event_ongoing_line(obs: Observation) -> OcrLine | None:
        """Return the ``開催中`` OCR badge if the currently highlighted left event card is ongoing."""
        width, height = obs.image.size
        for line in obs.lines:
            if line.cx > width * 0.35:
                continue
            if not (height * 0.46 <= line.cy <= height * 0.65):
                continue
            if "開催中" in compact(line.text):
                return line
        return None

    def _is_deferred_locked_title(self, title: str) -> bool:
        """Exact normalized match against in-run deferred titles (tolerating only <=3 edge OCR noise chars)."""
        key = _norm_event_key(title)
        deferred = getattr(self, "_deferred_locked_events", None)
        if not key or not deferred:
            return False
        if key in deferred:
            return True
        for deferred_key in deferred:
            if len(key) >= 4 and len(deferred_key) >= 4:
                if (key in deferred_key or deferred_key in key) and abs(len(key) - len(deferred_key)) <= 3:
                    return True
        return False

    def _record_read_progress_and_check_unlocks(self, finished_title: str) -> list[str]:
        """Record reading progress and release any deferred locked items whose prerequisite was read."""
        deferred = getattr(self, "_deferred_locked_events", None)
        if not deferred:
            return []
        self._read_progress_since_defer = True
        fin_key = _norm_event_key(finished_title)
        fin_unit = _canonical_unit_name(finished_title)
        unlocked: list[str] = []
        for dep_key, dep in list(deferred.items()):
            if not dep.is_story_dependency or not dep.prerequisite_title:
                continue
            pre_key = _norm_event_key(dep.prerequisite_title)
            pre_unit = _canonical_unit_name(dep.prerequisite_title)
            matched = False
            if pre_unit and fin_unit and pre_unit == fin_unit:
                matched = True
            elif pre_key and fin_key and (
                pre_key == fin_key
                or (len(pre_key) >= 4 and pre_key in fin_key)
                or (len(fin_key) >= 4 and fin_key in pre_key)
                or difflib.SequenceMatcher(None, pre_key, fin_key).ratio() >= 0.80
            ):
                matched = True
            if matched:
                deferred.pop(dep_key, None)
                unlocked.append(dep.event_title)
                self.log(
                    "locked-dependency-satisfied",
                    unlocked_event=dep.event_title,
                    prerequisite=finished_title,
                    condition=dep.raw_condition,
                )
                print(
                    t("runner.locked_dependency_satisfied", title=dep.event_title),
                    flush=True,
                )
        return unlocked

    def _probe_locked_dependency(self, obs: Observation, plan: ReadingPlan) -> LockedDependency:
        """Tap a locked gray chapter card once to OCR its unlock-condition tooltip bubble."""
        locked_nums = set(plan.locked_chapters)
        ordered = self._ordered_chapter_lines(obs)
        target_line: OcrLine | None = None
        for num, line in ordered:
            if num in locked_nums:
                target_line = line
                break
        raw_condition = ""
        if target_line is not None:
            width, height = obs.image.size
            scale = ui_scale(obs.image.size)
            tap_x = min(width - 1, int(round(target_line.cx + 120 * scale)))
            tap_y = min(height - 1, int(round(target_line.cy + 15 * scale)))
            self._check_user_stop()
            self.client.tap(tap_x, tap_y)
            time.sleep(0.8)
            bubble_obs = self.observe("locked-condition-bubble")
            bubble_lines = [
                ln
                for ln in bubble_obs.lines
                if ln.x >= width * 0.45
                and (
                    is_condition_bubble_line(ln.text)
                    or (0 < target_line.y - ln.y <= 140 * scale and len(compact(ln.text)) >= 4)
                )
            ]
            bubble_lines.sort(key=lambda ln: (ln.cy, ln.x))
            raw_condition = " ".join(ln.text.strip() for ln in bubble_lines if ln.text.strip()).strip()
        catalog = getattr(self, "_event_catalog", None)
        prereq_title, prereq_ch, is_story_dep = parse_unlock_dependency(raw_condition, catalog=catalog)
        return LockedDependency(
            event_title=plan.event_title,
            raw_condition=raw_condition,
            prerequisite_title=prereq_title,
            prerequisite_chapter=prereq_ch,
            is_story_dependency=is_story_dep,
        )

    def _normalize_event_list_title(self, raw_title: str) -> str:
        """Normalize a noisy event-list OCR title against the official EventCatalog (including unit main stories)."""
        cleaned = (raw_title or "").strip()
        if not cleaned:
            return ""
        resolved = self._resolve_official_event_title(logo_hint=cleaned, chapter_subtitles=[])
        if resolved:
            return resolved
        # Offline fallback for unit main stories when catalog is unavailable.
        if "メインストーリー" in compact(cleaned):
            unit = _canonical_unit_name(cleaned)
            if unit:
                return f"{unit} メインストーリー"
        return cleaned

    def _skip_ongoing_events(self, obs: Observation) -> Observation | None:
        """Skip any highlighted ``開催中`` or currently deferred-locked event card.

        Returns the updated ``event_list`` observation once a readable candidate
        is selected, or ``None`` if only skipped event(s) remain in the list.
        """
        for attempt in range(1, 25):
            kaisai = self._selected_event_ongoing_line(obs)
            before_title = self._normalize_event_list_title(
                event_title_from_event_list_lines(obs.lines, obs.image.size)
            )
            is_deferred = self._is_deferred_locked_title(before_title)
            if kaisai is None and not is_deferred:
                return obs
            self._check_user_stop()
            fresh_obs = self._ensure_fresh_observation(obs, "event-list-skip-refresh")
            if fresh_obs is not obs:
                obs = fresh_obs
                if obs.kind != "event_list":
                    raise StoryAutomationError(t("runner.err_unknown_screen", kind=obs.kind, path=obs.path))
                kaisai = self._selected_event_ongoing_line(obs)
                before_title = self._normalize_event_list_title(
                    event_title_from_event_list_lines(obs.lines, obs.image.size)
                )
                is_deferred = self._is_deferred_locked_title(before_title)
                if kaisai is None and not is_deferred:
                    return obs
            width, height = obs.image.size
            scale = ui_scale((width, height))
            before_fp = _left_column_fingerprint(obs.image)
            tap_x = int(round(width * 0.19))
            if kaisai is not None:
                tap_y = min(int(round(height * 0.88)), kaisai.y + kaisai.h + int(round(115 * scale)))
                skip_event = "event-list-skip-ongoing"
            else:
                # Highlighted card sits around y=40%..59%; the card directly below it centers at ~70%.
                tap_y = int(round(height * 0.70))
                skip_event = "event-list-skip-locked"
            self.log(
                skip_event,
                attempt=attempt,
                event_title=before_title,
                x=tap_x,
                y=tap_y,
                frame=obs.path.name,
            )
            self.client.tap(tap_x, tap_y)
            time.sleep(0.9)
            next_obs = self._wait_kind({"event_list"}, skip_event)
            after_title = self._normalize_event_list_title(
                event_title_from_event_list_lines(next_obs.lines, next_obs.image.size)
            )
            after_fp = _left_column_fingerprint(next_obs.image)
            if (
                self._selected_event_ongoing_line(next_obs) is None
                and not self._is_deferred_locked_title(after_title)
            ):
                return next_obs
            if after_title == before_title and _fingerprint_mad(before_fp, after_fp) < 3.0:
                self.log("event-list-only-skipped-left", frame=next_obs.path.name)
                return None
            obs = next_obs
        self.log("event-list-only-skipped-left", frame=obs.path.name)
        return None

    def apply_unread_filter_and_enter(self) -> bool:
        event_obs = self.ensure_event_list()
        event_obs = self._ensure_unit_filter_all(event_obs)
        obs: Observation | None = None
        for attempt in range(1, 4):
            self._check_user_stop()
            self.log("filter-open", attempt=attempt)
            self.client.tap(*filter_button_pos(event_obs.image, event_obs.lines))
            time.sleep(1.0)
            check_obs = self.observe("filter-dialog-check")
            if check_obs.kind == "filter_dialog":
                obs = check_obs
                break
            if check_obs.kind == "event_list":
                event_obs = check_obs
                continue
            obs = self._wait_kind({"filter_dialog"}, "filter-dialog")
            break
        if obs is None:
            obs = self._wait_kind({"filter_dialog"}, "filter-dialog")
        wanted = find_line(obs.lines, "未読/スキップ", "未読／スキップ")
        if wanted is None:
            raise StoryAutomationError(t("runner.err_filter_no_unread_opt", path=obs.path))
        self._check_user_stop()
        self.client.tap(wanted.cx, wanted.cy)
        time.sleep(0.5)
        # Re-read the dialog after the radio tap so 決定 is still the actual screen.
        obs = self.observe("filter-radio-selected")
        confirm = find_line(obs.lines, "決定")
        if confirm is None or obs.kind != "filter_dialog":
            raise StoryAutomationError(t("runner.err_filter_disappeared", path=obs.path))
        self._check_user_stop()
        self.client.tap(confirm.cx, confirm.cy)
        time.sleep(1.2)
        obs = self._wait_kind({"event_list"}, "filter-applied")
        if any_term(obs.lines, "該当するストーリーはありません", "該当するストーリーがありません"):
            self.log("filter-empty", frame=obs.path.name)
            return False
        obs = self._ensure_top_event_selected(obs)
        skipped_obs = self._skip_ongoing_events(obs)
        if skipped_obs is None:
            # End-of-pass fallback: if we actually read other story content since
            # deferring story-dependent locked items, clear those deferred items
            # once and re-scan from the top so newly unlocked stories are read.
            deferred = getattr(self, "_deferred_locked_events", None) or {}
            story_deps = [k for k, d in deferred.items() if d.is_story_dependency]
            if getattr(self, "_read_progress_since_defer", False) and story_deps:
                for k in story_deps:
                    deferred.pop(k, None)
                self._read_progress_since_defer = False
                self.log("locked-deferred-recheck-pass", released_count=len(story_deps))
                obs = self._ensure_top_event_selected(obs)
                skipped_obs = self._skip_ongoing_events(obs)
            if skipped_obs is None:
                return False
        obs = skipped_obs
        obs = self._ensure_fresh_observation(obs, "event-list-confirm-refresh")
        if obs.kind != "event_list":
            raise StoryAutomationError(t("runner.err_unknown_screen", kind=obs.kind, path=obs.path))
        confirm = find_line(obs.lines, "決定")
        if confirm is None:
            self.log("filter-empty-no-confirm", frame=obs.path.name)
            return False
        # After applying the unread filter, the game highlights its first result.
        self._pending_event_title = self._normalize_event_list_title(
            event_title_from_event_list_lines(obs.lines, obs.image.size)
        )
        if self._pending_event_title:
            self.log("event-list-title-detected", event_title=self._pending_event_title)
        self._check_user_stop()
        self.client.tap(confirm.cx, confirm.cy)
        self._wait_kind({"chapter_list"}, "entered-event", timeout=15.0)
        return True

    # ---------- chapter list ----------
    def _visible_chapter_numbers(self, obs: Observation) -> set[int]:
        return {number for number, _line in self._ordered_chapter_lines(obs)}

    def _skip_map(self, obs: Observation) -> dict[int, OcrLine]:
        ordered = self._ordered_chapter_lines(obs)
        matched, unmatched = skip_chapters_in_frame(
            obs.lines,
            scale=ui_scale(obs.image.size),
            chapter_lines=ordered,
        )
        if unmatched:
            raise StoryAutomationError(t("runner.err_skip_unmatched", count=len(unmatched), path=obs.path))
        return matched

    def _normalise_list_top(self) -> Observation:
        """Scroll the chapter list to the top using visible chapter numbers."""
        obs = self.observe("chapter-list")
        for _ in range(MAX_LIST_SCAN_PAGES):
            self._check_user_stop()
            if obs.kind != "chapter_list":
                raise StoryAutomationError(t("runner.err_scroll_not_list", kind=obs.kind, path=obs.path))
            before = self._visible_chapter_numbers(obs)
            if not before:
                raise StoryAutomationError(t("runner.err_scroll_no_chapter_num", path=obs.path))
            self._check_user_stop()
            self.client.swipe(*list_scroll_up_swipe(obs.image.size))
            time.sleep(0.9)
            obs = self.observe("scroll-to-top")
            if obs.kind != "chapter_list":
                raise StoryAutomationError(t("runner.err_scroll_left_list", path=obs.path))
            if self._visible_chapter_numbers(obs) == before:
                return obs
        raise StoryAutomationError(t("runner.err_scroll_top_limit", max_pages=MAX_LIST_SCAN_PAGES, path=obs.path))

    def _ordered_chapter_lines(self, obs: Observation) -> list[tuple[int, OcrLine]]:
        by_number: dict[int, OcrLine] = {}
        for line in obs.lines:
            if is_condition_bubble_line(line.text):
                continue
            number = chapter_number_from_text(line.text)
            if number is not None:
                by_number.setdefault(number, line)
        if by_number:
            # Main-story lists place an unnumbered 「オープニング」 card directly
            # below 「第1話」. OCR sometimes merges its two identical lines into one
            # tall garbled box (e.g. 'オニ粥'), so anchor it geometrically below 第1話
            # and normalize its height to a single header row for SKIP/badge checks.
            if 1 in by_number and 0 not in by_number:
                scale = ui_scale(obs.image.size)
                ch1 = by_number[1]
                ignored_terms = (
                    "全話読む",
                    "イベントストーリ",
                    "サイドストーリ",
                    "書き下ろし楽曲",
                    "CHAPTER",
                )
                opening_candidates: list[OcrLine] = []
                for line in obs.lines:
                    if is_condition_bubble_line(line.text):
                        continue
                    if chapter_number_from_text(line.text) is not None:
                        continue
                    txt = compact(line.text)
                    if not txt or txt.upper() == "SKIP":
                        continue
                    if any(term in txt for term in ignored_terms):
                        continue
                    dy = line.y - ch1.y
                    if abs(line.x - ch1.x) <= 50 * scale and 110 * scale <= dy <= 210 * scale:
                        opening_candidates.append(line)
                if opening_candidates:
                    top_open = min(opening_candidates, key=lambda ln: ln.y)
                    if top_open.h > 60 * scale:
                        top_open = OcrLine(
                            text=top_open.text,
                            score=top_open.score,
                            x=top_open.x,
                            y=top_open.y,
                            w=top_open.w,
                            h=max(1, int(round(36 * scale))),
                        )
                    by_number[0] = top_open
            return sorted(by_number.items(), key=lambda item: item[1].cy)

        # World Link events replace "第N話" with character/opening card headers
        # (e.g. "オープニング" / "東雲彰人") stacked directly above the episode
        # subtitle in the right-side column.
        width, height = obs.image.size
        scale = ui_scale(obs.image.size)
        col_lines = [
            line
            for line in obs.lines
            if 0.48 * width <= line.x <= 0.62 * width
            and 0.18 * height <= line.cy <= 0.94 * height
            and compact(line.text)
            and compact(line.text).upper() != "SKIP"
            and not any(
                term in compact(line.text)
                for term in ("イベントストーリ", "サイドストーリ", "書き下ろし楽曲", "CHAPTER")
            )
        ]
        col_lines.sort(key=lambda ln: ln.cy)
        used: set[int] = set()
        pairs: list[tuple[OcrLine, OcrLine]] = []
        for idx, hdr in enumerate(col_lines):
            if idx in used:
                continue
            sub_match: tuple[int, OcrLine] | None = None
            for j in range(idx + 1, len(col_lines)):
                if j in used:
                    continue
                cand = col_lines[j]
                dy = cand.cy - hdr.cy
                if dy > 68 * scale:
                    break
                if abs(cand.x - hdr.x) <= 45 * scale and 18 * scale <= dy <= 68 * scale:
                    sub_match = (j, cand)
                    break
            if sub_match is not None:
                used.add(idx)
                used.add(sub_match[0])
                pairs.append((hdr, sub_match[1]))
        if not pairs:
            return []

        subtitles = [sub.text.strip() for _hdr, sub in pairs]
        logo_hint = str(getattr(self, "_pending_event_title", "") or "").strip()
        if not logo_hint:
            logo_hint = event_logo_from_chapter_list_lines(obs.lines, obs.image.size)
        if (
            not logo_hint
            and not getattr(self, "_scanning_inventory", False)
            and getattr(self, "plan", None) is not None
            and self.plan.event_title
        ):
            logo_hint = self.plan.event_title
        resolved_event = self._resolve_official_event_title(
            logo_hint=logo_hint,
            chapter_subtitles=subtitles,
        ) or logo_hint
        catalog = getattr(self, "_event_catalog", None)

        chapter_banners: list[tuple[int, OcrLine]] = []
        for line in obs.lines:
            m = re.search(r"CHAPTER\s*([0-9０-９]+)", line.text.upper())
            if m:
                chapter_banners.append((int(unicodedata.normalize("NFKC", m.group(1))), line))

        for hdr, sub in pairs:
            ep_num: int | None = None
            if catalog is not None and resolved_event:
                ep_num = catalog.find_episode_number(resolved_event, sub.text)
            if ep_num is None:
                htxt = compact(hdr.text)
                if "オープニング" in htxt:
                    ep_num = 1
                elif "エンディング" in htxt or "フィナーレ" in htxt:
                    ep_num = 99
                else:
                    above = [
                        (hdr.cy - b_ln.cy, ch_idx)
                        for ch_idx, b_ln in chapter_banners
                        if 0 < hdr.cy - b_ln.cy <= 160 * scale
                    ]
                    if above:
                        ep_num = min(above, key=lambda x: x[0])[1] + 1
            if ep_num is None:
                ep_num = max(by_number, default=0) + 1
            while ep_num in by_number:
                ep_num += 1
            by_number[ep_num] = hdr
        return sorted(by_number.items(), key=lambda item: item[1].cy)

    def _resolve_official_event_title(
        self,
        *,
        logo_hint: str,
        chapter_subtitles: list[str],
        chapter_subtitles_by_number: dict[int, str] | None = None,
    ) -> str | None:
        try:
            catalog = self._get_event_catalog()
            if catalog is None:
                return None
            return catalog.resolve_title(
                logo_hint=logo_hint,
                chapter_subtitles=chapter_subtitles,
                chapter_subtitles_by_number=chapter_subtitles_by_number,
            )
        except Exception:  # noqa: BLE001 - online catalog is strictly best-effort
            return None

    def _find_ambiguous_event_candidates(
        self,
        *,
        logo_hint: str,
        chapter_subtitles: list[str],
        chapter_subtitles_by_number: dict[int, str] | None = None,
    ) -> list[str]:
        try:
            catalog = self._get_event_catalog()
            if catalog is None:
                return []
            return catalog.find_candidate_events(
                logo_hint=logo_hint,
                chapter_subtitles=chapter_subtitles,
                chapter_subtitles_by_number=chapter_subtitles_by_number,
            )
        except Exception:  # noqa: BLE001
            return []

    def _scan_inventory(self) -> tuple[ReadingPlan, Observation]:
        """Snapshot the rows the game currently exposes, top to bottom.

        ShizukuWizard does not necessarily show every chapter here: it exposes SKIP
        chapters and the newest unread chapter(s). Read rows may also vanish
        from the list. Therefore this records only what is actually visible
        and must not require consecutive numbers 1..N.
        """
        self._scanning_inventory = True
        try:
            obs = self._normalise_list_top()
            return self._scan_inventory_body(obs)
        finally:
            self._scanning_inventory = False

    def _scan_inventory_body(self, obs: Observation) -> tuple[ReadingPlan, Observation]:
        statuses: dict[int, str] = {}
        visual_order: list[int] = []
        title_votes: Counter[str] = Counter()
        chapter_subtitles: dict[int, str] = {}
        for page in range(MAX_LIST_SCAN_PAGES):
            self._check_user_stop()
            if obs.kind != "chapter_list":
                raise StoryAutomationError(t("runner.err_inventory_not_list", kind=obs.kind, path=obs.path))
            before = self._visible_chapter_numbers(obs)
            if not before:
                raise StoryAutomationError(t("runner.err_inventory_no_chapters", path=obs.path))
            page_skips = self._skip_map(obs)
            page_badges = self._red_badge_chapters(obs)
            ordered = self._ordered_chapter_lines(obs)
            for number, line in ordered:
                if number not in statuses:
                    visual_order.append(number)
                if number in page_skips:
                    statuses[number] = "skip"
                elif number in page_badges:
                    statuses[number] = "unread"
                elif _is_locked_chapter_card(obs, line):
                    statuses[number] = "locked"
                else:
                    statuses[number] = "read"
            scale = ui_scale(obs.image.size)
            for ch_no, sub_title in _chapter_subtitle_pairs(obs.lines, scale=scale).items():
                chapter_subtitles.setdefault(ch_no, sub_title)
            for ch_no, hdr_line in ordered:
                sub_t = self._chapter_subtitle_for_line(obs, hdr_line)
                if sub_t:
                    chapter_subtitles.setdefault(ch_no, sub_t)
            title = event_title_from_lines(obs.lines, scale=scale)
            if title:
                title_votes[title] += 1
            read_now = sorted(number for number, status in statuses.items() if status == "read")
            unread_now = sorted(number for number, status in statuses.items() if status == "unread")
            self.log(
                "inventory-page",
                page=page,
                visible_chapters=sorted(before),
                read_chapters=read_now,
                skip_chapters=sorted(number for number in page_skips),
                unread_chapters=unread_now,
            )
            self._check_user_stop()
            self.client.swipe(*list_scroll_down_swipe(obs.image.size))
            time.sleep(0.85)
            obs = self.observe("inventory-scroll")
            if obs.kind != "chapter_list":
                raise StoryAutomationError(t("runner.err_inventory_left_list", path=obs.path))
            if self._visible_chapter_numbers(obs) == before:
                distinct_sub_counts = Counter(chapter_subtitles.values())
                pending_title = str(getattr(self, "_pending_event_title", "") or "").strip()
                chapter_logo = event_logo_from_chapter_list_lines(obs.lines, obs.image.size)
                logo_hint = pending_title or chapter_logo
                self._pending_event_title = ""
                self._ambiguous_event_candidates = []
                title_pending = False
                if distinct_sub_counts and distinct_sub_counts.most_common(1)[0][1] >= 2:
                    # Repeated subtitle across >=2 chapters (e.g. "Leo/need Memories 1/2/3")
                    raw_mem = distinct_sub_counts.most_common(1)[0][0]
                    event_title = (
                        self._resolve_official_event_title(
                            logo_hint=raw_mem,
                            chapter_subtitles=list(chapter_subtitles.values()),
                        )
                        or raw_mem
                    )
                else:
                    matched_official = self._resolve_official_event_title(
                        logo_hint=logo_hint,
                        chapter_subtitles=list(chapter_subtitles.values()),
                        chapter_subtitles_by_number=chapter_subtitles,
                    )
                    if matched_official:
                        event_title = matched_official
                    else:
                        candidates = self._find_ambiguous_event_candidates(
                            logo_hint=logo_hint,
                            chapter_subtitles=list(chapter_subtitles.values()),
                            chapter_subtitles_by_number=chapter_subtitles,
                        )
                        if len(candidates) >= 2:
                            # Multiple events share the same subtitle(s): defer naming until
                            # dialogue OCR inside the story uniquely identifies the event.
                            self._ambiguous_event_candidates = candidates
                            event_title = t("runner.event_identifying")
                            title_pending = True
                        elif logo_hint:
                            # Distinct per-chapter titles (normal/World Link events): use logo title
                            event_title = logo_hint
                        elif title_votes:
                            event_title = title_votes.most_common(1)[0][0]
                        else:
                            # Never abort reading just because a stylized artwork logo failed OCR.
                            first_sub = next((s for _k, s in sorted(chapter_subtitles.items()) if s), "")
                            event_title = first_sub or t("feed.event_fallback_title")
                plan = ReadingPlan.from_inventory(
                    device=self.client.serial,
                    event_title=event_title,
                    statuses=statuses,
                    visual_order=visual_order,
                )
                self.log(
                    "inventory-complete",
                    event_title=event_title,
                    title_pending=title_pending,
                    candidate_count=len(self._ambiguous_event_candidates),
                    chapters=plan.chapters,
                    queue=list(plan.queue),
                )
                if not title_pending:
                    print(t("runner.event_entered", title=event_title), flush=True)
                return plan, obs
        raise StoryAutomationError(
            t("runner.err_inventory_too_many_pages", max_pages=MAX_LIST_SCAN_PAGES, path=obs.path)
        )

    def _bring_chapter_into_view(self, target: int, obs: Observation) -> Observation:
        """Move toward the freshly chosen target; never scan the whole list again here."""
        unchanged = 0
        for _ in range(MAX_LIST_SCAN_PAGES):
            self._check_user_stop()
            if obs.kind != "chapter_list":
                raise StoryAutomationError(
                    t("runner.err_find_chapter_not_list", target=target, kind=obs.kind, path=obs.path)
                )
            visible = self._visible_chapter_numbers(obs)
            if not visible:
                raise StoryAutomationError(t("runner.err_find_chapter_no_numbers", target=target, path=obs.path))
            if target in visible:
                height = obs.image.size[1]
                target_line = dict(self._ordered_chapter_lines(obs)).get(target)
                if target_line is not None and (
                    target_line.cy < height * 0.25 or target_line.cy > height * 0.852
                ):
                    # A row clipped against the top or bottom edge can have its
                    # floating SKIP chip / red badge partially hidden by the mask.
                    # Nudge it once toward the middle before verifying its status.
                    nudge = list_nudge_swipe(obs.image.size, pull_down=target_line.cy < height * 0.25)
                    self._check_user_stop()
                    self.client.swipe(*nudge)
                    time.sleep(0.85)
                    nudged_obs = self.observe("locate-plan-target-nudge")
                    if nudged_obs.kind == "chapter_list" and target in self._visible_chapter_numbers(
                        nudged_obs
                    ):
                        return nudged_obs
                return obs
            if target > max(visible):
                swipe = list_scroll_up_swipe(obs.image.size)
            elif target < min(visible):
                swipe = list_scroll_down_swipe(obs.image.size)
            else:
                # The target is between visible numbers but its own OCR line
                # was missed. Re-read the screen rather than scrolling away.
                time.sleep(0.4)
                obs = self.observe("locate-plan-target-retry")
                unchanged += 1
                if unchanged >= 3:
                    break
                continue
            self._check_user_stop()
            self.client.swipe(*swipe)
            time.sleep(0.85)
            obs = self.observe("locate-plan-target")
            if self._visible_chapter_numbers(obs) == visible:
                unchanged += 1
                if unchanged >= 2:
                    break
            else:
                unchanged = 0
        raise StoryAutomationError(t("runner.err_find_chapter_missing", target=target, path=obs.path))

    def _red_badge_chapters(self, obs: Observation) -> dict[int, OcrLine]:
        """Map every visible chapter row carrying a red exclamation badge."""
        if not is_supported_landscape(obs.image.size):
            return {}
        width, height = obs.image.size
        scale = ui_scale(obs.image.size)
        rgb = obs.image.convert("RGB")
        ordered = self._ordered_chapter_lines(obs)
        found: dict[int, OcrLine] = {}
        for number, line in ordered:
            # Badge sits cleanly at the top-right corner of this chapter's card
            # (measured dx: 715..746, dy: -40..-9 relative to card header). Keep y1 >= -52
            # so pink clothing at the bottom of the *previous* card (~dy -60..-85)
            # can never bleed into this row's detection box.
            x1 = min(width - 1, max(0, int(round(line.x + 705 * scale))))
            x2 = min(width, max(x1 + 1, int(round(line.x + 775 * scale))))
            y1 = max(0, int(round(line.y - 52 * scale)))
            y2 = min(height, max(y1 + 1, int(round(line.y + 5 * scale))))
            region = rgb.crop((x1, y1, x2, y2))
            pixels = _flattened_pixels(region)
            if not pixels:
                continue
            count = sum(
                1 for r, g, b in pixels if r >= 220 and 40 <= g <= 140 and 70 <= b <= 180 and r - g >= 110
            )
            if (count / len(pixels)) >= 0.050:
                found.setdefault(number, line)
        return found

    def _statuses_in_frame(self, obs: Observation) -> dict[int, str]:
        skips = self._skip_map(obs)
        badges = self._red_badge_chapters(obs)
        statuses: dict[int, str] = {}
        for number, line in self._ordered_chapter_lines(obs):
            if number in skips:
                statuses[number] = "skip"
            elif number in badges:
                statuses[number] = "unread"
            elif _is_locked_chapter_card(obs, line):
                statuses[number] = "locked"
            else:
                statuses[number] = "read"
        return statuses

    @staticmethod
    def _chapter_subtitle_for_line(obs: Observation, chapter_line: OcrLine) -> str:
        """Read the chapter title text sitting directly under ``第N話`` on the same card."""
        scale = ui_scale(obs.image.size)
        candidates: list[tuple[float, OcrLine]] = []
        for other in obs.lines:
            if other is chapter_line or chapter_number_from_text(other.text) is not None:
                continue
            text = compact(other.text)
            if not text or text.upper() == "SKIP":
                continue
            dx = abs(other.x - chapter_line.x)
            dy = other.cy - chapter_line.cy
            if dx <= 80 * scale and 8 * scale <= dy <= 75 * scale:
                candidates.append((abs(dy - 36 * scale), other))
        if not candidates:
            return ""
        return min(candidates, key=lambda item: item[0])[1].text.strip()

    def _start_chosen_chapter(self, choice: ChapterChoice, snapshot_obs: Observation) -> ReadResult | None:
        """Locate one freshly chosen row, verify it again, then start reading.

        Returning ``None`` means the live row changed between the full scan and
        this check. The caller must observe the whole list again instead of
        tapping the stale choice or marking anything complete.
        """
        target = choice.chapter
        obs = self._bring_chapter_into_view(target, snapshot_obs)
        actual_statuses = self._statuses_in_frame(obs)
        actual = actual_statuses.get(target)
        if actual is None:
            raise StoryAutomationError(t("runner.err_open_chapter_no_ocr", target=target, path=obs.path))
        if actual != choice.expected_status:
            self.log(
                "target-changed-before-tap",
                chapter=target,
                planned=choice.expected_status,
                observed=actual,
                screenshot=obs.path.name,
            )
            return None

        # Tap the chapter label itself ("第N話") inside the white card rather than
        # the floating green SKIP chip near the top-right edge, which can sit
        # outside the card's clickable hit-box when the row is near the top.
        chapter_lines = dict(self._ordered_chapter_lines(obs))
        line = chapter_lines.get(target)
        if line is None:
            raise StoryAutomationError(t("runner.err_open_chapter_no_title", target=target, path=obs.path))
        self._check_user_stop()
        ambiguous = bool(getattr(self, "_ambiguous_event_candidates", None))
        ocr_title = self._chapter_subtitle_for_line(obs, line)
        event_title = self.plan.event_title if self.plan is not None else ""
        if ambiguous:
            chapter_title = ""
        else:
            db_title = self._lookup_episode_title(event_title, target, chapter_subtitle_hint=ocr_title)
            chapter_title = db_title or ocr_title
        if chapter_title:
            print(t("runner.chapter_entering_titled", target=target, title=chapter_title), flush=True)
        else:
            print(t("runner.chapter_entering", target=target), flush=True)
        self.log(
            "target-selected",
            chapter=target,
            chapter_title=chapter_title,
            observed_status=choice.expected_status,
            desired_continuous=choice.continuous,
            x=line.cx,
            y=line.cy,
            screenshot=obs.path.name,
        )
        self._active_target = target
        self.client.tap(line.cx, line.cy)
        event_title = self.plan.event_title if self.plan is not None else ""
        max_ch = max(self.plan.chapters) if (self.plan is not None and self.plan.chapters) else None
        return self._start_and_read(
            desired_continuous=choice.continuous,
            start_chapter=target,
            event_title=event_title,
            max_chapter=max_ch,
        )

    @staticmethod
    def _has_continuous_checkbox(lines: list[OcrLine]) -> bool:
        """Return True when the start dialog displays the continuous-reading checkbox.

        The final chapter of an event omits ``次のストーリーを連続で読む`` because
        there is no subsequent chapter to chain into.
        """
        return any_term(lines, "次のストーリーを連続で読む", "連続で読む")

    def configure_start_dialog(self, desired_continuous: bool) -> Observation:
        obs = self._wait_kind({"start_dialog"}, "start-dialog")
        # The dialog slides into place. OCR of the first frame can see buttons
        # ~50 px above their final positions, so a tap with those coordinates
        # misses. Let the animation settle and re-read before touching it.
        time.sleep(1.0)
        self._check_user_stop()
        obs = self._wait_kind({"start_dialog"}, "start-dialog-settled")
        if self._has_continuous_checkbox(obs.lines):
            before = checkbox_ticked(obs.image, obs.lines)
            self.log("start-dialog-checkbox", ticked=before, desired=desired_continuous)
            if before != desired_continuous:
                self._check_user_stop()
                checkbox_pos, _box = continuous_checkbox_region(obs.image.size, obs.lines)
                self.client.tap(*checkbox_pos)
                time.sleep(0.5)
                obs = self.observe("checkbox-toggled")
                after = checkbox_ticked(obs.image, obs.lines)
                if after != desired_continuous:
                    raise StoryAutomationError(
                        t("runner.err_checkbox_mismatch", before=before, after=after, desired=desired_continuous)
                    )
        else:
            self.log("start-dialog-no-checkbox", desired=desired_continuous, frame=obs.path.name)
        for attempt in range(1, 4):
            self._check_user_stop()
            voice = find_line(obs.lines, "ボイスなし", pick_bottom=True)
            if voice is None:
                raise StoryAutomationError(t("runner.err_no_voice_btn", path=obs.path))
            self.client.tap(voice.cx, voice.cy)
            self.log("voice-no-tap", attempt=attempt, x=voice.cx, y=voice.cy)
            time.sleep(1.2)
            after_click = self.observe("after-voice-choice")
            if after_click.kind != "start_dialog":
                if after_click.kind == "unknown":
                    self._update_live_preview(after_click.image, "loading", force=True)
                self.log("voice-choice-advanced", attempt=attempt, next_kind=after_click.kind)
                return after_click
            self.log("voice-choice-still-dialog", attempt=attempt)
            obs = after_click
            time.sleep(0.4)
        raise StoryAutomationError(t("runner.err_voice_stuck", path=obs.path))

    def _lookup_episode_title(
        self,
        event_title: str,
        chapter_number: int,
        *,
        chapter_subtitle_hint: str = "",
    ) -> str | None:
        if chapter_number < 0:
            return None
        try:
            catalog = self._get_event_catalog()
            if catalog is None:
                return "オープニング" if chapter_number == 0 else None
            if event_title:
                found = catalog.get_episode_title(event_title, chapter_number)
                if found:
                    return found
            if chapter_subtitle_hint:
                resolved = catalog.resolve_title(
                    logo_hint=event_title,
                    chapter_subtitles=[chapter_subtitle_hint],
                )
                if resolved:
                    found_resolved = catalog.get_episode_title(resolved, chapter_number)
                    if found_resolved:
                        return found_resolved
            if chapter_number == 0:
                return "オープニング"
            return None
        except Exception:  # noqa: BLE001
            return "オープニング" if chapter_number == 0 else None

    # ---------- reading ----------
    def read_until_not_story(
        self,
        *,
        continuous: bool = False,
        start_chapter: int | None = None,
        event_title: str = "",
        max_chapter: int | None = None,
    ) -> ReadResult:
        """Tap at a steady ~0.5 s cadence while a separate thread watches the screen.

        A PNG screenshot takes longer than half a second on this phone over Wi-Fi,
        so taking it between every tap made the old loop ~1.7-2 s per tap. The
        watcher takes screenshots in parallel while the main thread keeps the
        0.5 s cadence over stable story/narration frames. As soon as the
        watcher reports loading/unknown/other_button, the main thread stops
        tapping and only waits: the old code kept tapping through transitions,
        which caused several unnecessary clicks after the game had already
        returned to the chapter list. It resumes only if the watcher reports
        story/narration again, and stops for good on other_button.
        """
        started = time.monotonic()
        stuck_timeout = float(getattr(self, "stuck_screen_timeout", STUCK_SCREEN_TIMEOUT_SECONDS))
        dialogue_interval = float(
            getattr(self, "dialogue_match_interval", DIALOGUE_MATCH_INTERVAL_SECONDS)
        )
        dialogue_fast_interval = float(
            getattr(
                self,
                "dialogue_match_fast_interval",
                min(dialogue_interval, DIALOGUE_MATCH_FAST_INTERVAL_SECONDS),
            )
        )
        current_chapter = start_chapter
        effective_max_ch = max_chapter
        dialogue_lock = threading.Lock()
        chapter_dialogues: dict[int, list[str]] = {}
        ambiguous_candidates = list(getattr(self, "_ambiguous_event_candidates", None) or [])
        candidate_dialogues: dict[str, list[str]] = {}

        def _start_event_dialogue_prefetch(target_event: str, from_ch: int) -> None:
            def _prefetch() -> None:
                try:
                    cat = self._get_event_catalog()
                    layout = getattr(self, "layout", None)
                    if cat is None or layout is None:
                        return
                    loaded = cat.fetch_event_dialogues(
                        layout.work,
                        target_event,
                        from_chapter=from_ch,
                    )
                    if loaded:
                        with dialogue_lock:
                            chapter_dialogues.update(loaded)
                except Exception:  # noqa: BLE001 - best-effort dialogue tracking
                    pass

            threading.Thread(
                target=_prefetch,
                name="sw-dialogue-prefetch",
                daemon=True,
            ).start()

        if ambiguous_candidates and current_chapter is not None:
            preloaded_cands = getattr(self, "_preloaded_candidate_dialogues", None)
            if isinstance(preloaded_cands, dict) and preloaded_cands:
                candidate_dialogues.update(preloaded_cands)
            else:

                def _prefetch_candidates() -> None:
                    try:
                        cat = self._get_event_catalog()
                        layout = getattr(self, "layout", None)
                        if cat is None or layout is None:
                            return
                        for cand_name in ambiguous_candidates:
                            loaded = cat.fetch_event_dialogues(
                                layout.work,
                                cand_name,
                                from_chapter=current_chapter,
                            )
                            lines_for_ch = loaded.get(current_chapter)
                            if lines_for_ch:
                                with dialogue_lock:
                                    candidate_dialogues[cand_name] = lines_for_ch
                    except Exception:  # noqa: BLE001
                        pass

                threading.Thread(
                    target=_prefetch_candidates,
                    name="sw-candidate-prefetch",
                    daemon=True,
                ).start()
        elif continuous and current_chapter is not None and event_title:
            catalog = getattr(self, "_event_catalog", None)
            if catalog is not None:
                ep_count = catalog.get_episode_count(event_title)
                if ep_count is not None:
                    effective_max_ch = max(effective_max_ch or 0, ep_count)

            preloaded = getattr(self, "_preloaded_dialogues", None)
            if isinstance(preloaded, dict) and preloaded:
                chapter_dialogues.update(preloaded)
            else:
                _start_event_dialogue_prefetch(event_title, current_chapter)

        tap_times: list[float] = []
        state_lock = threading.Lock()
        shared: dict[str, Any] = {
            "kind": "unknown",
            "stamp": started,
            "last_change_ts": started,
            "last_image": None,
            "error": None,
            "samples": 0,
            "other_button_streak": 0,
        }
        monitor_stop = threading.Event()

        def monitor() -> None:
            ref_fp: bytes | None = None
            while not monitor_stop.is_set():
                try:
                    image = self.client.screenshot()
                    kind = classify_reading_frame(image)
                    preview_kind = "loading" if kind == "unknown" else kind
                    self._update_live_preview(image, preview_kind, force=False)
                    fp = _frame_fingerprint(image)
                    now_mon = time.monotonic()
                    changed = ref_fp is None or _fingerprint_mad(ref_fp, fp) >= STUCK_FRAME_DIFF_THRESHOLD
                    if changed:
                        ref_fp = fp
                    with state_lock:
                        shared["kind"] = kind
                        shared["stamp"] = now_mon
                        shared["last_image"] = image
                        if changed:
                            shared["last_change_ts"] = now_mon
                        shared["error"] = None
                        shared["samples"] = int(shared["samples"]) + 1
                        if kind == "other_button":
                            shared["other_button_streak"] = int(shared["other_button_streak"]) + 1
                        else:
                            shared["other_button_streak"] = 0
                except Exception as exc:  # noqa: BLE001 - reported in the main thread
                    with state_lock:
                        shared["error"] = f"{type(exc).__name__}: {exc}"
                    return
                # No extra sleep: the next screenshot starts immediately.

        watcher = threading.Thread(target=monitor, name="sw-screen-watch", daemon=True)
        watcher.start()

        # Background dialogue matcher:
        # 1) When multiple candidate events shared the same subtitle, first disambiguate
        #    which event is playing via 2 consecutive distinct dialogue lines (1.5s fast poll);
        # 2) In continuous mode, track chapter transitions via 3 consecutive distinct lines
        #    with adaptive cadence (6s cruise -> 1.5s tail/transition -> 6s cruise).
        matched_chapter_holder: dict[str, int | None] = {"chapter": None}
        resolved_event_holder: dict[str, str | None] = {"event": None}
        matcher_thread: threading.Thread | None = None
        need_matcher = (
            current_chapter is not None
            and hasattr(self, "ocr")
            and ((continuous and bool(event_title)) or bool(ambiguous_candidates))
        )
        if need_matcher:
            assert current_chapter is not None
            tracker = ContinuousDialogueTracker(current_chapter)
            disambiguator = EventDisambiguator(ambiguous_candidates) if ambiguous_candidates else None

            def dialogue_matcher() -> None:
                last_check = 0.0
                while not monitor_stop.is_set():
                    disambiguating = disambiguator is not None and disambiguator.resolved is None
                    active_interval = (
                        dialogue_fast_interval
                        if (disambiguating or tracker.fast_mode)
                        else dialogue_interval
                    )
                    wait_step = min(0.2, max(0.01, active_interval))
                    now_m = time.monotonic()
                    if now_m - last_check < active_interval:
                        monitor_stop.wait(wait_step)
                        continue
                    with state_lock:
                        cur_kind = shared["kind"]
                        frame = shared["last_image"]
                    with dialogue_lock:
                        cand_snap = dict(candidate_dialogues) if disambiguating else {}
                        dialogues_snap = dict(chapter_dialogues)
                    if cur_kind != "story" or not isinstance(frame, Image.Image):
                        monitor_stop.wait(wait_step)
                        continue
                    if disambiguating:
                        if not cand_snap:
                            monitor_stop.wait(wait_step)
                            continue
                    elif not continuous or not dialogues_snap:
                        monitor_stop.wait(wait_step)
                        continue
                    last_check = now_m
                    try:
                        w, h = frame.size
                        crop = frame.crop((int(w * 0.12), int(h * 0.74), int(w * 0.88), int(h * 0.98)))
                        ocr_lines = self.ocr.recognize(crop)
                        texts = [ln.text for ln in ocr_lines if ln.text.strip()]
                        if disambiguating and disambiguator is not None:
                            locked_ev = disambiguator.observe(texts, cand_snap)
                            if locked_ev is not None:
                                resolved_event_holder["event"] = locked_ev
                        elif continuous and dialogues_snap:
                            found_ch = tracker.observe(texts, dialogues_snap)
                            if found_ch is not None:
                                matched_chapter_holder["chapter"] = found_ch
                    except Exception:  # noqa: BLE001
                        pass

            matcher_thread = threading.Thread(
                target=dialogue_matcher,
                name="sw-dialogue-match",
                daemon=True,
            )
            matcher_thread.start()

        ambiguous_since: float | None = None
        last_early_probe_change_ts: float = -1.0
        early_probe_after = float(getattr(self, "stuck_early_probe_seconds", STUCK_EARLY_PROBE_SECONDS))
        status = "left_story"
        last_kind = "unknown"
        next_tap = time.monotonic()
        try:
            while True:
                now = time.monotonic()
                with state_lock:
                    kind = shared["kind"]
                    error = shared["error"]
                    samples = int(shared["samples"])
                    last_change_ts = float(shared["last_change_ts"])
                    last_img = shared["last_image"]
                    other_button_streak = int(shared["other_button_streak"])
                if error:
                    status = "error"
                    raise StoryAutomationError(t("runner.err_watcher_failed", error=error))
                # Early OCR probe when the screen stays static (e.g. a translucent daily-reset
                # or network-error dialog that didn't fully dim the top-right story button).
                if (
                    stuck_timeout > 0
                    and early_probe_after > 0
                    and early_probe_after < stuck_timeout
                    and samples > 0
                    and isinstance(last_img, Image.Image)
                    and (now - last_change_ts) >= early_probe_after
                    and last_early_probe_change_ts != last_change_ts
                    and hasattr(self, "ocr")
                    and callable(getattr(self.ocr, "recognize", None))
                ):
                    last_early_probe_change_ts = last_change_ts
                    try:
                        probe_lines = self.ocr.recognize(last_img)
                        probe_obs = Observation(
                            image=last_img,
                            lines=probe_lines,
                            path=self.run_dir / "stuck-early-probe.png",
                        )
                        if probe_obs.kind in {
                            "daily_reset_dialog",
                            "title_screen",
                            "network_error_dialog",
                            "download_dialog",
                            "downloading",
                            "notice_dialog",
                            "maintenance_or_update",
                            "reward",
                            "chapter_list",
                        }:
                            self.log(
                                "reading-early-popup-detected",
                                popup_kind=probe_obs.kind,
                                static_seconds=round(now - last_change_ts, 1),
                            )
                            status = "left_story_unknown"
                            last_kind = probe_obs.kind
                            break
                    except Exception:  # noqa: BLE001 - best-effort probe
                        pass
                if stuck_timeout > 0 and samples > 0 and (now - last_change_ts) >= stuck_timeout:
                    status = "stuck_error"
                    stuck_img = last_img if isinstance(last_img, Image.Image) else self.client.screenshot()
                    self._update_live_preview(stuck_img, "unknown", force=True)
                    stuck_path = self._save(stuck_img, "stuck-screen")
                    self.log(
                        "screen-stuck-error",
                        seconds=int(round(now - last_change_ts)),
                        taps=len(tap_times),
                        kind=kind,
                        frame=stuck_path.name,
                    )
                    raise StoryAutomationError(
                        t("runner.err_screen_stuck", seconds=int(round(stuck_timeout)), path=stuck_path)
                    )
                if self._user_stop_requested():
                    status = "user_stop"
                    break
                if self._safety_limit_reached():
                    status = "time_limit"
                    break
                # Safety caps are automatic stops, not an explicit user request.
                hit_tap_limit = self.max_taps_per_read > 0 and len(tap_times) >= self.max_taps_per_read
                if hit_tap_limit:
                    status = "tap_limit"
                    break
                if samples == 0:
                    time.sleep(0.02)
                    continue
                if kind == "other_button" and other_button_streak >= 2:
                    last_kind = kind
                    self.log("not-story", kind=kind, taps=len(tap_times))
                    break
                last_kind = kind
                if not may_advance_reading(kind):
                    # Never tap through a transition. A tap is allowed only
                    # while the latest completed screenshot still shows the
                    # story/narration frame itself. Loading or unknown may be
                    # the game on its way back to the chapter list.
                    if ambiguous_since is None:
                        ambiguous_since = now
                        self.log("transition-seen", kind=kind, taps=len(tap_times))
                    if now - ambiguous_since >= TRANSITION_GRACE_SECONDS:
                        status = "left_story_unknown"
                        break
                    time.sleep(0.03)
                    continue
                resolved_ev = resolved_event_holder["event"]
                if resolved_ev is not None and resolved_ev != event_title:
                    event_title = resolved_ev
                    self._ambiguous_event_candidates = []
                    if getattr(self, "plan", None) is not None:
                        self.plan.event_title = resolved_ev
                    ep_title = (
                        self._lookup_episode_title(resolved_ev, current_chapter) or ""
                        if current_chapter is not None
                        else ""
                    )
                    print(t("runner.event_entered", title=resolved_ev), flush=True)
                    self.log(
                        "event-identified",
                        event_title=resolved_ev,
                        chapter=current_chapter,
                        chapter_title=ep_title,
                        verification="dialogue_ocr_disambiguation",
                    )
                    if continuous and current_chapter is not None:
                        catalog = getattr(self, "_event_catalog", None)
                        if catalog is not None:
                            ep_count = catalog.get_episode_count(resolved_ev)
                            if ep_count is not None:
                                effective_max_ch = max(effective_max_ch or 0, ep_count)
                        _start_event_dialogue_prefetch(resolved_ev, current_chapter)
                if continuous and current_chapter is not None:
                    detected_ch = matched_chapter_holder["chapter"]
                    if detected_ch is not None and detected_ch > current_chapter:
                        if effective_max_ch is None or detected_ch <= effective_max_ch:
                            current_chapter = detected_ch
                            ep_title = self._lookup_episode_title(event_title, current_chapter) or ""
                            if ep_title:
                                print(
                                    t("runner.chapter_continuous_next_titled", target=current_chapter, title=ep_title),
                                    flush=True,
                                )
                            else:
                                print(t("runner.chapter_continuous_next", target=current_chapter), flush=True)
                            self.log(
                                "continuous-next-chapter",
                                chapter=current_chapter,
                                chapter_title=ep_title,
                                event_title=event_title,
                                verification="dialogue_ocr_match",
                            )
                ambiguous_since = None
                if now >= next_tap:
                    tap_times.append(time.monotonic())
                    self.client.tap(*safe_story_tap(self._screen_size))
                    next_tap = max(next_tap + READ_INTERVAL, tap_times[-1] + READ_INTERVAL)
                    if len(tap_times) % 20 == 0:
                        recent = tap_times[-20:]
                        intervals = [b - a for a, b in zip(recent, recent[1:], strict=False)]
                        avg = round(sum(intervals) / len(intervals), 3) if intervals else 0.0
                        self.log(
                            "reading-progress",
                            taps=len(tap_times),
                            avg_interval_s=avg,
                            kind=kind,
                        )
                else:
                    time.sleep(min(0.03, max(0.0, next_tap - now)))
        finally:
            monitor_stop.set()
            watcher.join(timeout=4.0)
            if matcher_thread is not None:
                matcher_thread.join(timeout=4.0)
        final_image = self.client.screenshot()
        self._update_live_preview(final_image, "loading" if last_kind == "unknown" else last_kind, force=True)
        path = self._save(final_image, f"reading-{status}")
        result = ReadResult(
            status,
            len(tap_times),
            round(time.monotonic() - started, 1),
            last_kind,
            path,
            last_chapter=current_chapter,
        )
        self.log("read-finished" if status == "left_story" else "read-stopped", **asdict(result))
        return result

    def _start_and_read(
        self,
        desired_continuous: bool,
        *,
        entry_timeout: float = 60.0,
        ocr_check_interval: float = 10.0,
        start_chapter: int | None = None,
        event_title: str = "",
        max_chapter: int | None = None,
    ) -> ReadResult:
        after_click = self.configure_start_dialog(desired_continuous)
        if after_click.kind == "download_dialog":
            self._accept_download_dialog(after_click)
        elif after_click.kind == "network_error_dialog":
            self._handle_network_error(after_click)
        elif after_click.kind == "maintenance_or_update":
            raise StoryAutomationError(t("runner.err_maintenance_short", path=after_click.path))

        started = time.monotonic()
        last_ocr_check = started
        while time.monotonic() - started < entry_timeout:
            self._check_user_stop()
            if self._safety_limit_reached():
                raise StoryAutomationError(t("runner.err_enter_story_time_limit"))
            image = self.client.screenshot()
            kind = classify_reading_frame(image)
            self._update_live_preview(image, "loading" if kind == "unknown" else kind, force=False)
            if kind in READING_KINDS:
                self._update_live_preview(image, kind, force=True)
                break
            now = time.monotonic()
            if kind == "other_button" or now - last_ocr_check >= ocr_check_interval:
                last_ocr_check = now
                obs = self.observe("after-start-check")
                if obs.kind == "unknown":
                    self._update_live_preview(obs.image, "loading", force=True)
                self.log(
                    "waiting-for-story-entry",
                    kind=obs.kind,
                    elapsed=round(now - started, 1),
                    frame=obs.path.name,
                )
                if obs.kind == "maintenance_or_update":
                    raise StoryAutomationError(t("runner.err_maintenance_short", path=obs.path))
                if obs.kind == "network_error_dialog":
                    self._handle_network_error(obs)
                    started = time.monotonic()
                    last_ocr_check = started
                    continue
                if obs.kind in {"daily_reset_dialog", "title_screen"}:
                    self._recover_from_reset_to_home(obs)
                    raise _DailyResetRecovered
                if obs.kind == "download_dialog":
                    self._accept_download_dialog(obs)
                    started = time.monotonic()
                    last_ocr_check = started
                    continue
                if obs.kind == "downloading":
                    self.log("start-downloading-wait", frame=obs.path.name)
                    started = time.monotonic()
                    last_ocr_check = started
                    time.sleep(1.5)
                    continue
                if obs.kind == "start_dialog":
                    voice = find_line(obs.lines, "ボイスなし", pick_bottom=True)
                    if voice is not None:
                        self.client.tap(voice.cx, voice.cy)
                        self.log("voice-no-retry-tap", x=voice.cx, y=voice.cy)
                        time.sleep(1.2)
                        continue
                if kind == "other_button" and obs.kind == "chapter_list":
                    raise StoryAutomationError(t("runner.err_enter_story_back_list", path=obs.path))
            time.sleep(1.0)
        else:
            raise StoryAutomationError(t("runner.err_enter_story_timeout", timeout=int(entry_timeout)))
        return self.read_until_not_story(
            continuous=desired_continuous,
            start_chapter=start_chapter,
            event_title=event_title,
            max_chapter=max_chapter,
        )

    # ---------- task control ----------
    def _wait_for_home_at_start(self) -> Observation:
        """Read only; never touch the game until it is on a recognized safe entry screen."""

        last_state: str | None = None
        wait_started = time.monotonic()
        wait_notified = False
        while True:
            self._check_user_stop()
            if self._safety_limit_reached():
                raise StoryAutomationError(t("runner.err_time_limit"))
            if not wait_notified and (time.monotonic() - wait_started) >= 60.0:
                wait_notified = True
                layout = getattr(self, "layout", None)
                goal = getattr(self, "goal", None)
                if layout is not None:
                    notify_start_gate_waiting(
                        layout.work,
                        goal_label=goal.label if goal is not None else "",
                        explicit_key=getattr(self, "bark_key", None),
                    )
            image = self.client.screenshot()
            if not is_supported_landscape(image.size):
                self._update_live_preview(image, "unknown", force=True)
                state = f"bad_size:{image.size[0]}x{image.size[1]}"
                if state != last_state:
                    self._save(image, "start-gate-not-home")
                    print(t("runner.start_gate_bad_size"), flush=True)
                    self.log("start-gate-waiting", kind="unsupported_screen_size", size=list(image.size))
                last_state = state
                time.sleep(1.6)
                continue
            obs = self.observe("start-gate")
            if obs.kind in START_ALLOWED_KINDS:
                if obs.kind == "home":
                    self.log("start-gate-home", frame=obs.path.name)
                elif obs.kind == "chapter_list":
                    print(t("runner.start_gate_chapter_list"), flush=True)
                    self.log("start-gate-midway", kind=obs.kind, frame=obs.path.name)
                else:
                    label_key = START_KIND_LABEL_KEYS.get(obs.kind)
                    label = t(label_key) if label_key else obs.kind
                    print(t("runner.start_gate_midway", label=label), flush=True)
                    self.log("start-gate-midway", kind=obs.kind, frame=obs.path.name)
                return obs
            if obs.kind in {"title_screen", "daily_reset_dialog"}:
                print(t("runner.start_gate_title_login"), flush=True)
                self.log("start-gate-title-login", kind=obs.kind, frame=obs.path.name)
                return self._recover_from_reset_to_home(obs)
            if obs.kind == "start_dialog":
                cancel = find_line(obs.lines, "キャンセル", pick_bottom=True)
                if cancel is not None:
                    print(t("runner.start_gate_cancel_start_dialog"), flush=True)
                    self.log("start-gate-cancel-start-dialog", x=cancel.cx, y=cancel.cy, frame=obs.path.name)
                    self.client.tap(cancel.cx, cancel.cy)
                    time.sleep(1.0)
                    last_state = None
                    continue
            if obs.kind in {"story_pause_menu", "skip_confirm"}:
                print(t("runner.start_gate_skip_story"), flush=True)
                self.log("start-gate-skip-story", kind=obs.kind, frame=obs.path.name)
                if obs.kind == "skip_confirm":
                    self._confirm_user_stop_skip(obs)
                else:
                    self._skip_from_pause_menu(obs)
                self._user_stop_skip_used = False
                last_state = None
                continue
            if obs.kind == "unknown":
                frame_kind = classify_reading_frame(obs.image)
                if frame_kind in READING_KINDS:
                    print(t("runner.start_gate_skip_story"), flush=True)
                    self.log("start-gate-skip-story", kind=frame_kind, frame=obs.path.name)
                    self._skip_current_chapter(frame_kind=frame_kind)
                    self._user_stop_skip_used = False
                    last_state = None
                    continue
            if obs.kind != last_state:
                print(t("runner.start_gate_unsupported"), flush=True)
                self.log("start-gate-waiting", kind=obs.kind, frame=obs.path.name)
            last_state = obs.kind
            time.sleep(1.6)

    def _partial_events_count(self) -> int:
        touched = getattr(self, "_touched_events", None)
        completed = getattr(self, "_completed_event_titles", None)
        if not isinstance(touched, set) or not isinstance(completed, set):
            return 0
        return len(touched - completed)

    def _mark_event_completed(self, event_title: str) -> None:
        completed = getattr(self, "_completed_event_titles", None)
        if isinstance(completed, set) and event_title:
            completed.add(event_title)

    def _stop_outcome(
        self,
        reason: str,
        *,
        finished: bool,
        at_home: bool,
        skipped_current_chapter: bool = False,
    ) -> RunOutcome:
        if self.progress is None:
            raise StoryAutomationError(t("runner.err_no_progress_report"))
        self.progress.stop_reason = reason
        self.progress.finished = finished
        partial = self._partial_events_count()
        self._save_task(
            "run-finished",
            at_home=at_home,
            skipped_current_chapter=skipped_current_chapter,
            partial_events=partial,
            completion_rate=getattr(self, "_last_completion_rate", None),
        )
        return RunOutcome(
            completed_events=self.progress.completed_events,
            completed_chapters=self.progress.completed_chapters,
            stop_reason=reason,
            at_home=at_home,
            skipped_current_chapter=skipped_current_chapter,
            partial_events=partial,
            completion_rate=getattr(self, "_last_completion_rate", None),
        )

    def _conclude_at_list(self, reason: str, *, finished: bool) -> RunOutcome:
        """Finish a normal outcome which is already at the chapter list."""

        self.log("return-home-start", reason=reason)
        at_home = self._return_home_normally()
        self.log("return-home-done", at_home=at_home)
        return self._stop_outcome(reason, finished=finished, at_home=at_home)

    def _finish_safety(self, reason: str) -> RunOutcome:
        # Deliberately leave the phone where it is: a safety cap is not the
        # user's request to use the game's SKIP button.
        self.log("safety-stop-no-skip", safety=reason, active_target=self._active_target)
        return self._stop_outcome("safety_limit", finished=False, at_home=False)

    def _finish_after_user_stop(self) -> RunOutcome:
        """The only path allowed to press the game's SKIP, and only if in a story."""

        skipped, at_home = self._cleanup_after_user_stop()
        self._active_target = None
        if self.progress is not None and self.progress.goal_reached:
            # The goal was already confirmed when the user stopped during the
            # normal return-home tail. Do not erase a completed goal.
            return self._stop_outcome(
                "goal_reached",
                finished=True,
                at_home=at_home,
                skipped_current_chapter=skipped,
            )
        return self._stop_outcome(
            "user_stopped",
            finished=False,
            at_home=at_home,
            skipped_current_chapter=skipped,
        )

    def _settle_to_chapter_list(self) -> Observation:
        """After a normal read, wait for stable evidence that we returned to the list."""

        deadline = time.monotonic() + 28.0
        obs = self.observe("after-read")
        while True:
            self._check_user_stop()
            if obs.kind == "chapter_list":
                return obs
            if obs.kind == "maintenance_or_update":
                raise StoryAutomationError(t("runner.err_maintenance_short", path=obs.path))
            if obs.kind == "network_error_dialog":
                self._handle_network_error(obs)
                obs = self.observe("after-read-net-retry")
                continue
            if obs.kind in {"daily_reset_dialog", "title_screen"}:
                self._recover_from_reset_to_home(obs)
                raise _DailyResetRecovered
            if obs.kind == "reward":
                self._dismiss_reward(obs)
                obs = self.observe("after-read-reward")
                continue
            if classify_reading_frame(obs.image) in READING_KINDS:
                if getattr(self, "_allow_resume_on_story_settle", False):
                    raise _ResumeReadingAfterLongTransition
                raise StoryAutomationError(t("runner.err_read_still_story"))
            if time.monotonic() >= deadline:
                raise StoryAutomationError(t("runner.err_after_read_timeout", kind=obs.kind, path=obs.path))
            time.sleep(0.8)
            obs = self.observe("after-read-wait")

    def _confirm_chapter_without_rescan(self, choice: ChapterChoice) -> Observation | None:
        """Check the returned list frame only; never scroll or rescan here.

        The initial inventory is the event's roadmap.  After that, each read
        simply returns to its nearby row; the frame confirms that row turned
        into ``read``.  If it was skipped or is no longer visible, do not
        invent a completed chapter.
        """

        obs = self._settle_to_chapter_list()
        statuses = self._statuses_in_frame(obs)
        actual = statuses.get(choice.chapter)
        if actual == "read":
            self.log(
                "chapter-confirmation-seen",
                chapter=choice.chapter,
                expected_status=choice.expected_status,
                observed_after_read=actual,
                verification="current_frame_only_no_scan",
            )
            return obs
        if choice.continuous and actual is None:
            # Continuous reading from e.g. chapter 1 through chapter 8 returns
            # at the top of the list (chapters 8..4), so chapter 1 scrolled off
            # the bottom. Seeing higher-numbered chapters now unlocked and read
            # confirms continuous reading succeeded; _after_continuous_read_reenter
            # will verify the whole event on re-entry.
            higher_read = sorted(num for num, st in statuses.items() if num > choice.chapter and st == "read")
            if higher_read:
                self.log(
                    "chapter-confirmation-seen",
                    chapter=choice.chapter,
                    expected_status=choice.expected_status,
                    observed_after_read="scrolled_off_after_continuous_read",
                    higher_read_chapters=higher_read,
                    verification="continuous_higher_chapters_read",
                )
                return obs
        self.log(
            "chapter-confirmation-seen",
            chapter=choice.chapter,
            expected_status=choice.expected_status,
            observed_after_read=actual if actual is not None else "not_visible_in_current_frame",
            verification="current_frame_only_no_scan",
        )
        return None

    def _battery_status(self) -> tuple[int | None, float | None, bool | None, str | None]:
        client = getattr(self, "client", None)
        getter = getattr(client, "get_battery_info", None)
        if not callable(getter):
            return None, None, None, None
        percent, temp_c, is_charging = getter()
        return percent, temp_c, is_charging, format_battery_status(percent, temp_c, is_charging)

    def _is_low_battery(self) -> tuple[bool, str | None]:
        threshold = int(getattr(self, "min_battery_percent", 0))
        if threshold <= 0:
            return False, None
        percent, _temp_c, is_charging, text = self._battery_status()
        if percent is None:
            return False, text
        # Stop if critically low (<= 5%) even while plugged in, or <= threshold when discharging.
        if percent <= 5 or (not is_charging and percent <= threshold):
            return True, text
        return False, text

    def _notify_event_completed(self, *, finished_event: str, next_event: str | None) -> None:
        """Broadcast one completed event via Bark (with battery & temperature when available)."""
        layout = getattr(self, "layout", None)
        if self.progress is None or layout is None:
            return
        _pct, _temp, _chg, battery_text = self._battery_status()
        notify_event_completed(
            layout.work,
            finished_event=finished_event,
            next_event=next_event,
            goal_mode=str(self.progress.goal.mode),
            goal_count=self.progress.goal.count,
            completed_events=self.progress.completed_events,
            completed_chapters=self.progress.completed_chapters,
            partial_events=self._partial_events_count(),
            completion_rate=getattr(self, "_last_completion_rate", None),
            battery_text=battery_text,
            explicit_key=getattr(self, "bark_key", None),
        )

    def _after_continuous_read_reenter(
        self, previous_plan: ReadingPlan
    ) -> tuple[RunOutcome | None, ReadingPlan | None, Observation | None]:
        """Continuous reading can finish extra chapters, so verify on re-entry.

        We deliberately leave the event and filter again; that new entry is the
        only point where a fresh full inventory may happen.  If the filter
        brings the same event back, it was not complete and is not counted a
        second time.  If a different event comes back (or none does), the
        previous event is confirmed complete.
        """

        if self.progress is None:
            raise StoryAutomationError(t("runner.err_no_progress_yet"))
        self.log("leave-event-after-continuous-read", event_title=previous_plan.event_title)
        if self.apply_unread_filter_and_enter():
            new_plan, new_obs = self._scan_inventory()
            if new_plan.event_title == previous_plan.event_title:
                if not new_plan.unread_chapters and not new_plan.skip_chapters:
                    if new_plan.locked_chapters:
                        # Remaining chapter(s) are condition-locked; let _run_goal defer cleanly.
                        self._record_read_progress_and_check_unlocks(previous_plan.event_title)
                        return None, new_plan, new_obs
                    self.progress.completed_events += 1
                    self._mark_event_completed(previous_plan.event_title)
                    self._record_read_progress_and_check_unlocks(previous_plan.event_title)
                    self._save_task(
                        "event-confirmed",
                        event_title=previous_plan.event_title,
                        verification="reentered_event_has_no_unread_or_skip",
                        partial_events=self._partial_events_count(),
                    )
                    self._notify_event_completed(finished_event=previous_plan.event_title, next_event=None)
                    if self.progress.goal_reached:
                        self.log("goal-reached", goal=self.progress.goal.label)
                        return self._conclude_at_list("goal_reached", finished=True), None, None
                    return None, new_plan, new_obs
                self.log(
                    "same-event-returned-after-continuous",
                    event_title=new_plan.event_title,
                    queue=list(new_plan.queue),
                )
                return None, new_plan, new_obs
            self.progress.completed_events += 1
            self._mark_event_completed(previous_plan.event_title)
            self._record_read_progress_and_check_unlocks(previous_plan.event_title)
            self._save_task(
                "event-confirmed",
                event_title=previous_plan.event_title,
                verification="next_entry_had_different_title",
                partial_events=self._partial_events_count(),
            )
            self._notify_event_completed(
                finished_event=previous_plan.event_title,
                next_event=None if self.progress.goal_reached else new_plan.event_title,
            )
            if self.progress.goal_reached:
                self.log("goal-reached", goal=self.progress.goal.label)
                return self._conclude_at_list("goal_reached", finished=True), None, None
            return None, new_plan, new_obs

        self.progress.completed_events += 1
        self._mark_event_completed(previous_plan.event_title)
        self._record_read_progress_and_check_unlocks(previous_plan.event_title)
        self._save_task(
            "event-confirmed",
            event_title=previous_plan.event_title,
            verification="filter_empty_after_leaving_event",
            partial_events=self._partial_events_count(),
        )
        self._notify_event_completed(finished_event=previous_plan.event_title, next_event=None)
        if self.progress.goal_reached:
            self.log("goal-reached", goal=self.progress.goal.label)
            return self._conclude_at_list("goal_reached", finished=True), None, None
        return self._conclude_at_list("no_available_content", finished=True), None, None

    def _run_goal(self, plan: ReadingPlan, snapshot_obs: Observation) -> RunOutcome:
        assert self.progress is not None
        while True:
            self.plan = plan
            self._check_user_stop()
            if self._safety_limit_reached():
                return self._finish_safety("time_limit")
            low_batt, batt_text = self._is_low_battery()
            if low_batt:
                self.log(
                    "low-battery-stop",
                    threshold=self.min_battery_percent,
                    battery=batt_text,
                )
                print(
                    t("runner.low_battery_stop", battery=batt_text or t("runner.low_battery_fallback")),
                    flush=True,
                )
                return self._conclude_at_list("low_battery", finished=False)
            choice = choose_next_chapter(
                skip_chapters=plan.skip_chapters,
                unread_chapters=plan.unread_chapters,
                goal=self.progress.goal,
            )
            if choice is None:
                if plan.locked_chapters:
                    # Event has only condition-locked chapters: probe tooltip, defer
                    # in memory for this run only, and NEVER count as completed.
                    dep = self._probe_locked_dependency(snapshot_obs, plan)
                    dep_key = _norm_event_key(plan.event_title)
                    if dep_key:
                        if not hasattr(self, "_deferred_locked_events"):
                            self._deferred_locked_events = {}
                        self._deferred_locked_events[dep_key] = dep
                    self.log(
                        "event-locked-deferred",
                        event_title=plan.event_title,
                        condition=dep.raw_condition,
                        prerequisite=dep.prerequisite_title,
                        prerequisite_chapter=dep.prerequisite_chapter,
                        is_story_dependency=dep.is_story_dependency,
                    )
                    if dep.raw_condition:
                        print(
                            t(
                                "runner.event_locked_deferred",
                                title=plan.event_title,
                                condition=dep.raw_condition,
                            ),
                            flush=True,
                        )
                    else:
                        print(t("runner.event_locked_deferred_unknown", title=plan.event_title), flush=True)
                    if not self.apply_unread_filter_and_enter():
                        self.log("no-available-content", goal=self.progress.goal.label)
                        return self._conclude_at_list("no_available_content", finished=True)
                    plan, snapshot_obs = self._scan_inventory()
                    continue

                finished_title = plan.event_title
                # If this completed event alone satisfies an events-count goal,
                # confirm immediately without unnecessarily entering the next event.
                if (
                    str(self.progress.goal.mode) == "events"
                    and self.progress.completed_events + 1 >= self.progress.goal.count
                ):
                    self.progress.completed_events += 1
                    self._mark_event_completed(finished_title)
                    self._record_read_progress_and_check_unlocks(finished_title)
                    self._save_task(
                        "event-confirmed",
                        event_title=finished_title,
                        verification="inventory_queue_exhausted",
                        partial_events=self._partial_events_count(),
                    )
                    self._notify_event_completed(finished_event=finished_title, next_event=None)
                    self.log("goal-reached", goal=self.progress.goal.label)
                    return self._conclude_at_list("goal_reached", finished=True)

                # Otherwise (including chapters-count goal not yet satisfied,
                # events-count goal with more events remaining, or infinite 'all'),
                # seamlessly leave and switch to the next unread event.
                self._record_read_progress_and_check_unlocks(finished_title)
                self.log(
                    "next-event-search",
                    finished_event=finished_title,
                    completed_events=self.progress.completed_events,
                    completed_chapters=self.progress.completed_chapters,
                )
                if not self.apply_unread_filter_and_enter():
                    self.progress.completed_events += 1
                    self._mark_event_completed(finished_title)
                    self._save_task(
                        "event-confirmed",
                        event_title=finished_title,
                        verification="inventory_queue_exhausted_no_next_event",
                        partial_events=self._partial_events_count(),
                    )
                    self._notify_event_completed(finished_event=finished_title, next_event=None)
                    if self.progress.goal_reached:
                        self.log("goal-reached", goal=self.progress.goal.label)
                        return self._conclude_at_list("goal_reached", finished=True)
                    self.log("no-available-content", goal=self.progress.goal.label)
                    return self._conclude_at_list("no_available_content", finished=True)

                new_plan, new_obs = self._scan_inventory()
                self.progress.completed_events += 1
                self._mark_event_completed(finished_title)
                self._save_task(
                    "event-confirmed",
                    event_title=finished_title,
                    verification="inventory_queue_exhausted_switched_event",
                    partial_events=self._partial_events_count(),
                )
                self._notify_event_completed(
                    finished_event=finished_title,
                    next_event=None if self.progress.goal_reached else new_plan.event_title,
                )
                if self.progress.goal_reached:
                    self.log("goal-reached", goal=self.progress.goal.label)
                    return self._conclude_at_list("goal_reached", finished=True)
                plan, snapshot_obs = new_plan, new_obs
                continue

            result = self._start_chosen_chapter(choice, snapshot_obs)
            if result is None:
                raise StoryAutomationError(t("runner.err_target_status_changed"))
            resume_attempts = 0
            max_resume_attempts = 8
            while True:
                if result.status == "user_stop":
                    raise _UserStopRequested
                if result.status in {"time_limit", "tap_limit"}:
                    self.log("read-stopped-by-safety", status=result.status, chapter=choice.chapter)
                    return self._finish_safety(result.status)
                if result.status not in {"left_story", "left_story_unknown"}:
                    raise StoryAutomationError(
                        t("runner.err_read_unverified_status", status=result.status, path=result.screenshot)
                    )
                can_resume = (
                    result.status in {"left_story_unknown", "left_story"}
                    and resume_attempts < max_resume_attempts
                )
                self._allow_resume_on_story_settle = can_resume
                try:
                    confirmed_frame = self._confirm_chapter_without_rescan(choice)
                    break
                except _ResumeReadingAfterLongTransition:
                    resume_attempts += 1
                    resume_start = result.last_chapter or choice.chapter
                    max_ch = max(plan.chapters) if plan.chapters else None
                    self.log(
                        "read-resumed-after-long-transition",
                        attempt=resume_attempts,
                        chapter=resume_start,
                    )
                    result = self.read_until_not_story(
                        continuous=choice.continuous,
                        start_chapter=resume_start,
                        event_title=plan.event_title,
                        max_chapter=max_ch,
                    )
                finally:
                    self._allow_resume_on_story_settle = False
            if confirmed_frame is None:
                self.log("target-not-confirmed-after-normal-return", chapter=choice.chapter)
                # Leave phone untouched at the exact screen so the user can inspect the cause.
                return self._stop_outcome("target_not_confirmed", finished=False, at_home=False)
            chapters_advanced = 1
            if (
                choice.continuous
                and isinstance(result.last_chapter, int)
                and result.last_chapter > choice.chapter
            ):
                chapters_advanced = result.last_chapter - choice.chapter + 1
            self.progress.completed_chapters += chapters_advanced
            self._record_read_progress_and_check_unlocks(plan.event_title)
            touched = getattr(self, "_touched_events", None)
            if isinstance(touched, set) and plan.event_title:
                touched.add(plan.event_title)
            plan.consume(choice.chapter)
            event_fully_cleared = (
                not choice.continuous and not plan.unread_chapters and not plan.skip_chapters
            )
            if event_fully_cleared and self.progress.goal_reached:
                self.progress.completed_events += 1
                self._mark_event_completed(plan.event_title)
            self._save_task(
                "chapter-confirmed",
                chapter=choice.chapter,
                end_chapter=result.last_chapter,
                continuous=choice.continuous,
                was_status=choice.expected_status,
                verification="current_frame_only_no_scan",
                partial_events=self._partial_events_count(),
            )
            self._active_target = None
            snapshot_obs = confirmed_frame
            if self.progress.goal_reached:
                if event_fully_cleared:
                    self._save_task(
                        "event-confirmed",
                        event_title=plan.event_title,
                        verification="no_unread_or_skip_remaining",
                        partial_events=self._partial_events_count(),
                    )
                    self._notify_event_completed(finished_event=plan.event_title, next_event=None)
                self.log("goal-reached", goal=self.progress.goal.label)
                return self._conclude_at_list("goal_reached", finished=True)
            if choice.continuous:
                outcome, new_plan, new_obs = self._after_continuous_read_reenter(plan)
                if outcome is not None:
                    return outcome
                if new_plan is None or new_obs is None:
                    raise StoryAutomationError(t("runner.err_continuous_missing_plan"))
                plan, snapshot_obs = new_plan, new_obs

    # ---------- normal return and the one user-stop SKIP exception ----------
    def _return_home_normally(self) -> bool:
        """Go back through normal back buttons only; never presses game SKIP."""

        quiet_unknown = 0
        story_hits = 0
        for _ in range(50):
            self._check_user_stop()
            obs = self.observe("return-home")
            self.log("return-home-state", kind=obs.kind, frame=obs.path.name)
            if obs.kind == "home":
                return True
            if obs.kind == "maintenance_or_update":
                self.log("return-home-maintenance-stop", frame=obs.path.name)
                return False
            if obs.kind == "network_error_dialog":
                try:
                    self._handle_network_error(obs)
                except StoryAutomationError:
                    return False
                quiet_unknown = 0
                story_hits = 0
                continue
            if obs.kind in {"daily_reset_dialog", "title_screen"}:
                try:
                    self._recover_from_reset_to_home(obs)
                    return True
                except StoryAutomationError:
                    return False
            if obs.kind == "reward":
                self._dismiss_reward(obs)
                quiet_unknown = 0
                story_hits = 0
                continue
            if obs.kind == "notice_dialog":
                self._dismiss_notice_dialog(obs)
                quiet_unknown = 0
                story_hits = 0
                continue
            if obs.kind in {"chapter_list", "event_list", "story_menu"}:
                self._check_user_stop()
                self.client.tap(*back_button_pos(obs.image))
                time.sleep(1.4)
                quiet_unknown = 0
                story_hits = 0
                continue
            if obs.kind in {"filter_dialog", "start_dialog", "download_dialog"}:
                self._check_user_stop()
                cancel = find_line(obs.lines, "キャンセル")
                if cancel is None:
                    self.log("return-home-cannot-cancel", kind=obs.kind)
                    return False
                self.client.tap(cancel.cx, cancel.cy)
                self.log("return-home-cancel", kind=obs.kind)
                time.sleep(1.1)
                quiet_unknown = 0
                story_hits = 0
                continue
            if obs.kind in {"skip_confirm", "story_pause_menu"}:
                self.log("return-home-wont-use-skip-menu", kind=obs.kind)
                return False
            # Only check the pixel story classifier when OCR did not recognize a
            # known menu, and require two consecutive hits so a single fade-in
            # frame from the loading comic to the home screen is not misread.
            frame_kind = classify_reading_frame(obs.image)
            if frame_kind in READING_KINDS:
                story_hits += 1
                if story_hits >= 2:
                    self.log("return-home-blocked-by-story", frame=frame_kind)
                    return False
                self.log("return-home-possible-story-recheck", frame=frame_kind)
                time.sleep(0.8)
                continue
            story_hits = 0
            # Loading/animation frames get time to settle. Do not repeat a
            # navigation tap against an unrecognized screen.
            quiet_unknown += 1
            if quiet_unknown >= 10:
                self.log("return-home-unknown-timeout", last_kind=obs.kind)
                return False
            time.sleep(0.9)
        self.log("return-home-too-many-steps")
        return False

    def _confirm_user_stop_skip(self, obs: Observation | None = None) -> None:
        """Confirm the already-open SKIP dialog; used only during user-stop cleanup."""

        self._user_stop_skip_used = True
        self.log("user-stop-skip-confirm-start", chapter=self._active_target)
        screen_size = getattr(self, "_screen_size", TARGET_SIZE)
        confirm_pos = (
            skip_confirm_button_pos(obs.image.size, obs.lines)
            if obs is not None
            else skip_confirm_button_pos(screen_size, [])
        )
        for attempt in range(1, 3):
            self.client.tap(*confirm_pos)
            self.log("user-stop-skip-confirm-tap", attempt=attempt, x=confirm_pos[0], y=confirm_pos[1])
            tapped_at = time.monotonic()
            deadline = tapped_at + 40.0
            retry = False
            while time.monotonic() < deadline:
                time.sleep(0.65)
                next_obs = self.observe("after-user-stop-skip-confirm")
                if next_obs.kind == "chapter_list":
                    self.log("user-stop-skip-finished", frame=next_obs.path.name)
                    return
                if next_obs.kind == "reward":
                    after_reward = self._dismiss_reward(next_obs)
                    if after_reward.kind == "chapter_list":
                        self.log("user-stop-skip-finished", frame=after_reward.path.name)
                        return
                    deadline = max(deadline, time.monotonic() + 20.0)
                    continue
                if next_obs.kind == "skip_confirm" and time.monotonic() - tapped_at >= 2.4:
                    # A missed animation-frame tap was observed before. Retry
                    # only while the confirmation itself is still on screen.
                    confirm_pos = skip_confirm_button_pos(next_obs.image.size, next_obs.lines)
                    if attempt == 1:
                        self.log("user-stop-skip-confirm-visible-retry")
                        retry = True
                    break
            if not retry:
                break
        raise StoryAutomationError(t("runner.err_user_stop_skip_failed"))

    def _skip_from_pause_menu(self, obs: Observation | None = None) -> None:
        screen_size = getattr(self, "_screen_size", TARGET_SIZE)
        skip_pos = (
            pause_menu_skip_pos(obs.image.size, obs.lines)
            if obs is not None
            else pause_menu_skip_pos(screen_size, [])
        )
        self.log("user-stop-skip-button-tap", x=skip_pos[0], y=skip_pos[1])
        self.client.tap(*skip_pos)
        confirm_obs = self._wait_kind({"skip_confirm"}, "user-stop-skip-confirmation", timeout=6.0)
        self._confirm_user_stop_skip(confirm_obs)

    def _advance_narration_for_user_stop(self) -> bool:
        """Reach the normal dialogue UI so the authorized SKIP menu can be used.

        The wide narration picture has no visible three-dot button. Normal
        safe-centre taps are the already verified way to advance it. If the
        chapter ends before the normal UI appears, no game SKIP is needed.
        """

        self.log("user-stop-narration-advance-start")
        lock = threading.Lock()
        shared: dict[str, Any] = {"kind": "narration", "error": None}
        watch_stop = threading.Event()

        def watch() -> None:
            while not watch_stop.is_set():
                try:
                    kind = classify_reading_frame(self.client.screenshot())
                    with lock:
                        shared["kind"] = kind
                except Exception as exc:  # noqa: BLE001 - handled in the tapping thread
                    with lock:
                        shared["error"] = f"{type(exc).__name__}: {exc}"
                    return

        watcher = threading.Thread(target=watch, name="shizuku-wizard-user-stop-narration-watch", daemon=True)
        watcher.start()
        taps = 0
        started = time.monotonic()
        next_tap = started
        try:
            while taps < 300 and time.monotonic() - started < 150.0:
                with lock:
                    kind = str(shared["kind"])
                    error = shared["error"]
                if error:
                    self.log("user-stop-narration-watch-error", error=error)
                    return False
                if kind == "story":
                    self.log("user-stop-narration-advance-reached-story", taps=taps)
                    return True
                if kind == "other_button":
                    self.log("user-stop-narration-advance-left-story", taps=taps)
                    return False
                now = time.monotonic()
                if now >= next_tap:
                    taps += 1
                    self.client.tap(*safe_story_tap(self._screen_size))
                    next_tap = max(next_tap + READ_INTERVAL, time.monotonic() + READ_INTERVAL)
                    if taps % 20 == 0:
                        self.log(
                            "user-stop-narration-advance-progress",
                            taps=taps,
                            kind=kind,
                            elapsed=round(time.monotonic() - started, 1),
                        )
                else:
                    time.sleep(min(0.03, max(0.0, next_tap - now)))
            self.log("user-stop-narration-advance-timeout", taps=taps)
            return False
        finally:
            watch_stop.set()
            watcher.join(timeout=4.0)

    def _skip_current_chapter(self, *, frame_kind: str = "story") -> None:
        """Authorized only for an explicit user stop while this run is in a story."""

        if frame_kind == "narration":
            # Opening narration really has no visible three-dot control in
            # the saved 2388x1080 frames. Reach normal dialogue first.
            if not self._advance_narration_for_user_stop():
                return
        self.log("user-stop-skip-story-menu-tap", chapter=self._active_target)
        self.client.tap(*story_menu_button_pos(self.client.screenshot()))
        obs = self._wait_kind(
            {"story_pause_menu", "skip_confirm", "chapter_list"},
            "user-stop-story-menu",
            timeout=8.0,
        )
        if obs.kind == "chapter_list":
            self.log("user-stop-story-already-left")
            return
        if obs.kind == "skip_confirm":
            self._confirm_user_stop_skip(obs)
            return
        self._skip_from_pause_menu()

    def _cleanup_after_user_stop(self) -> tuple[bool, bool]:
        """Return (used_game_skip, reached_home) for an explicit user stop.

        Normal reading can never call this with the cleanup flag set. Only
        here may the game's own SKIP menu be used, and only after the actual
        current screen is recognized as an in-story dialogue or its pause
        menu. Unknown screens/errors simply stop without inventing a skip.
        """

        skipped = self._user_stop_skip_used
        self._in_user_cleanup = True
        self.log("user-stop-cleanup-start", active_target=self._active_target)
        try:
            deadline = time.monotonic() + 15.0
            while time.monotonic() < deadline:
                if self._active_target is not None:
                    frame_kind = classify_reading_frame(self.client.screenshot())
                    if frame_kind in READING_KINDS:
                        self._skip_current_chapter(frame_kind=frame_kind)
                        skipped = self._user_stop_skip_used
                        break
                obs = self.observe("user-stop-location")
                self.log("user-stop-location", kind=obs.kind, frame=obs.path.name)
                if obs.kind in {"title_screen", "daily_reset_dialog"}:
                    return skipped, False
                if obs.kind == "story_pause_menu":
                    self._skip_from_pause_menu(obs)
                    skipped = self._user_stop_skip_used
                    break
                if obs.kind == "skip_confirm":
                    self._confirm_user_stop_skip(obs)
                    skipped = self._user_stop_skip_used
                    break
                if obs.kind in {"chapter_list", "event_list", "story_menu", "home"}:
                    break
                if obs.kind == "reward":
                    self._dismiss_reward(obs)
                    continue
                if obs.kind in {"filter_dialog", "start_dialog", "download_dialog"}:
                    cancel = find_line(obs.lines, "キャンセル")
                    if cancel is not None:
                        self.client.tap(cancel.cx, cancel.cy)
                        self.log("user-stop-cancel-dialog", kind=obs.kind)
                        time.sleep(1.0)
                        continue
                    self.log("user-stop-dialog-no-cancel", kind=obs.kind)
                    return skipped, False
                frame_kind = classify_reading_frame(obs.image)
                if obs.kind == "unknown" and frame_kind in READING_KINDS:
                    # The one authorized exception: user asked to stop while
                    # the program was in a chapter, so leave via game SKIP.
                    self._skip_current_chapter(frame_kind=frame_kind)
                    skipped = self._user_stop_skip_used
                    break
                # A transition or loading screen gets time to settle without
                # any click; then look again.
                time.sleep(0.8)
            else:
                self.log("user-stop-location-unknown-timeout")
                return skipped, False
            at_home = self._return_home_normally()
            self.log("user-stop-cleanup-done", used_game_skip=skipped, at_home=at_home)
            return skipped, at_home
        except Exception as exc:  # noqa: BLE001 - always report cleanup failure to the user
            self.log(
                "user-stop-cleanup-failed",
                error=f"{type(exc).__name__}: {exc}",
                used_game_skip=self._user_stop_skip_used,
            )
            return self._user_stop_skip_used, False
        finally:
            self._in_user_cleanup = False

    def _apply_display_overrides_for_read(self) -> None:
        """Enforce 30-minute screen timeout and optional anti-burn-in minimum brightness."""
        get_timeout = getattr(self.client, "get_screen_off_timeout", None)
        set_timeout = getattr(self.client, "set_screen_off_timeout", None)
        if callable(get_timeout) and callable(set_timeout):
            cur_timeout = get_timeout()
            if cur_timeout != READING_SCREEN_TIMEOUT_MS:
                if set_timeout(READING_SCREEN_TIMEOUT_MS):
                    if self._manage_timeout and cur_timeout is not None and cur_timeout > 0:
                        self._saved_timeout_ms = cur_timeout
                    self.log(
                        "display-timeout-set",
                        timeout_ms=READING_SCREEN_TIMEOUT_MS,
                        previous_ms=cur_timeout,
                    )
                else:
                    print(t("runner.hint_timeout_perm"), flush=True)

        if self.dim_screen and callable(getattr(self.client, "get_screen_brightness", None)):
            snapshot, ok = apply_reading_brightness(self.client)
            if ok and snapshot is not None:
                self._saved_brightness = snapshot
                self.log(
                    "display-brightness-dimmed",
                    previous_brightness=snapshot.brightness,
                    previous_mode=snapshot.brightness_mode,
                )
            else:
                print(t("runner.hint_brightness_perm"), flush=True)

    def _restore_display_overrides_after_read(self) -> None:
        """Idempotently restore brightness (always) and timeout (when standalone CLI)."""
        with self._display_restore_lock:
            saved_brightness = self._saved_brightness
            self._saved_brightness = None
            saved_timeout = self._saved_timeout_ms if self._manage_timeout else None
            self._saved_timeout_ms = None

        if saved_brightness is not None:
            try:
                ok = restore_reading_brightness(self.client, saved_brightness)
                self.log(
                    "display-brightness-restored",
                    ok=ok,
                    brightness=saved_brightness.brightness,
                    mode=saved_brightness.brightness_mode,
                )
            except Exception:  # noqa: BLE001 - never fail cleanup on exit
                pass

        if saved_timeout is not None:
            set_timeout = getattr(self.client, "set_screen_off_timeout", None)
            if callable(set_timeout):
                try:
                    ok = bool(set_timeout(saved_timeout))
                    self.log(
                        "display-timeout-restored",
                        ok=ok,
                        timeout_ms=saved_timeout,
                        label=format_timeout_label(saved_timeout),
                    )
                except Exception:  # noqa: BLE001
                    pass

    def run(self, goal: ReadingGoal) -> RunOutcome:
        """Run one new goal from a recognized safe screen.

        Every launch starts a new task; there is no resume command. A local
        progress file records confirmed counts for reporting and inspection.
        """

        self.progress = TaskProgress.new(device=self.client.serial, goal=goal)
        self.goal = goal
        self.progress.finished = False
        self.progress.stop_reason = None
        self.log(
            "run-start",
            serial=self.client.serial,
            goal_mode=str(goal.mode),
            goal_count=goal.count,
        )
        self._save_task("task-active")
        self.client.start()
        atexit.register(self._restore_display_overrides_after_read)
        outcome: RunOutcome | None = None
        try:
            self._preflight_device_check()
            self._wait_for_home_at_start()
            self._apply_display_overrides_for_read()
            low_batt, batt_text = self._is_low_battery()
            if low_batt:
                self.log(
                    "low-battery-stop-before-start", threshold=self.min_battery_percent, battery=batt_text
                )
                print(
                    t("runner.low_battery_before_start", battery=batt_text or t("runner.low_battery_fallback")),
                    flush=True,
                )
                outcome = self._conclude_at_list("low_battery", finished=False)
                return outcome
            while True:
                try:
                    if not self.apply_unread_filter_and_enter():
                        self.log("no-available-content", goal=goal.label)
                        outcome = self._conclude_at_list("no_available_content", finished=True)
                        return outcome
                    plan, snapshot_obs = self._scan_inventory()
                    outcome = self._run_goal(plan, snapshot_obs)
                    return outcome
                except _DailyResetRecovered:
                    self._active_target = None
                    self.plan = None
                    self.log("daily-reset-continuing-goal", goal=goal.label)
                    continue
        except _UserStopRequested:
            outcome = self._finish_after_user_stop()
            return outcome
        except Exception as exc:
            # Leave counts untouched, but make the safe stop visible in the
            # local progress file. Device/OCR errors are still raised to the CLI.
            if self.progress.stop_reason is None:
                self.progress.stop_reason = "error"
                try:
                    self._save_task("task-stopped-error", error=str(exc))
                except StoryAutomationError:
                    pass
            raise
        finally:
            try:
                atexit.unregister(self._restore_display_overrides_after_read)
            except Exception:  # noqa: BLE001
                pass
            self._restore_display_overrides_after_read()
            if outcome is not None:
                _pct, _temp, _chg, final_batt = self._battery_status()
                outcome.battery_text = final_batt
                if self.sleep_on_complete and outcome.stop_reason in {
                    "goal_reached",
                    "no_available_content",
                    "low_battery",
                }:
                    sleep_fn = getattr(self.client, "return_to_launcher_and_sleep", None)
                    if callable(sleep_fn) and sleep_fn():
                        outcome.slept_after_finish = True
                        self.log("post-run-sleep", stop_reason=outcome.stop_reason)
            prune_old_run_dirs(self.layout.work / "runs", keep_recent=MAX_RETAINED_RUN_DIRS)
