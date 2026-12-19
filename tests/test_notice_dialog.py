"""Tests for in-game お知らせ notice popup detection and close-button locating."""

from __future__ import annotations

from pathlib import Path

from PIL import Image

from shizuku_wizard.ocr_runtime import OcrLine
from shizuku_wizard.screen_layout import notice_close_button_pos, skip_confirm_button_pos
from shizuku_wizard.story_runner import Observation


def _line(text: str, x: int, y: int, w: int = 80, h: int = 36) -> OcrLine:
    return OcrLine(text=text, score=0.99, x=x, y=y, w=w, h=h)


def test_observation_detects_notice_dialog() -> None:
    img = Image.new("RGB", (2388, 1080), (240, 240, 245))
    lines = [
        _line("お知らせ", 452, 38, 177, 41),
        _line("一覧", 980, 46, 64, 36),
        _line("不具合", 1330, 46, 80, 36),
        _line("関連サイト", 1670, 46, 124, 36),
        _line("X", 1938, 45, 30, 36),
    ]
    obs = Observation(image=img, lines=lines, path=Path("notice.png"))
    assert obs.kind == "notice_dialog"


def test_notice_close_button_pos_prefers_ocr_x_and_fallbacks() -> None:
    size = (2388, 1080)
    # 1) Direct OCR X hit
    lines_with_x = [
        _line("お知らせ", 452, 38, 177, 41),
        _line("関連サイト", 1670, 46, 124, 36),
        _line("X", 1938, 45, 30, 36),
    ]
    assert notice_close_button_pos(size, lines_with_x) == (1953, 63)

    # 2) Fallback anchored from 関連サイト when X is missed
    lines_no_x = [
        _line("お知らせ", 452, 38, 177, 41),
        _line("関連サイト", 1670, 46, 124, 36),
    ]
    tx, ty = notice_close_button_pos(size, lines_no_x)
    assert 1920 <= tx <= 1990 and 50 <= ty <= 80

    # 3) Pure geometric 16:9 safe-area fallback
    gx, gy = notice_close_button_pos(size, [])
    assert 1920 <= gx <= 1990 and 50 <= gy <= 80


def test_continuous_skip_confirm_dialog_and_return_to_list_button() -> None:
    img = Image.new("RGB", (2388, 1080), (40, 40, 50))
    lines = [
        _line("キャンセル", 862, 619, 80, 36),
        _line("ストーリーをスキップしてー覧に戻りますか？", 980, 483, 418, 36),
        _line("次を読む", 1152, 619, 80, 36),
        _line("一覧に戻る", 1444, 618, 80, 36),
        # Background pause menu items must not steal classification or tap target
        _line("スキップ", 2077, 431, 80, 36),
        _line("オート", 2070, 222, 80, 36),
        _line("しおり", 2069, 91, 80, 36),
        _line("連続再生", 2087, 327, 80, 36),
        _line("早送り", 2070, 536, 80, 36),
        _line("非表示", 1989, 666, 80, 36),
        _line("ログ", 2132, 663, 80, 36),
    ]
    obs = Observation(image=img, lines=lines, path=Path("skip_continuous.png"))
    assert obs.kind == "skip_confirm"
    assert skip_confirm_button_pos(img.size, lines) == (1484, 636)

    # Fallback anchored from 次を読む if 一覧に戻る is missed by OCR
    lines_no_return = [line for line in lines if line.text != "一覧に戻る"]
    fx, fy = skip_confirm_button_pos(img.size, lines_no_return)
    assert 1460 <= fx <= 1510 and 620 <= fy <= 650


def test_configure_start_dialog_skips_checkbox_on_last_chapter() -> None:
    import threading
    from unittest.mock import patch

    from shizuku_wizard.story_runner import StoryAutomation

    img = Image.new("RGB", (2388, 1080), (242, 242, 248))
    last_chapter_lines = [
        _line("ボイスデータをダウンロードして、ストーリーを読みますか？", 780, 250, 816, 38),
        _line("ボイスなし」およそ1MB", 980, 358, 318, 36),
        _line("キャンセル", 862, 791, 80, 36),
        _line("ボイスなし", 1151, 791, 80, 36),
        _line("ボイスあり", 1438, 791, 80, 36),
    ]
    start_obs = Observation(image=img, lines=last_chapter_lines, path=Path("last_chapter.png"))
    story_obs = Observation(image=img, lines=[], path=Path("in_story.png"))

    taps: list[tuple[int, int]] = []
    logs: list[str] = []

    class _FakeClient:
        def tap(self, x: int, y: int) -> None:
            taps.append((x, y))

    runner = object.__new__(StoryAutomation)
    runner.client = _FakeClient()  # type: ignore[assignment]
    runner.manual_stop = threading.Event()
    runner.stop_file = None
    runner._in_user_cleanup = False
    runner._stop_notice_logged = False
    runner.log = lambda event, **_kw: logs.append(event)  # type: ignore[method-assign]
    runner._wait_kind = lambda _wanted, _label, timeout=12.0: start_obs  # type: ignore[method-assign]
    runner.observe = lambda _label: story_obs  # type: ignore[method-assign]

    with patch("shizuku_wizard.story_runner.time.sleep"):
        result = runner.configure_start_dialog(desired_continuous=True)

    assert result is story_obs
    assert "start-dialog-no-checkbox" in logs
    # Must tap ONLY the bottom ボイスなし button, never a nonexistent checkbox
    assert taps == [(1191, 809)]


def test_start_gate_skips_when_already_reading_and_returns_chapter_list() -> None:
    import threading
    from unittest.mock import patch

    from shizuku_wizard.story_runner import StoryAutomation

    img = Image.new("RGB", (2388, 1080), (40, 40, 50))
    story_obs = Observation(image=img, lines=[], path=Path("in_story.png"))
    chapter_obs = Observation(
        image=img,
        lines=[_line("第1話", 1400, 300, 80, 36)],
        path=Path("chapter_list.png"),
    )
    seq = iter([story_obs, chapter_obs])
    skipped: list[str] = []

    class _FakeClient:
        def screenshot(self) -> Image.Image:
            return img

    runner = object.__new__(StoryAutomation)
    runner.client = _FakeClient()  # type: ignore[assignment]
    runner.manual_stop = threading.Event()
    runner.stop_file = None
    runner.max_minutes = 0.0
    runner.started = 0.0
    runner._in_user_cleanup = False
    runner._stop_notice_logged = False
    runner._user_stop_skip_used = False
    runner.log = lambda *_a, **_kw: None  # type: ignore[method-assign]
    runner.observe = lambda _label: next(seq)  # type: ignore[method-assign]
    runner._skip_current_chapter = lambda *, frame_kind="story": skipped.append(frame_kind)  # type: ignore[method-assign]

    with patch("shizuku_wizard.story_runner.classify_reading_frame", return_value="story"):
        out = runner._wait_for_home_at_start()

    assert skipped == ["story"]
    assert out is chapter_obs
    assert runner._user_stop_skip_used is False


def test_start_gate_cancels_start_dialog_and_returns_chapter_list() -> None:
    import threading
    from unittest.mock import patch

    from shizuku_wizard.story_runner import StoryAutomation

    img = Image.new("RGB", (2388, 1080), (240, 240, 245))
    start_dialog_obs = Observation(
        image=img,
        lines=[
            _line("ボイスデータをダウンロードして、ストーリーを読みますか？", 780, 250, 816, 38),
            _line("キャンセル", 862, 791, 80, 36),
            _line("ボイスなし", 1151, 791, 80, 36),
        ],
        path=Path("start_dialog.png"),
    )
    chapter_obs = Observation(
        image=img,
        lines=[_line("第16話", 1400, 300, 80, 36)],
        path=Path("chapter_list.png"),
    )
    seq = iter([start_dialog_obs, chapter_obs])
    taps: list[tuple[int, int]] = []

    class _FakeClient:
        def screenshot(self) -> Image.Image:
            return img

        def tap(self, x: int, y: int) -> None:
            taps.append((x, y))

    runner = object.__new__(StoryAutomation)
    runner.client = _FakeClient()  # type: ignore[assignment]
    runner.manual_stop = threading.Event()
    runner.stop_file = None
    runner.max_minutes = 0.0
    runner.started = 0.0
    runner._in_user_cleanup = False
    runner._stop_notice_logged = False
    runner._user_stop_skip_used = False
    runner.log = lambda *_a, **_kw: None  # type: ignore[method-assign]
    runner.observe = lambda _label: next(seq)  # type: ignore[method-assign]

    with patch("shizuku_wizard.story_runner.time.sleep"):
        out = runner._wait_for_home_at_start()

    assert taps == [(902, 809)]
    assert out is chapter_obs


def test_read_until_not_story_raises_on_stuck_identical_screen() -> None:
    import tempfile
    import threading
    from unittest.mock import patch

    import pytest

    from shizuku_wizard.story_runner import StoryAutomation, StoryAutomationError

    static_img = Image.new("RGB", (2388, 1080), (60, 80, 100))

    class _FakeClient:
        def screenshot(self) -> Image.Image:
            return static_img

        def tap(self, _x: int, _y: int) -> None:
            pass

    with tempfile.TemporaryDirectory() as tmp:
        runner = object.__new__(StoryAutomation)
        runner.client = _FakeClient()  # type: ignore[assignment]
        runner.manual_stop = threading.Event()
        runner.stop_file = None
        runner.max_minutes = 0.0
        runner.max_taps_per_read = 0
        runner.started = 0.0
        runner._in_user_cleanup = False
        runner._stop_notice_logged = False
        runner._screen_size = (2388, 1080)
        runner._frame_no = 0
        runner.run_dir = Path(tmp)
        runner.stuck_screen_timeout = 0.25  # fast timeout for unit test
        events: list[str] = []
        runner.log = lambda event, **_kw: events.append(event)  # type: ignore[method-assign]

        with (
            patch("shizuku_wizard.story_runner.classify_reading_frame", return_value="story"),
            pytest.raises(StoryAutomationError),
        ):
            runner.read_until_not_story()

        assert "screen-stuck-error" in events


def test_observation_detects_loading_screen() -> None:
    img = Image.new("RGB", (2388, 1080), (245, 245, 250))
    obs = Observation(
        image=img,
        lines=[_line("Now Loading...", 1980, 980, 260, 40)],
        path=Path("loading.png"),
    )
    assert obs.kind == "loading"


def test_event_title_from_event_list_lines_extracts_center_logo() -> None:
    from shizuku_wizard.story_runner import event_title_from_event_list_lines

    lines = [
        _line("ユニット", 108, 532, 97, 34),
        _line("すべて", 121, 571, 78, 34),
        _line("Drive", 1154, 648, 410, 118),
        _line("Dream!!", 1150, 751, 463, 127),
        _line("決定", 1889, 973, 77, 46),
        _line("開催順", 1972, 45, 92, 36),
    ]
    assert event_title_from_event_list_lines(lines, (2388, 1080)) == "Drive Dream!!"


def test_event_catalog_resolves_by_episodes_and_fuzzy_logo() -> None:
    from shizuku_wizard.event_catalog import EventCatalog, EventCatalogEntry

    catalog = EventCatalog(
        [
            EventCatalogEntry(10, "Turning Pain into Drive", ["第1話テスト"]),
            EventCatalogEntry(
                217,
                "Drive to Dream！",
                ["驚きの便り", "憧れの地へ", "トラブル発生！？", "胸に抱く光"],
            ),
        ]
    )
    # 1) Fuzzy logo OCR match ("Drive Dream!!" -> "Drive to Dream！")
    assert catalog.resolve_title(logo_hint="Drive Dream!!") == "Drive to Dream！"
    # 2) Episode subtitle lookup even when logo OCR is empty/unreadable
    assert catalog.resolve_title(chapter_subtitles=["驚きの便り", "胸に抱く光"]) == "Drive to Dream！"
    assert catalog.get_episode_title("Drive to Dream！", 2) == "憧れの地へ"
    assert catalog.get_episode_count("Drive to Dream！") == 4


def test_match_chapter_by_dialogue_exact_fuzzy_and_ambiguous() -> None:
    from shizuku_wizard.event_catalog import match_chapter_by_dialogue

    dialogues = {
        1: ["おはよう！今日は練習頑張ろうね", "そうだね、みんな待ってるよ"],
        2: ["ついに憧れのステージに到着したね！", "そうだね、みんな待ってるよ"],
        3: ["大変！機材トラブルが発生したみたい！"],
    }
    # Exact substring match -> chapter 2
    assert match_chapter_by_dialogue(["ついに憧れのステージに到着したね"], dialogues, min_chapter=1) == 2
    # Fuzzy match with minor OCR typo -> chapter 3
    assert match_chapter_by_dialogue(["大変機材トラブルが発生したみた"], dialogues, min_chapter=2) == 3
    # Shared identical line across chapters 1 & 2 -> ambiguous, must return None
    assert match_chapter_by_dialogue(["そうだね、みんな待ってるよ"], dialogues, min_chapter=1) is None
    # Too short (<6 chars) -> ignored
    assert match_chapter_by_dialogue(["おはよう"], dialogues, min_chapter=1) is None


def test_continuous_dialogue_tracker_3_lines_disambiguation_and_adaptive_cadence() -> None:
    from shizuku_wizard.event_catalog import ContinuousDialogueTracker

    dialogues = {
        1: [f"第1話のテスト台詞番号その{i:02d}だよ" for i in range(1, 21)],
        2: [
            "みんな一緒に頑張ろうね共通台詞A",
            "ここからは本番のステージだよ共通B",
            "準備はいいかな行こうね共通C",
            "ついに憧れのステージに到着したね！",
            "まずは会場のチェックから始めよう",
            "照明も音響もばっちり仕上がってるね",
            "お客さんがどんどん集まってきたよ",
            *[f"第2話の後半テスト台詞その{i:02d}だよ" for i in range(1, 15)],
        ],
        3: [
            "みんな一緒に頑張ろうね共通台詞A",
            "ここからは本番のステージだよ共通B",
            "準備はいいかな行こうね共通C",
            "大変！機材トラブルが発生したみたい！",
        ],
    }

    tracker = ContinuousDialogueTracker(start_chapter=1, confirm_lines=3, settle_lines=3, near_end_min_tail=4)
    assert tracker.fast_mode is False

    # Early line of chapter 1 -> stays in slow cruise mode
    assert tracker.observe(["第1話のテスト台詞番号その02だよ"], dialogues) is None
    assert tracker.fast_mode is False

    # Tail line of chapter 1 -> switches to fast polling
    assert tracker.observe(["第1話のテスト台詞番号その18だよ"], dialogues) is None
    assert tracker.fast_mode is True

    # 3 consecutive lines shared by ch2 and ch3 -> still ambiguous, must keep scanning!
    assert tracker.observe(["みんな一緒に頑張ろうね共通台詞A"], dialogues) is None
    assert tracker.observe(["みんな一緒に頑張ろうね共通台詞A"], dialogues) is None  # duplicate poll ignored
    assert tracker.observe(["ここからは本番のステージだよ共通B"], dialogues) is None
    assert tracker.observe(["準備はいいかな行こうね共通C"], dialogues) is None
    assert tracker.current_chapter == 1
    assert tracker.fast_mode is True

    # 4th line uniquely matches chapter 2 -> locks immediately!
    assert tracker.observe(["ついに憧れのステージに到着したね！"], dialogues) == 2
    assert tracker.current_chapter == 2
    # Must stay fast after switching until 3 more distinct lines of ch2 settle
    assert tracker.fast_mode is True

    assert tracker.observe(["まずは会場のチェックから始めよう"], dialogues) is None
    assert tracker.fast_mode is True
    assert tracker.observe(["照明も音響もばっちり仕上がってるね"], dialogues) is None
    assert tracker.fast_mode is True
    assert tracker.observe(["お客さんがどんどん集まってきたよ"], dialogues) is None
    # Now settled in early part of chapter 2 -> drops back to slow cruise mode!
    assert tracker.fast_mode is False


def test_continuous_read_matches_chapter_by_dialogue_ocr_and_ignores_white_flash() -> None:
    import tempfile
    import threading
    import time as _time
    from unittest.mock import patch

    from shizuku_wizard.event_catalog import EventCatalog, EventCatalogEntry
    from shizuku_wizard.story_runner import StoryAutomation

    ch1_img = Image.new("RGB", (2388, 1080), (60, 70, 80))
    white_flash_img = Image.new("RGB", (2388, 1080), (255, 255, 255))
    black_img = Image.new("RGB", (2388, 1080), (8, 8, 8))
    ch2_line1_img = Image.new("RGB", (2388, 1080), (90, 100, 110))
    ch2_line2_img = Image.new("RGB", (2388, 1080), (91, 101, 111))
    ch2_line3_img = Image.new("RGB", (2388, 1080), (92, 102, 112))
    list_img = Image.new("RGB", (2388, 1080), (120, 120, 130))

    # Sequence: ch1 -> pure-white flash -> black -> ch1 -> 3 distinct ch2 dialogue lines -> other_button
    frames = [
        ch1_img,
        ch1_img,
        white_flash_img,
        white_flash_img,
        black_img,
        ch1_img,
        ch2_line1_img,
        ch2_line1_img,
        ch2_line2_img,
        ch2_line2_img,
        ch2_line3_img,
        ch2_line3_img,
        ch2_line3_img,
        list_img,
    ]
    idx = {"n": 0}

    class _SeqClient:
        def screenshot(self) -> Image.Image:
            i = min(idx["n"], len(frames) - 1)
            idx["n"] += 1
            _time.sleep(0.04)
            return frames[i]

        def tap(self, _x: int, _y: int) -> None:
            pass

    class _FakeOcr:
        def recognize(self, crop: Image.Image) -> list[OcrLine]:
            px = crop.getpixel((0, 0))
            if px == (60, 70, 80):
                return [_line("今日は練習を頑張ろうね！", 100, 100, 400, 40)]
            if px == (90, 100, 110):
                return [_line("ついに憧れのステージに到着したね！", 100, 100, 400, 40)]
            if px == (91, 101, 111):
                return [_line("会場の熱気がすごいことになってるよ！", 100, 100, 400, 40)]
            if px == (92, 102, 112):
                return [_line("よし、深呼吸して本番に臨もう！", 100, 100, 400, 40)]
            return []

    def _fake_classify(img: Image.Image) -> str:
        if img is black_img or img is white_flash_img:
            return "loading"
        if img is list_img:
            return "other_button"
        return "story"

    with tempfile.TemporaryDirectory() as tmp:
        runner = object.__new__(StoryAutomation)
        runner.client = _SeqClient()  # type: ignore[assignment]
        runner.ocr = _FakeOcr()  # type: ignore[assignment]
        runner.manual_stop = threading.Event()
        runner.stop_file = None
        runner.max_minutes = 0.0
        runner.max_taps_per_read = 0
        runner.started = 0.0
        runner._in_user_cleanup = False
        runner._stop_notice_logged = False
        runner._screen_size = (2388, 1080)
        runner._frame_no = 0
        runner.run_dir = Path(tmp)
        runner.stuck_screen_timeout = 30.0
        runner.dialogue_match_interval = 0.02
        runner.dialogue_match_fast_interval = 0.01
        runner._event_catalog = EventCatalog(
            [EventCatalogEntry(217, "Drive to Dream！", ["驚きの便り", "憧れの地へ", "トラブル発生！？"])]
        )
        runner._preloaded_dialogues = {
            1: ["今日は練習を頑張ろうね！"],
            2: [
                "ついに憧れのステージに到着したね！",
                "会場の熱気がすごいことになってるよ！",
                "よし、深呼吸して本番に臨もう！",
            ],
            3: ["大変！機材トラブルが発生したみたい！"],
        }
        logged: list[tuple[str, dict]] = []
        runner.log = lambda event, **kw: logged.append((event, kw))  # type: ignore[method-assign]

        with patch("shizuku_wizard.story_runner.classify_reading_frame", side_effect=_fake_classify):
            runner.read_until_not_story(
                continuous=True,
                start_chapter=1,
                event_title="Drive to Dream！",
                max_chapter=3,
            )

        advances = [kw for ev, kw in logged if ev == "continuous-next-chapter"]
        assert advances == [
            {
                "chapter": 2,
                "chapter_title": "憧れの地へ",
                "event_title": "Drive to Dream！",
                "verification": "dialogue_ocr_match",
            }
        ]


def test_world_link_chapter_list_parses_cards_skips_and_badges() -> None:
    from PIL import ImageDraw

    from shizuku_wizard.event_catalog import EventCatalog, EventCatalogEntry
    from shizuku_wizard.story_runner import StoryAutomation

    img = Image.new("RGB", (2388, 1080), (240, 244, 248))
    draw = ImageDraw.Draw(img)
    # Draw red unread exclamation badge on the top-right corner of card 2 (東雲彰人 at x=1263, y=351)
    draw.ellipse((1988, 318, 2020, 350), fill=(255, 84, 137))

    lines = [
        _line("イベントストーリー", 1318, 130, 261, 48),
        _line("サイドストーリー", 1761, 135, 216, 40),
        _line("CHAPTER 1", 1594, 253, 197, 43),
        _line("東雲彰人", 1263, 351, 134, 44),
        _line("決死の冒険", 1263, 395, 169, 41),
        _line("オープニング", 1261, 552, 204, 41),
        _line("思いがけない光", 1263, 590, 231, 41),
        _line("SKIP", 1900, 513, 94, 43),
    ]
    obs = Observation(image=img, lines=lines, path=Path("world_link.png"))
    assert obs.kind == "chapter_list"

    runner = object.__new__(StoryAutomation)
    runner.layout = None  # type: ignore[assignment]
    runner.plan = None
    runner._pending_event_title = ""
    runner._event_catalog = EventCatalog(
        [
            EventCatalogEntry(
                214,
                "Again And Again Ambition！",
                ["思いがけない光", "決死の冒険", "探索ミッション！"],
            )
        ]
    )
    assert [(n, ln.text) for n, ln in runner._ordered_chapter_lines(obs)] == [
        (2, "東雲彰人"),
        (1, "オープニング"),
    ]
    assert runner._statuses_in_frame(obs) == {2: "unread", 1: "skip"}


def test_event_catalog_resolves_world_link_short_subtitles_and_strips_wl_badge() -> None:
    from shizuku_wizard.event_catalog import EventCatalog, EventCatalogEntry

    catalog = EventCatalog(
        [
            EventCatalogEntry(166, "チアフルカーニバルイベントテストイベント", []),
            EventCatalogEntry(170, "泡沫に抱かれて", ["かつての夢と微睡み", "日常", "友達"]),
            EventCatalogEntry(214, "Again And Again Ambition！", ["思いがけない光", "決死の冒険"]),
        ]
    )
    # 2-char World Link subtitles ('日常', '友達') resolve cleanly
    assert catalog.resolve_title(chapter_subtitles=["日常", "友達"]) == "泡沫に抱かれて"
    assert catalog.find_episode_number("泡沫に抱かれて", "日常") == 2
    assert catalog.find_episode_number("泡沫に抱かれて", "友達") == 3
    # Stripping "WORLD LINK" badge noise lets garbled logo match official title
    assert catalog.resolve_title(logo_hint="Again And Again Ambition WORLD LINK") == "Again And Again Ambition！"


def test_start_gate_recovers_from_title_screen_to_home(monkeypatch) -> None:
    import threading

    from shizuku_wizard.story_runner import StoryAutomation

    monkeypatch.setattr("shizuku_wizard.story_runner.time.sleep", lambda _s: None)
    img = Image.new("RGB", (2388, 1080), (220, 235, 250))

    title_obs = Observation(
        image=img,
        lines=[_line("TAP TO START", 1040, 910, 310, 44)],
        path=Path("title.png"),
    )
    overlay_obs = Observation(
        image=img,
        lines=[_line("閉じる", 1140, 880, 110, 40)],
        path=Path("overlay.png"),
    )
    home_obs = Observation(
        image=img,
        lines=[_line("ガチャ", 800, 960, 100, 40), _line("GACHA", 800, 1000, 100, 30)],
        path=Path("home.png"),
    )
    assert title_obs.kind == "title_screen"
    assert home_obs.kind == "home"

    seq = iter([title_obs, overlay_obs, home_obs])
    taps: list[tuple[int, int]] = []

    class _Client:
        def screenshot(self) -> Image.Image:
            return img

        def tap(self, x: int, y: int) -> None:
            taps.append((x, y))

    runner = object.__new__(StoryAutomation)
    runner.client = _Client()  # type: ignore[assignment]
    runner.manual_stop = threading.Event()
    runner.stop_file = None
    runner.max_minutes = 0.0
    runner.started = 0.0
    runner._in_user_cleanup = False
    runner._stop_notice_logged = False
    runner._network_error_retries = 0
    runner.log = lambda *_a, **_kw: None  # type: ignore[method-assign]
    runner.observe = lambda _label: next(seq)  # type: ignore[method-assign]

    res = runner._wait_for_home_at_start()
    assert res.kind == "home"
    # Tapped TAP TO START, then 閉じる, and arrived at home
    assert len(taps) == 2
    assert taps[0] == (title_obs.lines[0].cx, title_obs.lines[0].cy)
    assert taps[1] == (overlay_obs.lines[0].cx, overlay_obs.lines[0].cy)


def test_daily_reset_date_changed_popup_recovers_to_title_and_home(monkeypatch) -> None:
    import threading

    from shizuku_wizard.story_runner import StoryAutomation

    monkeypatch.setattr("shizuku_wizard.story_runner.time.sleep", lambda _s: None)
    img = Image.new("RGB", (2388, 1080), (220, 235, 250))

    # Official PJSK 04:00 JST modal wording ("日付が変更されました。タイトルへ戻ります。")
    reset_obs = Observation(
        image=img,
        lines=[
            _line("日付が変更されました。", 960, 460, 420, 42),
            _line("タイトルへ戻ります。", 980, 515, 380, 42),
            _line("OK", 1150, 710, 90, 44),
        ],
        path=Path("reset.png"),
    )
    title_obs = Observation(
        image=img,
        lines=[_line("TAP TO START", 1040, 910, 310, 44)],
        path=Path("title.png"),
    )
    bonus_obs = Observation(
        image=img,
        lines=[_line("ログインボーナス", 980, 200, 380, 44)],
        path=Path("bonus.png"),
    )
    home_obs = Observation(
        image=img,
        lines=[_line("ガチャ", 800, 960, 100, 40), _line("GACHA", 800, 1000, 100, 30)],
        path=Path("home.png"),
    )
    assert reset_obs.kind == "daily_reset_dialog"

    # After title tap, 3 frames of tap-anywhere login bonus -> blank tap -> home
    seq = iter([title_obs, bonus_obs, bonus_obs, bonus_obs, home_obs])
    taps: list[tuple[int, int]] = []

    class _Client:
        def screenshot(self) -> Image.Image:
            return img

        def tap(self, x: int, y: int) -> None:
            taps.append((x, y))

    runner = object.__new__(StoryAutomation)
    runner.client = _Client()  # type: ignore[assignment]
    runner.manual_stop = threading.Event()
    runner.stop_file = None
    runner.max_minutes = 0.0
    runner.started = 0.0
    runner._in_user_cleanup = False
    runner._stop_notice_logged = False
    runner._network_error_retries = 0
    runner.log = lambda *_a, **_kw: None  # type: ignore[method-assign]
    runner.observe = lambda _label: next(seq)  # type: ignore[method-assign]

    res = runner._recover_from_reset_to_home(reset_obs)
    assert res.kind == "home"
    # 1) OK on date-changed dialog, 2) TAP TO START on title, 3) blank tap on login bonus
    assert len(taps) == 3
    assert taps[0] == (reset_obs.lines[2].cx, reset_obs.lines[2].cy)
    assert taps[1] == (title_obs.lines[0].cx, title_obs.lines[0].cy)
