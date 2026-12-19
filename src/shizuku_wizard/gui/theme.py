"""Material You (M3, seed #39C5BB) light/dark color tokens and QSS generator."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ThemePalette:
    mode: str
    primary: str
    on_primary: str
    primary_container: str
    on_primary_container: str
    secondary_container: str
    on_secondary_container: str
    surface: str
    surface_container_lowest: str
    surface_container_low: str
    surface_container: str
    surface_container_high: str
    surface_container_highest: str
    on_surface: str
    on_surface_variant: str
    outline: str
    outline_variant: str
    error: str
    on_error: str
    error_container: str
    on_error_container: str
    ok: str
    ok_bg: str
    warn: str
    warn_bg: str


LIGHT_PALETTE = ThemePalette(
    mode="light",
    primary="#006A65",
    on_primary="#FFFFFF",
    primary_container="#70F7EE",
    on_primary_container="#00201E",
    secondary_container="#CCE8E5",
    on_secondary_container="#051F1E",
    surface="#F4FBF9",
    surface_container_lowest="#FFFFFF",
    surface_container_low="#EFF5F3",
    surface_container="#E9EFED",
    surface_container_high="#E3EAE8",
    surface_container_highest="#DDE4E2",
    on_surface="#161D1C",
    on_surface_variant="#3F4948",
    outline="#6F7978",
    outline_variant="#BEC9C7",
    error="#BA1A1A",
    on_error="#FFFFFF",
    error_container="#FFDAD6",
    on_error_container="#410002",
    ok="#146C2E",
    ok_bg="#C4EED0",
    warn="#9A4700",
    warn_bg="#FFECC4",
)

DARK_PALETTE = ThemePalette(
    mode="dark",
    primary="#4EDAD1",
    on_primary="#003734",
    primary_container="#00504C",
    on_primary_container="#70F7EE",
    secondary_container="#324B49",
    on_secondary_container="#CCE8E5",
    surface="#0E1514",
    surface_container_lowest="#090F0F",
    surface_container_low="#161D1C",
    surface_container="#1A2120",
    surface_container_high="#252B2A",
    surface_container_highest="#2F3635",
    on_surface="#DDE4E2",
    on_surface_variant="#BEC9C7",
    outline="#899391",
    outline_variant="#3F4948",
    error="#FFB4AB",
    on_error="#690005",
    error_container="#93000A",
    on_error_container="#FFDAD6",
    ok="#6DD58C",
    ok_bg="#143D22",
    warn="#FFB77C",
    warn_bg="#4D2600",
)


def get_palette(dark: bool = False) -> ThemePalette:
    return DARK_PALETTE if dark else LIGHT_PALETTE


def build_stylesheet(p: ThemePalette) -> str:
    """Generate the full Material You Qt stylesheet for the given palette."""
    return f"""
    QWidget {{
        color: {p.on_surface};
        background-color: transparent;
    }}

    QMainWindow, QDialog {{
        background-color: {p.surface};
    }}

    QScrollArea {{
        border: none;
        background-color: transparent;
    }}
    QScrollArea > QWidget > QWidget {{
        background-color: transparent;
    }}

    QScrollBar:vertical {{
        width: 8px;
        background: transparent;
        margin: 2px;
    }}
    QScrollBar::handle:vertical {{
        background: {p.outline_variant};
        border-radius: 4px;
        min-height: 28px;
    }}
    QScrollBar::handle:vertical:hover {{
        background: {p.outline};
    }}
    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
        height: 0px;
    }}

    /* Sidebar & Topbar */
    QFrame#NavDrawer {{
        background-color: {p.surface_container_low};
        border-right: 1px solid {p.outline_variant};
    }}
    QFrame#TopBar {{
        background-color: {p.surface};
        border-bottom: 1px solid {p.outline_variant};
    }}
    QFrame#WizardTopBar {{
        background-color: transparent;
        border: none;
    }}

    /* Cards */
    QFrame[card="true"] {{
        background-color: {p.surface_container_lowest};
        border: 1px solid {p.outline_variant};
        border-radius: 20px;
    }}
    QFrame[card="wizard"] {{
        background-color: {p.surface_container_lowest};
        border: 1px solid rgba(190, 201, 199, 0.45);
        border-radius: 26px;
    }}
    QFrame[card="tonal"] {{
        background-color: {p.surface_container};
        border: 1px solid transparent;
        border-radius: 20px;
    }}
    QFrame[card="tonal-selected"] {{
        background-color: {p.surface_container};
        border: 2px solid {p.primary};
        border-radius: 20px;
    }}
    QFrame[card="tile"] {{
        background-color: {p.surface_container_low};
        border: none;
        border-radius: 16px;
    }}
    QFrame[card="stat"] {{
        background-color: {p.surface_container};
        border: none;
        border-radius: 14px;
    }}
    QFrame[card="policy"] {{
        background-color: {p.surface_container_low};
        border: 1px solid {p.outline_variant};
        border-radius: 12px;
    }}
    QFrame[card="check-row"] {{
        background-color: {p.surface_container_low};
        border: none;
        border-radius: 16px;
    }}
    QFrame[card="feed-item"] {{
        background-color: {p.surface_container_low};
        border: none;
        border-radius: 11px;
    }}
    QFrame[card="dev-pick"] {{
        background-color: {p.surface_container_low};
        border: 1.5px solid {p.outline_variant};
        border-radius: 18px;
    }}
    QFrame[card="dev-pick-selected"] {{
        background-color: {p.primary_container};
        border: 1.5px solid {p.primary};
        border-radius: 18px;
    }}
    QFrame[card="alert-warn"] {{
        background-color: {p.warn_bg};
        border: 1.5px solid {p.warn};
        border-radius: 16px;
    }}
    QFrame[card="alert-ok"] {{
        background-color: {p.ok_bg};
        border: 1.5px solid {p.ok};
        border-radius: 16px;
    }}
    QFrame[card="alert-error"] {{
        background-color: {p.error_container};
        border: 1.5px solid {p.error};
        border-radius: 16px;
    }}

    /* Pills & Badges */
    QLabel[pill="step"] {{
        background-color: {p.surface_container_high};
        color: {p.on_surface_variant};
        border: 1px solid transparent;
        border-radius: 14px;
        padding: 0 14px;
        font-size: 12px;
        font-weight: 600;
    }}
    QLabel[pill="step-active"] {{
        background-color: {p.primary_container};
        color: {p.on_primary_container};
        border: 1px solid {p.primary};
        border-radius: 14px;
        padding: 0 14px;
        font-size: 12px;
        font-weight: 700;
    }}
    QLabel[pill="step-done"] {{
        background-color: {p.ok_bg};
        color: {p.ok};
        border: 1px solid transparent;
        border-radius: 14px;
        padding: 0 14px;
        font-size: 12px;
        font-weight: 700;
    }}
    QLabel[pill="status-ok"] {{
        background-color: {p.ok_bg};
        color: {p.ok};
        border-radius: 12px;
        min-height: 24px;
        max-height: 24px;
        padding: 0 12px;
        font-size: 12px;
        font-weight: 700;
    }}
    QLabel[pill="status-wait"] {{
        background-color: {p.secondary_container};
        color: {p.on_secondary_container};
        border-radius: 12px;
        min-height: 24px;
        max-height: 24px;
        padding: 0 12px;
        font-size: 12px;
        font-weight: 700;
    }}
    QLabel[pill="status-warn"] {{
        background-color: {p.warn_bg};
        color: {p.warn};
        border-radius: 12px;
        min-height: 24px;
        max-height: 24px;
        padding: 0 12px;
        font-size: 12px;
        font-weight: 700;
    }}
    QLabel[pill="primary-chip"] {{
        background-color: {p.primary};
        color: {p.on_primary};
        border-radius: 10px;
        min-height: 20px;
        max-height: 20px;
        padding: 0 9px;
        font-size: 11px;
        font-weight: 700;
    }}
    QLabel[pill="policy-item"] {{
        background-color: {p.surface_container_lowest};
        color: {p.on_surface_variant};
        border-radius: 11px;
        min-height: 22px;
        max-height: 22px;
        padding: 0 9px;
        font-size: 11px;
        font-weight: 600;
    }}
    QLabel[pill="serial"] {{
        font-family: "Sarasa Gothic SC", "更纱黑体 SC", "Microsoft YaHei UI", sans-serif;
        font-size: 11px;
        color: {p.on_surface_variant};
    }}
    QLabel[role="muted"] {{
        color: {p.on_surface_variant};
    }}
    QLabel[role="mono-muted"] {{
        font-family: "Sarasa Gothic SC", "更纱黑体 SC", "Microsoft YaHei UI", sans-serif;
        font-size: 11.5px;
        color: {p.on_surface_variant};
    }}

    /* Navigation Buttons */
    QPushButton[nav="true"] {{
        text-align: left;
        min-height: 40px;
        max-height: 40px;
        padding: 0 14px;
        border-radius: 20px;
        border: none;
        background-color: transparent;
        color: {p.on_surface_variant};
        font-size: 13.5px;
        font-weight: 600;
    }}
    QPushButton[nav="true"]:hover {{
        background-color: {p.surface_container_high};
    }}
    QPushButton[nav="active"] {{
        text-align: left;
        min-height: 40px;
        max-height: 40px;
        padding: 0 14px;
        border-radius: 20px;
        border: none;
        background-color: {p.secondary_container};
        color: {p.on_secondary_container};
        font-size: 13.5px;
        font-weight: 700;
    }}

    /* Buttons */
    QPushButton[btn="primary"] {{
        background-color: {p.primary};
        color: {p.on_primary};
        border: none;
        border-radius: 22px;
        padding: 0 22px;
        min-height: 44px;
        font-size: 14px;
        font-weight: 700;
    }}
    QPushButton[btn="primary"]:hover {{
        background-color: {p.primary};
    }}
    QPushButton[btn="primary"]:disabled {{
        background-color: {p.surface_container_highest};
        color: {p.outline};
    }}

    QPushButton[btn="danger"] {{
        background-color: {p.error};
        color: {p.on_error};
        border: none;
        border-radius: 22px;
        padding: 0 22px;
        min-height: 44px;
        font-size: 14px;
        font-weight: 700;
    }}

    QPushButton[btn="tonal"] {{
        background-color: {p.secondary_container};
        color: {p.on_secondary_container};
        border: none;
        border-radius: 18px;
        padding: 0 15px;
        min-height: 36px;
        font-size: 13px;
        font-weight: 700;
    }}
    QPushButton[btn="tonal"]:hover {{
        background-color: {p.primary_container};
        color: {p.on_primary_container};
    }}

    QPushButton[btn="icon"] {{
        background-color: {p.surface_container_low};
        color: {p.on_surface};
        border: 1px solid {p.outline_variant};
        border-radius: 16px;
        padding: 0 12px;
        min-height: 32px;
        font-size: 12px;
        font-weight: 600;
    }}
    QPushButton[btn="icon"]:hover {{
        background-color: {p.surface_container_high};
    }}

    QPushButton[btn="text"] {{
        background-color: transparent;
        color: {p.primary};
        border: none;
        border-radius: 18px;
        padding: 0 14px;
        min-height: 36px;
        font-size: 13px;
        font-weight: 700;
    }}
    QPushButton[btn="text"]:hover {{
        background-color: {p.surface_container_high};
    }}

    QPushButton[btn="text-danger"] {{
        background-color: transparent;
        color: {p.error};
        border: none;
        border-radius: 18px;
        padding: 0 14px;
        min-height: 36px;
        font-size: 13px;
        font-weight: 700;
    }}
    QPushButton[btn="text-danger"]:hover {{
        background-color: {p.error_container};
    }}

    QPushButton[btn="safe-exit"] {{
        background-color: {p.error_container};
        color: {p.on_error_container};
        border: 1.5px solid {p.error};
        border-radius: 18px;
        min-height: 33px;
        max-height: 33px;
        padding: 0 14px;
        font-size: 12.5px;
        font-weight: 700;
    }}
    QPushButton[btn="safe-exit"]:hover {{
        background-color: {p.error};
        color: {p.on_error};
    }}

    QPushButton[btn="warn-outline"] {{
        background-color: transparent;
        color: {p.warn};
        border: 1px solid {p.warn};
        border-radius: 15px;
        padding: 0 13px;
        min-height: 28px;
        max-height: 28px;
        font-size: 12px;
        font-weight: 700;
    }}
    QPushButton[btn="err-outline"] {{
        background-color: transparent;
        color: {p.on_error_container};
        border: 1px solid {p.error};
        border-radius: 15px;
        padding: 0 13px;
        min-height: 28px;
        max-height: 28px;
        font-size: 12px;
        font-weight: 700;
    }}

    /* Goal Option Cards */
    QFrame[goal="normal"] {{
        background-color: {p.surface_container_low};
        border: 1.5px solid {p.outline_variant};
        border-radius: 16px;
    }}
    QFrame[goal="normal"]:hover {{
        background-color: {p.surface_container_high};
    }}
    QFrame[goal="selected"] {{
        background-color: {p.primary_container};
        border: 1.5px solid {p.primary};
        border-radius: 16px;
    }}

    /* Segmented Tabs */
    QPushButton[seg="normal"] {{
        background-color: {p.surface_container_high};
        color: {p.on_surface_variant};
        border: none;
        border-radius: 16px;
        min-height: 32px;
        max-height: 32px;
        padding: 0 16px;
        font-size: 12.5px;
        font-weight: 700;
    }}
    QPushButton[seg="active"] {{
        background-color: {p.primary};
        color: {p.on_primary};
        border: none;
        border-radius: 16px;
        min-height: 32px;
        max-height: 32px;
        padding: 0 16px;
        font-size: 12.5px;
        font-weight: 700;
    }}

    /* Inputs & Log Terminal */
    QLineEdit {{
        background-color: {p.surface_container_low};
        color: {p.on_surface};
        border: 1.5px solid {p.outline_variant};
        border-radius: 12px;
        padding: 8px 12px;
        font-size: 13.5px;
    }}
    QLineEdit:focus {{
        border-color: {p.primary};
        background-color: {p.surface_container_lowest};
    }}

    QPlainTextEdit#LogTerminal {{
        background-color: #101716;
        color: #D2E8E5;
        border: 1px solid #263534;
        border-radius: 16px;
        padding: 12px;
        font-family: "Sarasa Gothic SC", "更纱黑体 SC", "Microsoft YaHei UI", sans-serif;
        font-size: 12px;
    }}

    QProgressBar {{
        border: none;
        border-radius: 4px;
        background-color: {p.surface_container_highest};
        height: 8px;
        text-align: center;
    }}
    QProgressBar::chunk {{
        border-radius: 4px;
        background-color: {p.primary};
    }}

    QSlider {{
        min-height: 24px;
    }}
    QSlider::groove:horizontal {{
        height: 6px;
        background: {p.surface_container_highest};
        border-radius: 3px;
    }}
    QSlider::sub-page:horizontal {{
        background: {p.primary};
        border-radius: 3px;
    }}
    QSlider::handle:horizontal {{
        background: {p.primary};
        width: 14px;
        height: 14px;
        margin: -4px 0;
        border-radius: 7px;
    }}
    """
