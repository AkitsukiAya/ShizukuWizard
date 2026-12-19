"""Repository open-source hygiene check (zero game assets, zero secrets).

Run before ``git init`` / ``git push`` to verify that no game screenshots,
binary models, or private Bark keys leak into tracked project folders.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
IGNORED_TOP_DIRS = {
    ".git",
    ".ruff_cache",
    ".tools",
    ".venv",
    "__pycache__",
    "build",
    "dist",
    "outputs",
    "profiles",
    "work",
}
IGNORED_FILES = {"ShizukuWizard.exe"}
ALLOWED_OWN_UI_PREVIEWS = {("docs", "images", "dashboard-preview.png")}
FORBIDDEN_SUFFIXES = {".png", ".jpg", ".jpeg", ".bmp", ".webp", ".onnx", ".exe", ".dll", ".pyd"}
REQUIRED_GITIGNORE_RULES = ("work/", "profiles/", ".venv/", ".tools/", "*.onnx")


def check_hygiene(root: Path = PROJECT_ROOT) -> list[str]:
    """Return a list of hygiene violations (empty list means clean)."""
    issues: list[str] = []

    if not (root / "LICENSE").is_file():
        issues.append("缺少根目录 LICENSE 文件。")

    gitignore = root / ".gitignore"
    if not gitignore.is_file():
        issues.append("缺少根目录 .gitignore 文件。")
    else:
        gi_text = gitignore.read_text(encoding="utf-8", errors="replace")
        for rule in REQUIRED_GITIGNORE_RULES:
            if rule not in gi_text:
                issues.append(f".gitignore 未包含必需的排除规则：{rule}")

    # Load any local Bark key privately so we can verify it never leaked into tracked files.
    private_secrets: list[str] = []
    notify_file = root / "work" / "notify.json"
    if notify_file.is_file():
        try:
            data = json.loads(notify_file.read_text(encoding="utf-8"))
            key = str(data.get("bark_key") or data.get("bark_url") or "").strip()
            if len(key) >= 8:
                private_secrets.append(key)
        except (OSError, json.JSONDecodeError):
            pass

    for path in root.rglob("*"):
        if not path.is_file():
            continue
        rel = path.relative_to(root)
        parts = rel.parts
        if any(part in IGNORED_TOP_DIRS or part.startswith("pytest-cache-files-") for part in parts):
            continue
        if len(parts) == 1 and parts[0] in IGNORED_FILES:
            continue
        if parts[:3] == ("resource", "base", "model"):
            continue
        if parts in ALLOWED_OWN_UI_PREVIEWS:
            continue
        if path.suffix.lower() in FORBIDDEN_SUFFIXES:
            issues.append(f"可追踪目录中发现禁止入库的二进制/图片文件：{rel}")
            continue
        if private_secrets and path.suffix.lower() in {".py", ".md", ".json", ".toml", ".bat", ".txt"}:
            text = path.read_text(encoding="utf-8", errors="replace")
            for secret in private_secrets:
                if secret in text:
                    issues.append(f"文件 {rel} 中疑似泄露了本机 Bark Key，请移除！")

    return issues


def main() -> int:
    issues = check_hygiene()
    if not issues:
        print("[通过] 开源仓库卫生检查全部通过：0 游戏素材、0 二进制模型、0 本机密钥泄露。")
        return 0
    print(f"[失败] 发现 {len(issues)} 项仓库卫生问题：", file=sys.stderr)
    for item in issues:
        print(f"  - {item}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
