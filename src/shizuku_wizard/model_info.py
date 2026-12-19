"""Locally downloaded OCR model files and their expected sizes."""

from __future__ import annotations

from pathlib import Path

from .paths import Paths

DEFAULT_OCR_MODEL = "v6_small"

# Sizes from the MaaXYZ/MaaCommonAssets ppocr_v6/small tree.
OCR_MODEL_FILES: dict[str, int] = {
    "det.onnx": 9_893_172,
    "rec.onnx": 21_146_753,
    "keys.txt": 74_947,
}


def check_ocr_model(layout: Paths, model_name: str = DEFAULT_OCR_MODEL) -> list[str]:
    """Return a list of human-readable problems; empty means files look complete."""
    model_dir = layout.ocr_model_dir(model_name)
    problems: list[str] = []
    if not model_dir.is_dir():
        return [f"OCR 模型目录不存在：{model_dir}（请在引导向导中一键下载，或运行 scripts/setup_tools.ps1）"]
    for filename, expected_size in OCR_MODEL_FILES.items():
        path = model_dir / filename
        if not path.is_file():
            problems.append(f"缺少 OCR 文件：{path.name}")
            continue
        actual = path.stat().st_size
        if actual != expected_size:
            problems.append(
                f"OCR 文件大小不对：{path.name} 是 {actual}，应为 {expected_size}（可能下载不完整）"
            )
    return problems


def ocr_model_present(layout: Paths, model_name: str = DEFAULT_OCR_MODEL) -> bool:
    return not check_ocr_model(layout, model_name)


def ocr_model_path(layout: Paths, model_name: str = DEFAULT_OCR_MODEL) -> Path:
    return layout.ocr_model_dir(model_name)
