from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw

from shizuku_wizard.cli import _build_parser, _cmd_run
from shizuku_wizard.device_io import parse_mdns_services
from shizuku_wizard.ocr_runtime import OcrLine, compact, find_line
from shizuku_wizard.paths import Paths
from shizuku_wizard.story_runner import (
    Observation,
    StoryAutomation,
    chapter_number_from_text,
    checkbox_ticked,
    classify_reading_frame,
    desired_continuous_for_chapter,
    event_title_from_lines,
    find_download_confirm_button,
    may_advance_reading,
    skip_chapters_in_frame,
)


def test_parse_mdns_services_filters_adb_connect_services() -> None:
    output = "\n".join(
        [
            "List of discovered mdns services",
            "adb-EXAMPLE0001-demo\t_adb-tls-connect._tcp\t192.0.2.10:37425",
            "printer\t_ipp._tcp\t192.0.2.20:631",
            "",
        ]
    )
    services = parse_mdns_services(output)
    assert len(services) == 1
    assert services[0].name == "adb-EXAMPLE0001-demo"
    assert services[0].address == "192.0.2.10:37425"


def test_ocr_helpers_compact_and_find_bottom_button() -> None:
    lines = [
        OcrLine("ボイスなし ｜ ダウンロードなし", 0.98, 900, 350, 300, 40),
        OcrLine("ボイスなし", 0.99, 1100, 780, 160, 44),
        OcrLine("ボイスあり", 0.99, 1380, 780, 160, 44),
    ]
    assert compact("ボ イ ス\nなし") == "ボイスなし"
    found = find_line(lines, "ボイスなし", pick_bottom=True)
    assert found is not None
    assert found.cy > 700
    assert find_line(lines, "存在しない") is None


def test_classify_reading_frame_refuses_uncalibrated_size() -> None:
    assert classify_reading_frame(Image.new("RGB", (100, 100))) == "unsupported"


def test_classify_reading_frame_recognizes_letterboxed_narration() -> None:
    image = Image.new("RGB", (2388, 1080), "black")
    ImageDraw.Draw(image).rectangle((60, 260, 2000, 700), fill=(110, 80, 50))
    assert classify_reading_frame(image) == "narration"


def test_classify_reading_frame_does_not_treat_all_black_as_narration() -> None:
    assert classify_reading_frame(Image.new("RGB", (2388, 1080), "black")) == "loading"


def test_dialogue_tap_is_forbidden_unless_latest_frame_is_still_story_or_narration() -> None:
    # A loading frame may be the game on its way back to the chapter list.
    # Tapping during that gap was what clicked a few extra times after reading.
    assert may_advance_reading("story") is True
    assert may_advance_reading("narration") is True
    for kind in ("loading", "unknown", "other_button", "unsupported"):
        assert may_advance_reading(kind) is False


def test_observation_recognizes_unlocked_high_chapter_numbers() -> None:
    image = Image.new("RGB", (2388, 1080), "white")
    lines = [OcrLine("第20話", 0.99, 1268, 207, 115, 36)]
    obs = Observation(image=image, lines=lines, path=Path("work/test-runs/unused-x.png"))
    assert obs.kind == "chapter_list"


def test_observation_distinguishes_in_story_pause_menu_from_skip_confirmation() -> None:
    image = Image.new("RGB", (2388, 1080), "white")
    pause_lines = [
        OcrLine("スキップ", 1.0, 2015, 430, 175, 43),
        OcrLine("連続再生", 1.0, 2054, 325, 142, 41),
        OcrLine("早送り", 1.0, 2059, 537, 100, 36),
        OcrLine("しおり", 1.0, 2059, 91, 100, 36),
    ]
    pause = Observation(image=image, lines=pause_lines, path=Path("pause.png"))
    assert pause.kind == "story_pause_menu"
    confirm_lines = [
        OcrLine("ストーリーをスキップしますか？", 1.0, 952, 484, 478, 34),
        OcrLine("キャンセル", 1.0, 925, 609, 169, 44),
        OcrLine("スキップ", 1.0, 1303, 612, 139, 43),
        *pause_lines,
    ]
    confirm = Observation(image=image, lines=confirm_lines, path=Path("confirm.png"))
    assert confirm.kind == "skip_confirm"


def test_checkbox_ticked_detects_pink_check_only() -> None:
    blank = Image.new("RGB", (2388, 1080), "white")
    assert checkbox_ticked(blank) is False
    checked = Image.new("RGB", (2388, 1080), "white")
    draw = ImageDraw.Draw(checked)
    draw.rectangle((970, 690, 1000, 725), fill=(240, 90, 150))
    assert checkbox_ticked(checked) is True


def test_continuous_choice_keeps_normal_rule_and_changes_only_test_mode() -> None:
    assert desired_continuous_for_chapter(has_skip=False, no_continuous=False) is True
    assert desired_continuous_for_chapter(has_skip=True, no_continuous=False) is False
    assert desired_continuous_for_chapter(has_skip=True, no_continuous=True) is False
    assert desired_continuous_for_chapter(has_skip=False, no_continuous=True) is False


def test_run_parser_exposes_three_goals_and_no_resume_option() -> None:
    args = _build_parser().parse_args(["run"])
    assert args.mode is None
    assert args.count == 0
    assert not hasattr(args, "resume")
    parsed = _build_parser().parse_args(["run", "--mode", "chapters", "--count", "3"])
    assert parsed.mode == "chapters"
    assert parsed.count == 3


def test_run_without_an_explicit_goal_stops_before_touching_the_device(capsys) -> None:
    args = _build_parser().parse_args(["run"])
    assert _cmd_run(Paths.discover(), args) == 2
    assert "--mode" in capsys.readouterr().err


def test_goal_count_must_be_positive_and_all_does_not_take_one(capsys) -> None:
    parser = _build_parser()
    assert _cmd_run(Paths.discover(), parser.parse_args(["run", "--mode", "chapters"])) == 2
    assert "--count" in capsys.readouterr().err
    assert _cmd_run(Paths.discover(), parser.parse_args(["run", "--mode", "all", "--count", "1"])) == 2
    assert "--count" in capsys.readouterr().err


def test_skip_chips_are_matched_to_their_chapter_number() -> None:
    lines = [
        OcrLine("第20話", 0.99, 1268, 207, 115, 36),
        OcrLine("第19話", 0.99, 1268, 376, 115, 36),
        OcrLine("第18話", 0.99, 1268, 542, 115, 36),
        OcrLine("SKIP", 1.0, 1895, 166, 107, 46),
        OcrLine("SKIP", 1.0, 1907, 335, 92, 43),
        OcrLine("SKIP", 1.0, 1910, 506, 87, 36),
    ]
    matched, unmatched = skip_chapters_in_frame(lines)
    assert sorted(matched) == [18, 19, 20]
    assert unmatched == []
    assert [matched[number].cy for number in sorted(matched)] == [524, 356, 189]


def test_skip_chip_without_a_nearby_chapter_title_is_not_guessed() -> None:
    lines = [
        OcrLine("第3話", 0.99, 1268, 207, 115, 36),
        OcrLine("SKIP", 1.0, 1895, 620, 107, 46),
    ]
    matched, unmatched = skip_chapters_in_frame(lines)
    assert matched == {}
    assert [line.text for line in unmatched] == ["SKIP"]


def test_chapter_number_accepts_full_width_digits() -> None:
    assert chapter_number_from_text("第１２話") == 12
    assert chapter_number_from_text("第20話") == 20
    assert chapter_number_from_text("第20話のあらすじ") == 20
    assert chapter_number_from_text("SKIP") is None


def test_event_title_is_read_from_the_line_under_each_chapter_label() -> None:
    lines = [
        OcrLine("第19話", 0.99, 1268, 376, 115, 36),
        OcrLine("ワンダーランズ×ショウタイムMemories19", 0.99, 1268, 407, 455, 34),
        OcrLine("第18話", 0.99, 1268, 542, 115, 36),
        OcrLine("ワンダーランズ×ショウタイムMemories18", 0.99, 1268, 578, 458, 31),
        OcrLine("SKIP", 1.0, 1907, 335, 92, 43),
    ]
    assert event_title_from_lines(lines) == "ワンダーランズ×ショウタイムMemories"
    assert event_title_from_lines([OcrLine("SKIP", 1.0, 1907, 335, 92, 43)]) == ""


def test_observation_recognizes_additional_data_download_dialog_above_story_menu() -> None:
    image = Image.new("RGB", (2388, 1080), "white")
    lines = [
        OcrLine("RECOMMEND", 0.90, 1700, 180, 200, 30),
        OcrLine("メイン/", 0.92, 340, 240, 200, 50),
        OcrLine("追加データ45.6MBをダウンロードします。", 0.99, 880, 380, 620, 36),
        OcrLine("よろしいですか?", 0.99, 1080, 425, 220, 36),
        OcrLine("ダウンロードサイズが50MBを超える場合、", 0.99, 870, 540, 640, 34),
        OcrLine("Wi-Fi環境でのダウンロードを推奨します。", 0.99, 870, 585, 640, 34),
        OcrLine("キャンセル", 0.99, 930, 790, 170, 42),
        OcrLine("ダウンロード", 0.99, 1280, 790, 195, 42),
    ]
    obs = Observation(image=image, lines=lines, path=Path("download-dialog.png"))
    assert obs.kind == "download_dialog"
    btn = find_download_confirm_button(lines)
    assert btn is not None
    assert btn.text == "ダウンロード"
    assert btn.cy > 700


def test_observation_recognizes_downloading_screen() -> None:
    image = Image.new("RGB", (2388, 1080), "white")
    obs = Observation(
        image=image,
        lines=[OcrLine("データダウンロード中", 0.99, 980, 520, 300, 40)],
        path=Path("downloading.png"),
    )
    assert obs.kind == "downloading"


def test_ensure_event_list_accepts_download_dialog_and_waits(monkeypatch) -> None:
    monkeypatch.setattr("shizuku_wizard.story_runner.time.sleep", lambda _s: None)
    frames = [
        [
            OcrLine("追加データ45.6MBをダウンロードします。", 0.99, 880, 380, 620, 36),
            OcrLine("キャンセル", 0.99, 930, 790, 170, 42),
            OcrLine("ダウンロード", 0.99, 1280, 790, 195, 42),
        ],
        [OcrLine("データダウンロード中", 0.99, 980, 520, 300, 40)],
        [OcrLine("開催順", 0.99, 1600, 80, 120, 36)],
        [OcrLine("開催順", 0.99, 1600, 80, 120, 36)],
    ]
    taps: list[tuple[int, int]] = []
    blank = Image.new("RGB", (2388, 1080), "white")

    class FakeClient:
        serial = "fake:5555"

        def screenshot(self) -> Image.Image:
            return blank

        def tap(self, x: int, y: int) -> None:
            taps.append((x, y))

    class FakeOcr:
        def __init__(self) -> None:
            self.idx = 0

        def recognize(self, _image: Image.Image) -> list[OcrLine]:
            lines = frames[min(self.idx, len(frames) - 1)]
            self.idx += 1
            return lines

    auto = StoryAutomation(Paths.discover(), FakeClient(), ocr=FakeOcr())  # type: ignore[arg-type]
    obs = auto.ensure_event_list()
    assert obs.kind == "event_list"
    assert taps == [(1377, 811)]


def test_start_chosen_chapter_taps_chapter_label_not_floating_skip_chip() -> None:
    from shizuku_wizard.reading_task import ChapterChoice
    from shizuku_wizard.story_runner import ReadResult

    blank = Image.new("RGB", (2388, 1080), "white")
    chapter_line = OcrLine("第8話", 0.99, 1268, 220, 115, 36)
    skip_chip = OcrLine("SKIP", 1.0, 1898, 175, 108, 46)
    obs = Observation(image=blank, lines=[chapter_line, skip_chip], path=Path("ch8.png"))

    taps: list[tuple[int, int]] = []

    class FakeClient:
        serial = "fake:5555"

        def screenshot(self) -> Image.Image:
            return blank

        def tap(self, x: int, y: int) -> None:
            taps.append((x, y))

    class FakeOcr:
        def recognize(self, _image: Image.Image) -> list[OcrLine]:
            return obs.lines

    auto = StoryAutomation(Paths.discover(), FakeClient(), ocr=FakeOcr())  # type: ignore[arg-type]
    auto._bring_chapter_into_view = lambda _target, _snapshot: obs  # type: ignore[method-assign]
    auto._start_and_read = lambda *, desired_continuous, **_kw: ReadResult(  # type: ignore[method-assign]
        status="left_story",
        taps=1,
        elapsed=1.0,
        last_kind="other_button",
        screenshot=Path("done.png"),
    )

    result = auto._start_chosen_chapter(
        ChapterChoice(chapter=8, expected_status="skip", continuous=False),
        obs,
    )
    assert result is not None
    assert taps == [(chapter_line.cx, chapter_line.cy)]
    assert taps != [(skip_chip.cx, skip_chip.cy)]


def test_return_home_survives_single_fade_frame_misclassified_as_story(monkeypatch) -> None:
    monkeypatch.setattr("shizuku_wizard.story_runner.time.sleep", lambda _s: None)
    # Build a synthetic frame whose top-right patch triggers classify_reading_frame == "story"
    fade_img = Image.new("RGB", (2388, 1080), "white")
    draw = ImageDraw.Draw(fade_img)
    draw.rectangle((2220, 56, 2244, 65), fill=(20, 20, 20))  # ~250 dark pixels inside bright patch
    assert classify_reading_frame(fade_img) == "story"

    home_lines = [
        OcrLine("ガチャ", 0.99, 1000, 960, 100, 40),
        OcrLine("GACHA", 0.99, 1000, 1000, 100, 30),
    ]
    frames = [
        (fade_img, []),  # single transition fade frame: OCR unknown, pixel looks like story
        (fade_img, home_lines),  # next frame settled on home: OCR wins and returns True
    ]

    class FakeClient:
        serial = "fake:5555"

        def __init__(self) -> None:
            self.idx = 0

        def screenshot(self) -> Image.Image:
            img = frames[min(self.idx, len(frames) - 1)][0]
            return img

        def tap(self, _x: int, _y: int) -> None:
            pass

    class FakeOcr:
        def __init__(self, client: FakeClient) -> None:
            self.client = client

        def recognize(self, _image: Image.Image) -> list[OcrLine]:
            lines = frames[min(self.client.idx, len(frames) - 1)][1]
            self.client.idx += 1
            return lines

    client = FakeClient()
    auto = StoryAutomation(Paths.discover(), client, ocr=FakeOcr(client))  # type: ignore[arg-type]
    assert auto._return_home_normally() is True


def test_skip_from_pause_menu_actually_taps_skip_button() -> None:
    from shizuku_wizard.story_runner import STORY_SKIP_BUTTON

    blank = Image.new("RGB", (2388, 1080), "white")
    taps: list[tuple[int, int]] = []
    confirmed: list[str] = []

    class FakeClient:
        serial = "fake:5555"

        def screenshot(self) -> Image.Image:
            return blank

        def tap(self, x: int, y: int) -> None:
            taps.append((x, y))

    class FakeOcr:
        def recognize(self, _image: Image.Image) -> list[OcrLine]:
            return [
                OcrLine("ストーリーをスキップしますか？", 1.0, 952, 484, 478, 34),
                OcrLine("キャンセル", 1.0, 925, 609, 169, 44),
                OcrLine("スキップ", 1.0, 1303, 612, 139, 43),
            ]

    auto = StoryAutomation(Paths.discover(), FakeClient(), ocr=FakeOcr())  # type: ignore[arg-type]
    auto._in_user_cleanup = True
    auto._confirm_user_stop_skip = lambda _obs=None: confirmed.append("confirmed")  # type: ignore[method-assign]
    auto._skip_from_pause_menu()
    assert taps == [STORY_SKIP_BUTTON]
    assert confirmed == ["confirmed"]


def test_bring_chapter_into_view_nudges_top_edge_row_into_full_view(monkeypatch) -> None:
    monkeypatch.setattr("shizuku_wizard.story_runner.time.sleep", lambda _s: None)
    blank = Image.new("RGB", (2388, 1080), "white")
    clipped_obs = Observation(
        image=blank,
        lines=[
            OcrLine("第11話", 0.99, 1268, 192, 115, 36),  # cy=210 < 270, SKIP chip clipped at top
            OcrLine("第10話", 0.99, 1268, 360, 115, 36),
        ],
        path=Path("clipped.png"),
    )
    centered_lines = [
        OcrLine("第11話", 0.99, 1268, 372, 115, 36),
        OcrLine("SKIP", 1.0, 1898, 335, 108, 46),
        OcrLine("第10話", 0.99, 1268, 540, 115, 36),
    ]
    swipes: list[tuple[int, int, int, int, int]] = []

    class FakeClient:
        serial = "fake:5555"

        def screenshot(self) -> Image.Image:
            return blank

        def swipe(self, x1: int, y1: int, x2: int, y2: int, ms: int) -> None:
            swipes.append((x1, y1, x2, y2, ms))

    class FakeOcr:
        def recognize(self, _image: Image.Image) -> list[OcrLine]:
            return centered_lines

    auto = StoryAutomation(Paths.discover(), FakeClient(), ocr=FakeOcr())  # type: ignore[arg-type]
    result = auto._bring_chapter_into_view(11, clipped_obs)
    assert swipes == [(1700, 460, 1700, 640, 650)]
    assert any(line.text == "SKIP" for line in result.lines)
