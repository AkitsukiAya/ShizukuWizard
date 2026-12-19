# Third-Party Notices

**ShizukuWizard** (`shizuku-wizard`) is licensed under the **GNU Affero General Public License v3.0 (AGPL-3.0-only)** — see [LICENSE](LICENSE).

This repository contains **zero** third-party copyrighted art assets, game screenshots, UI image templates, proprietary binaries, or pre-bundled models (the single image `docs/images/dashboard-preview.png` is an anonymized preview of ShizukuWizard's own UI). Developers running from source download the required open-source runtime tools locally via `scripts/setup_tools.ps1` / `scripts/download_tools.py`, while official GitHub Releases ship an all-in-one standalone executable bundling the Apache-2.0 ADB and PP-OCRv6 small components listed below.

## Third-Party Software & Models Used

| Component | Purpose | License | Upstream |
|---|---|---|---|
| **MaaFramework (`maafw`)** | Local OCR execution & runtime bindings | LGPL-3.0-only | https://github.com/MaaXYZ/MaaFramework |
| **MaaAgentBinary** | Auxiliary binary package shipped with MaaFramework | AGPL-3.0-only | https://github.com/MaaXYZ/MaaFramework |
| **PaddleOCR / PP-OCRv6 small ONNX** (via MaaCommonAssets) | Local offline CJK/Japanese text recognition | Apache-2.0 | https://github.com/PaddlePaddle/PaddleOCR |
| **Android SDK Platform-Tools (`adb`)** | Standard Android Debug Bridge for screen capture & touch input | Apache-2.0 | https://developer.android.com/tools/releases/platform-tools |
| **Pillow (PIL Fork)** | Local image cropping, Gaussian blur preview & pixel statistics | MIT-CMU | https://github.com/python-pillow/Pillow |
| **PySide6-Essentials (Qt 6)** | Pure-native desktop GUI (QtCore/QtGui/QtWidgets/QtSvg; no QtWebEngine) | LGPL-3.0-only | https://www.qt.io/qt-for-python |
| **Google Material Symbols Rounded (SVG)** | Offline vector UI icons for the desktop app | Apache-2.0 | https://github.com/google/material-design-icons |
| **Sarasa Gothic SC & Sarasa Mono SC (更纱黑体 SC / 更纱等宽黑体 SC)** | Bundled Regular & Bold CJK/Latin UI and monospace fonts (`gui/assets/fonts/*.ttf`) | SIL Open Font License 1.1 (OFL-1.1) | https://github.com/be5invis/Sarasa-Gothic |
| **Moesekai (`pjsk.moe`) & Sekai-World Public Metadata** | Optional runtime-only online lookup (cached locally under git-ignored `work/`) for JP event/chapter title calibration and continuous-reading dialogue matching | Community public data endpoints (attributed per Moesekai notice) | https://pjsk.moe / https://github.com/StarMoe-org/Moesekai |

## Disclaimer

- ShizukuWizard is an independent, unofficial, non-commercial open-source reading automation wizard designed for the Japanese Android version of *Project SEKAI COLORFUL STAGE! feat. Hatsune Miku* (PJSK), operating strictly through external Android ADB screen capture and touch input.
- It is not affiliated with, endorsed by, or connected to SEGA Corporation, Colorful Palette Inc., or Crypton Future Media, INC. All game titles and trademarks belong to their respective owners and are mentioned solely for nominative compatibility description.
- It does not inject into any mobile application process, modify memory or network traffic, or redistribute any third-party visual assets.
- Note: ShizukuWizard runs via standard PC ADB and is not affiliated with the Android open-source tool *RikkaApps/Shizuku*.
