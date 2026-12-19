"""Offline OCR self-test.

Creates synthetic Japanese screens (not game screenshots), feeds them to the
real MaaFramework pipeline through an in-memory custom controller, and checks
that OCR works at more than one screen size. No phone and no game input.
"""

from __future__ import annotations

import json
import os
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .geometry import PixelSize
from .model_info import check_ocr_model
from .paths import Paths

SELFTEST_ENTRY = "SelfTestOcr"
SELFTEST_PIPELINE_FILE = "selftest_ocr.json"
REQUIRED_TEXTS: tuple[str, ...] = ("未読", "第1話", "ボイスなし")
DEFAULT_SELFTEST_SIZES: tuple[PixelSize, ...] = (
    PixelSize(width=1280, height=720),
    PixelSize(width=1600, height=900),
)

_FONT_DIR = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
_FONT_CANDIDATES: tuple[Path, ...] = (
    _FONT_DIR / "NotoSansJP-VF.ttf",
    _FONT_DIR / "YuGothB.ttc",
    _FONT_DIR / "meiryo.ttc",
    _FONT_DIR / "msgothic.ttc",
    Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"),
    Path("/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc"),
    Path("/usr/share/fonts/truetype/noto/NotoSansJP-VF.ttf"),
    Path("/System/Library/Fonts/ヒラギノ角ゴシック W3.ttc"),
)


class SelfTestError(RuntimeError):
    """Self-test could not run at all (missing files, fonts, or runtime)."""


@dataclass(frozen=True, slots=True)
class OcrCaseResult:
    size: PixelSize
    passed: bool
    recognized: tuple[str, ...] = ()
    scores: tuple[float, ...] = ()
    screenshot: Path | None = None
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "width": self.size.width,
            "height": self.size.height,
            "passed": self.passed,
            "recognized": list(self.recognized),
            "scores": list(self.scores),
            "screenshot": str(self.screenshot) if self.screenshot else None,
            "error": self.error,
        }


def find_japanese_font(explicit: str | Path | None = None) -> Path:
    """Find a CJK-capable font for the synthetic test image."""
    if explicit is not None:
        candidate = Path(explicit).expanduser()
        if candidate.is_file():
            return candidate
        raise SelfTestError(f"指定的字体文件不存在：{candidate}")
    from_env = os.environ.get("ShizukuWizard_SELFTEST_FONT")
    if from_env:
        candidate = Path(from_env).expanduser()
        if candidate.is_file():
            return candidate
        raise SelfTestError(f"环境变量 ShizukuWizard_SELFTEST_FONT 指向的文件不存在：{candidate}")
    for candidate in _FONT_CANDIDATES:
        if candidate.is_file():
            return candidate
    raise SelfTestError("找不到可用的日文字体；请用 --font 指定一个字体文件")


def render_synthetic_screen(size: PixelSize, font_path: Path) -> Any:
    """Return a Pillow RGB image with three large Japanese labels at relative positions."""
    try:
        from PIL import Image, ImageDraw, ImageFont
    except ImportError as exc:
        raise SelfTestError("Pillow 未安装") from exc

    width, height = size.as_tuple()
    image = Image.new("RGB", (width, height), (238, 240, 244))
    draw = ImageDraw.Draw(image)
    font_size = max(24, int(round(height * 0.09)))
    try:
        font = ImageFont.truetype(str(font_path), font_size)
    except OSError as exc:
        raise SelfTestError(f"无法加载字体 {font_path}：{exc}") from exc

    positions = ((0.06, 0.14), (0.06, 0.32), (0.06, 0.50))
    for text, (fx, fy) in zip(REQUIRED_TEXTS, positions, strict=True):
        draw.text(
            (int(round(fx * width)), int(round(fy * height))),
            text,
            font=font,
            fill=(24, 28, 38),
        )
    return image


def run_selftest(
    layout: Paths,
    sizes: Sequence[PixelSize] | None = None,
    font_path: str | Path | None = None,
) -> list[OcrCaseResult]:
    """Run real MaaFramework OCR against synthetic images at each requested size."""
    problems = check_ocr_model(layout)
    if problems:
        raise SelfTestError("；".join(problems))
    pipeline_path = layout.pipelines / SELFTEST_PIPELINE_FILE
    if not pipeline_path.is_file():
        raise SelfTestError(f"缺少自检 Pipeline：{pipeline_path}")

    try:
        import numpy as np
        from maa.controller import CustomController
        from maa.define import LoggingLevelEnum
        from maa.resource import Resource
        from maa.tasker import Tasker
    except ImportError as exc:
        raise SelfTestError(f"缺少 MaaFramework 运行依赖：{exc}") from exc

    sizes_to_run = tuple(sizes) if sizes is not None else DEFAULT_SELFTEST_SIZES
    if not sizes_to_run:
        raise SelfTestError("自检尺寸列表为空")
    font = find_japanese_font(font_path)
    layout.make_runtime_dirs()

    class StillController(CustomController):
        """In-memory controller: always returns one synthetic frame; no real input."""

        def __init__(self, bgr_frame: Any) -> None:
            super().__init__()
            self._frame = bgr_frame
            self.clicks: list[tuple[int, int]] = []

        def connect(self) -> bool:
            return True

        def request_uuid(self) -> str:
            return "selftest-offline-synthetic-controller"

        def start_app(self, intent: str) -> bool:
            return False

        def stop_app(self, intent: str) -> bool:
            return False

        def screencap(self) -> Any:
            return self._frame

        def click(self, x: int, y: int) -> bool:
            self.clicks.append((x, y))
            return True

        def swipe(self, x1: int, y1: int, x2: int, y2: int, duration: int) -> bool:
            return True

        def touch_down(self, contact: int, x: int, y: int, pressure: int) -> bool:
            return True

        def touch_move(self, contact: int, x: int, y: int, pressure: int) -> bool:
            return True

        def touch_up(self, contact: int) -> bool:
            return True

        def click_key(self, keycode: int) -> bool:
            return False

        def input_text(self, text: str) -> bool:
            return False

        def key_down(self, keycode: int) -> bool:
            return False

        def key_up(self, keycode: int) -> bool:
            return False

    try:
        Tasker.set_log_dir(str(layout.log_dir))
        Tasker.set_stdout_level(LoggingLevelEnum.Error)
    except Exception:  # noqa: BLE001 - logging preferences must not break the self-test
        pass

    resource = Resource()
    load_job = resource.post_bundle(str(layout.resource_base)).wait()
    if not load_job.succeeded or not resource.loaded:
        detail = resource.get_load_detail(load_job.job_id)
        raise SelfTestError(f"资源加载失败：{detail!r}")
    if SELFTEST_ENTRY not in resource.node_list:
        raise SelfTestError(f"自检 Pipeline 中没有节点 {SELFTEST_ENTRY}")

    results: list[OcrCaseResult] = []
    for size in sizes_to_run:
        screenshot = layout.selftest_workdir / f"synthetic-{size.width}x{size.height}.png"
        try:
            rgb_image = render_synthetic_screen(size, font)
            rgb_image.save(screenshot)
            bgr_frame = np.asarray(rgb_image)[:, :, ::-1].copy()

            controller = StillController(bgr_frame)
            # Keep the synthetic frame at its real size; otherwise MaaFramework
            # may scale it to 1280x720 by default.
            if not controller.set_screenshot_use_raw_size(True):
                raise SelfTestError("无法要求 MaaFramework 使用原始截图尺寸")
            connection = controller.post_connection().wait()
            if not connection.succeeded:
                raise SelfTestError("离线控制器连接失败")

            # ROI in MaaFramework is [left, top, width, height] of the actual frame.
            # Override before binding a new Tasker: a Tasker sees the resource
            # snapshot at bind time in this SDK version.
            override = {
                SELFTEST_ENTRY: {"roi": [0, 0, size.width, size.height]},
            }
            if not resource.override_pipeline(override):
                raise SelfTestError("无法为当前画面尺寸设置 OCR ROI")
            tasker = Tasker()
            if not tasker.bind(resource, controller):
                raise SelfTestError("Tasker 绑定离线控制器失败")
            job = tasker.post_task(SELFTEST_ENTRY).wait()
            detail = job.get()
            if detail is None or not detail.status.succeeded:
                raise SelfTestError("MaaFramework 任务未成功完成")
            node = next((n for n in detail.nodes if n.name == SELFTEST_ENTRY), None)
            recognition = node.recognition if node is not None else None
            if recognition is None:
                raise SelfTestError("找不到 OCR 识别详情")

            all_results = recognition.all_results
            recognized = tuple(str(item.text) for item in all_results)
            scores = tuple(float(item.score) for item in all_results)
            joined = " ".join(" ".join(recognized).split())
            passed = bool(recognition.hit) and all(
                "".join(text.split()) in "".join(joined.split()) for text in REQUIRED_TEXTS
            )
            error = None if passed else f"未识别到全部测试文字：{REQUIRED_TEXTS!r}"
            results.append(
                OcrCaseResult(
                    size=size,
                    passed=passed,
                    recognized=recognized,
                    scores=scores,
                    screenshot=screenshot,
                    error=error,
                )
            )
        except Exception as exc:  # noqa: BLE001 - record per-size outcome and continue
            results.append(
                OcrCaseResult(
                    size=size,
                    passed=False,
                    screenshot=screenshot if screenshot.exists() else None,
                    error=f"{type(exc).__name__}: {exc}",
                )
            )

    (layout.selftest_workdir / "result.json").write_text(
        json.dumps([item.to_dict() for item in results], ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    return results
