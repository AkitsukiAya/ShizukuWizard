"""Pure-native PySide6 Material You desktop UI for ShizukuWizard.

Zero webviews, zero browser engines; all user-facing strings are loaded from
``shizuku_wizard.i18n``.
"""

from __future__ import annotations

__all__ = ["launch_gui"]


def launch_gui() -> int:
    from shizuku_wizard.gui.app import main

    return main()
