"""Five reading themes, expressed through native widget palettes and styles."""

from dataclasses import dataclass

from PySide6.QtGui import QColor, QFontDatabase, QPalette
from PySide6.QtWidgets import QApplication


@dataclass(frozen=True)
class Theme:
    name: str
    background: str
    sidebar: str
    paper: str
    ink: str
    muted: str
    line: str
    accent: str
    selection: str
    sidebar_ink: str = ""
    sidebar_muted: str = ""
    serif: bool = True
    radius: int = 6


THEMES = {
    "Fieldnotes": Theme(
        "Fieldnotes",
        "#f8f7f1",
        "#eeeee4",
        "#fffef9",
        "#30392b",
        "#737b69",
        "#dedfd1",
        "#526744",
        "#e0e6d6",
    ),
    "Margin": Theme(
        "Margin",
        "#fcfcff",
        "#f2f5fc",
        "#ffffff",
        "#183c78",
        "#6c7e9e",
        "#dce4f3",
        "#3569ce",
        "#e4edff",
        radius=12,
    ),
    "Moss": Theme(
        "Moss",
        "#dfe5dc",
        "#263e34",
        "#f8f8ef",
        "#2b4438",
        "#718272",
        "#d5ddcf",
        "#365f46",
        "#3b5544",
        sidebar_ink="#eef1e5",
        sidebar_muted="#aebfae",
        radius=14,
    ),
    "Prism": Theme(
        "Prism",
        "#f0edf8",
        "#f8f6fd",
        "#ffffff",
        "#3d3457",
        "#857a98",
        "#e3dced",
        "#7660ab",
        "#e9e1f6",
        serif=False,
        radius=12,
    ),
    "Still": Theme(
        "Still",
        "#ffffff",
        "#fafafa",
        "#ffffff",
        "#27272b",
        "#85858b",
        "#ededf0",
        "#36373c",
        "#eeeeef",
        serif=False,
        radius=5,
    ),
}


def context_muted(theme):
    """Keep compact context controls readable against their paper surface."""

    def luminance(color):
        values = [color.redF(), color.greenF(), color.blueF()]
        linear = [v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4 for v in values]
        return sum(v * weight for v, weight in zip(linear, (0.2126, 0.7152, 0.0722), strict=True))

    color, background = QColor(theme.muted), luminance(QColor(theme.paper))
    while (max(luminance(color), background) + 0.05) / (
        min(luminance(color), background) + 0.05
    ) < 4.5:
        color = color.darker(105)
    return color.name()


def serif_family() -> str:
    available = set(QFontDatabase.families())
    return next(
        (f for f in ("Georgia", "Iowan Old Style", "Noto Serif", "DejaVu Serif") if f in available),
        "Times New Roman",
    )


def apply_theme(app: QApplication, theme: Theme, window=None):
    # Scope application-window styles to that window. Global stylesheet changes
    # repolish unrelated widgets, including windows pending deferred deletion.
    target = window if window is not None else app
    if target.property("papercraftTheme") == theme.name:
        return
    target.setProperty("papercraftTheme", theme.name)
    t = theme
    context_dim = context_muted(t)
    if not app.property("papercraftFusion"):
        app.setStyle("Fusion")
        app.setProperty("papercraftFusion", True)
    palette = QPalette()
    for role, color in {
        QPalette.ColorRole.Window: t.background,
        QPalette.ColorRole.WindowText: t.ink,
        QPalette.ColorRole.Base: t.paper,
        QPalette.ColorRole.AlternateBase: t.sidebar,
        QPalette.ColorRole.Text: t.ink,
        QPalette.ColorRole.Link: t.accent,
        QPalette.ColorRole.LinkVisited: t.accent,
        QPalette.ColorRole.Mid: t.line,
        QPalette.ColorRole.Button: t.paper,
        QPalette.ColorRole.ButtonText: t.ink,
        QPalette.ColorRole.Highlight: t.accent,
        QPalette.ColorRole.HighlightedText: "#ffffff",
        QPalette.ColorRole.ToolTipBase: t.paper,
        QPalette.ColorRole.ToolTipText: t.ink,
        QPalette.ColorRole.PlaceholderText: t.muted,
    }.items():
        palette.setColor(role, QColor(color))
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text, QColor(t.muted))
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.ButtonText, QColor(t.muted))
    app.setPalette(palette)
    font = QFontDatabase.systemFont(QFontDatabase.SystemFont.GeneralFont)
    available = set(QFontDatabase.families())
    sans = next(
        (
            name
            for name in ("Inter", "Segoe UI", "SF Pro Text", "Noto Sans", "DejaVu Sans")
            if name in available
        ),
        font.family(),
    )
    font.setFamily(sans)
    font.setPointSize(10)
    app.setFont(font)
    family = serif_family() if t.serif else font.family()
    side_ink, side_muted = t.sidebar_ink or t.ink, t.sidebar_muted or t.muted
    sheet = t.paper if t.name == "Moss" else t.background
    abstract_bg = t.paper if t.name == "Prism" else sheet
    soft = "#e3e9d7" if t.name == "Moss" else t.selection
    chat = {
        "Fieldnotes": "#f8f7f1",
        "Margin": "#fbfcff",
        "Moss": "#f0f2e9",
        "Prism": "#f6f3fc",
        "Still": "#ffffff",
    }[t.name]
    side_line = "#43594a" if t.name == "Moss" else t.line
    title_size = {"Fieldnotes": 39, "Margin": 42, "Moss": 37, "Prism": 34, "Still": 33}[t.name]
    target.setStyleSheet(f"""
        QWidget {{ font-family: "{sans}"; font-size: 13px; }}
        QFrame#windowShell, QWidget#settingsPage {{ background: {t.background};
            border: 1px solid {t.line};
            }}
        QFrame#windowbar {{ background: {t.sidebar};
            border: none;
            border-bottom: 1px solid {side_line};
            }}
        QLabel#windowCaption, QLabel#windowSubtitle {{ color: {side_muted}; font-size: 11px; }}
        QToolButton#windowControl, QToolButton#windowClose, QToolButton#windowMenu {{
            background: transparent; border: none; border-radius: 0; padding: 0;
        }}
        QToolButton#windowControl:hover, QToolButton#windowMenu:hover {{ background: {t.selection};
            }}
        QToolButton#windowClose:hover {{ background: #df5a53; }}
        QToolButton::menu-indicator {{ image: none; width: 0; }}
        QFrame#statusStrip {{ background: {t.background};
            border: none;
            border-top: 1px solid {t.line};
            }}
        QLabel#statusMessage, QLabel#statusDetail {{ color: {t.muted}; font-size: 10px; }}
        QFrame#settingsNav {{ background: {t.sidebar};
            border: none;
            border-right: 1px solid {side_line};
            }}
        QFrame#settingsNav QLabel {{ color: {side_ink}; }}
        QFrame#settingsNav QLabel#sectionLabel {{ color: {side_muted}; }}
        QFrame#settingsNav QPushButton {{ color: {side_ink}; border-color: {side_line}; }}
        QFrame#settingsNav QPushButton:hover {{ background: {t.selection}; }}
        QFrame#settingsNav QPushButton:disabled {{ color: {side_muted}; }}
        QLabel#settingsTitle {{ font: 30px "{family}"; }}
        QFrame#tagPopup, QFrame#tagEditor {{ background: {t.paper};
            color: {t.ink}; border: 1px solid {t.line}; border-radius: {t.radius}px; }}
        QFrame#tagPopup QCheckBox {{ color: {t.ink}; spacing: 8px; padding: 4px 0; }}
        QFrame#tagPopup QListWidget, QListWidget#tagCatalog {{ color: {t.ink}; }}
        QFrame#tagPopup QListWidget::item, QListWidget#tagCatalog::item {{
            padding: 4px 6px; border-radius: {t.radius}px; }}
        QFrame#tagPopup QListWidget::item:selected, QListWidget#tagCatalog::item:selected {{
            background: {soft}; color: {t.ink}; }}
        QPushButton#settingsNavButton {{ border: none;
            color: {side_ink};
            text-align: left;
            padding: 12px;
            }}
        QPushButton#settingsNavButton:checked {{ background: {t.selection}; color: {side_ink}; }}
        QFrame#settingsNav QListWidget::item {{ padding: 12px 8px;
            color: {side_ink};
            border-radius: 6px;
            }}
        QFrame#settingsNav QListWidget::item:selected {{ background: {t.selection};
            color: {side_ink};
            }}

        QWidget#explorePanel {{ background: {t.background}; color: {t.ink}; }}
        QLabel#explorePaperTitle {{ font: 22px "{family}"; color: {t.ink}; }}
        QLabel#exploreMuted {{ color: {t.muted}; font-size: 11px; }}
        QWidget#exploreNoticeBanner {{ background: {soft}; border-radius: {t.radius}px; }}
        QLabel#exploreNoticeText {{ color: {t.ink}; font-size: 11px; }}
        QPushButton#exploreNoticeClose {{ background: transparent; border: none; padding: 3px; }}
        QPushButton#exploreNoticeClose:hover {{ background: {t.paper}; }}
        QScrollArea#exploreInspector, QScrollArea#exploreInspector > QWidget > QWidget {{
            background: {t.paper}; border-radius: {t.radius}px; }}
        QTabWidget#paperPreviewTabs::pane {{ background: {t.background};
            border: 1px solid {t.line}; border-radius: {t.radius}px; }}
        QTabWidget#paperPreviewTabs QTabBar::tab {{ background: {t.background};
            color: {t.muted}; padding: 7px 12px; border: 1px solid {t.line};
            border-top-left-radius: {t.radius}px; border-top-right-radius: {t.radius}px; }}
        QTabWidget#paperPreviewTabs QTabBar::tab:selected {{ background: {t.paper};
            color: {t.accent}; border-bottom-color: {t.paper}; }}
        QWidget#referenceView {{ background: {t.background}; border: none; }}
        QFrame#referenceColumn {{ background: {soft}; border: none;
            border-radius: {t.radius}px; }}
        QPushButton#workspaceSwitch {{ text-align: left; padding: 10px;
            border-radius: {t.radius}px; font-size: 13px; }}
        QMainWindow, QWidget#workspace, QWidget#main, QStackedWidget {{
            background: {t.background}; color: {t.ink};
        }}
        QLabel {{ background: transparent; color: {t.ink}; }}
        QWidget#sidebar {{ background: {t.sidebar}; border-right: 1px solid {t.line}; }}
        QWidget#sidebar QLabel {{ color: {side_ink}; }}
        QWidget#sidebar QLabel[muted="true"] {{ color: {side_muted}; }}
        QWidget#chatPanel {{ background: {chat}; border-left: 1px solid {t.line}; }}
        QFrame#chatHistoryHeader, QFrame#chatThreadHeader {{
            background: {chat}; border: none; border-bottom: 1px solid {t.line}; }}
        QLabel#chatHistoryTitle {{ font-size: 23px; font-weight: 600; }}
        QPushButton#chatHistoryNew {{ background: {t.accent}; color: white;
            border-color: {t.accent}; border-radius: 7px; padding: 7px 10px;
            font-size: 12px; font-weight: 600; }}
        QPushButton#chatHistoryNew:hover, QPushButton#chatHistoryNew:focus {{
            border-color: {t.ink}; }}
        QPushButton#chatHistoryBack {{ color: {t.accent}; text-align: left;
            padding: 4px; border: 1px solid transparent; border-radius: 5px;
            font-size: 13px; font-weight: 600; }}
        QPushButton#chatHistoryBack:hover {{ background: {soft}; }}
        QPushButton#chatHistoryBack:focus {{ border-color: {t.accent}; }}
        QPushButton#chatHistoryBack:disabled {{ color: {t.muted}; }}
        QLineEdit#chatHistorySearch {{ background: {t.paper}; padding: 7px 10px;
            border-radius: 7px; }}
        QListWidget#chatHistoryList {{ padding: 0 8px 8px; }}
        QDialog#sideChatPane {{ background: {chat}; border: 1px solid {t.line};
            border-radius: {t.radius}px; }}
        QDialog#sideChatPane QWidget#chatPanel {{ border: none; }}
        QWidget#chatMessages {{ background: {chat}; }}
        QLabel#chatTitle {{ font: 25px "{family}"; color: {t.ink}; }}
        QWidget#chatPanel QLabel#chatTitle {{
            font: 600 21px "{sans}"; color: {t.ink}; }}
        QDialog#sideChatPane QLabel#chatTitle {{ font-size: 17px; }}
        QLabel#chatPaper {{ color: {t.muted}; font-size: 12px; }}
        QLabel#chatPrompt {{ font: 19px "{family}"; padding: 10px 0; }}
        QLabel#chatStatus {{ color: {t.muted}; font-size: 11px; }}
        QLabel#messageRole {{ color: {t.accent}; font-size: 10px; font-weight: 600; }}
        QLabel#messageQuote {{ color: {t.muted}; font-size: 12px; }}
        QTextEdit#chatText {{ background: transparent; color: {t.ink};
            font-size: 13px; border: none; padding: 0; }}
        QFrame#userMessage {{ background: {soft}; border: none;
            border-radius: {t.radius}px; }}
        QFrame#assistantMessage {{ background: transparent; }}
        QFrame#quoteCard {{ background: {t.background}; border-left: 2px solid {t.accent};
            border-radius: {t.radius}px; }}
        QPushButton#copyMessage {{ padding: 0; }}
        QPushButton#suggestion {{ text-align: left; font-size: 12px; padding: 11px; }}
        QLabel#brand {{ font: 25px "{family}"; }}
        QLabel#eyebrow {{ color: {t.accent}; font-size: 10px; font-weight: 600;
            letter-spacing: 2px; }}
        QLabel#title {{ font: {"400" if t.serif else "500"} {title_size}px "{family}"; }}
        QLabel#emptyTitle {{ font: 34px "{family}"; }}
        QLabel[muted="true"] {{ color: {t.muted}; font-size: 12px; }}
        QLabel#sectionLabel {{ color: {t.muted}; font-size: 10px;
            font-weight: 600; letter-spacing: 2px; }}
        QTextEdit#abstractText {{ font: 16px "{family}"; background: transparent;
            color: {t.ink}; border: none; padding: 0; }}
        QLabel#chip {{ background: {t.paper}; border: 1px solid {t.line};
            border-radius: {t.radius}px; padding: 8px 12px; color: {t.muted}; font-size: 11px; }}
        QWidget#readingSheet {{ background: {sheet}; border-radius: {t.radius}px; }}
        QFrame#abstractCard {{ background: {abstract_bg};
            border-top: 1px solid {t.line};
            border-radius: {t.radius if t.name == "Prism" else 0}px; }}
        QFrame#topbar, QFrame#readerbar {{ border: none; border-bottom: 1px solid {t.line};
            background: {t.background}; }}
        QLineEdit, QPlainTextEdit, QComboBox, QSpinBox, QDoubleSpinBox {{
            background: {t.paper}; color: {t.ink}; border: 1px solid {t.line};
            border-radius: {t.radius}px; padding: 8px 10px; selection-background-color: {t.accent};
            selection-color: white;
        }}
        QComboBox {{ padding-right: 28px; min-height: 18px; }}
        QComboBox#referenceSort {{ padding: 5px 24px 5px 7px; font-size: 11px; }}
        QToolButton#referenceFilter {{ padding: 5px 7px; font-size: 11px; }}
        QComboBox::drop-down {{ border: none; width: 24px; background: transparent; }}
        QComboBox::down-arrow {{ image: none; }}
        QComboBox QAbstractItemView {{ background: {t.paper}; color: {t.ink};
            border: 1px solid {t.line};
            selection-background-color: {soft};
            selection-color: {t.ink};
            padding: 5px; outline: none; }}
        QSpinBox, QDoubleSpinBox {{ padding-right: 22px; }}
        QSpinBox::up-button, QDoubleSpinBox::up-button {{ border: none; width: 20px; }}
        QSpinBox::down-button, QDoubleSpinBox::down-button {{ border: none; width: 20px; }}
        QLineEdit:focus, QPlainTextEdit:focus, QComboBox:focus, QSpinBox:focus {{
            border-color: {t.accent};
        }}
        QWidget#sidebar QLineEdit {{ background: transparent; color: {side_ink}; border: none;
            border-bottom: 1px solid {side_line}; border-radius: 0; padding: 10px 3px; }}
        QWidget#sidebar QComboBox {{ background: transparent;
            color: {side_muted};
            border: none;
            font-size: 11px;
            }}
        QWidget#sidebar QPushButton#folderButton {{
            background: {t.paper if t.name != "Moss" else "#304b3c"};
            color: {side_ink};
            border: 1px solid {side_line};
            text-align: left;
            padding: 10px 12px;
            }}
        QWidget#sidebar QPushButton {{ background: {t.sidebar}; color: {side_ink}; }}
        QWidget#sidebar QPushButton:hover {{ background: {t.selection}; }}
        QWidget#sidebar QPushButton:checked {{ background: {soft}; color: {t.ink}; }}
        QFrame#sidebarTabs {{ background: {"#304b3c" if t.name == "Moss" else t.line};
            border-radius: {t.radius}px; }}
        QFrame#sidebarTabs QPushButton {{ background: transparent; color: {side_muted};
            border: 1px solid transparent; border-radius: {max(t.radius - 2, 3)}px;
            padding: 6px 8px; font-weight: 600; }}
        QFrame#sidebarTabs QPushButton:hover {{ color: {side_ink}; }}
        QFrame#sidebarTabs QPushButton:checked {{ background: {t.paper}; color: {t.ink}; }}
        QFrame#sidebarTabs QPushButton:focus {{ border-color: {t.accent}; }}
        QFrame#notePane, QWidget#noteCanvas {{ background: {t.paper}; border: none; }}
        QLineEdit#noteTitle, QLineEdit#noteTitle:focus {{ background: transparent;
            border: none; border-radius: 0; padding: 2px 0; color: {t.ink};
            font: 600 20px "{sans}"; }}
        QTextEdit#noteText {{ background: transparent; border: none; color: {t.ink};
            font-size: 14px; selection-background-color: {t.accent}; selection-color: white; }}
        QFrame#noteToolbar {{ background: {t.paper}; border: none;
            border-top: 1px solid {t.line}; }}
        QFrame#noteToolbar QPushButton {{ background: transparent; border: 1px solid transparent;
            border-radius: 6px; padding: 4px; }}
        QFrame#noteToolbar QPushButton:hover {{ background: {soft}; }}
        QFrame#noteToolbar QPushButton:checked {{ background: {soft}; border-color: {t.line}; }}
        QFrame#noteToolbar QPushButton:focus {{ border-color: {t.accent}; }}
        QListWidget {{ background: transparent; border: none; outline: 0; }}
        QPushButton, QToolButton {{ background: transparent; border: 1px solid {t.line};
            border-radius: {t.radius}px; padding: 8px 12px; color: {t.ink}; }}
        QPushButton:hover, QToolButton:hover {{ background: {t.paper}; border-color: {t.accent}; }}
        QPushButton:focus, QToolButton:focus {{ border-color: {t.accent}; }}
        QPushButton:disabled, QToolButton:disabled {{ color: {t.muted}; border-color: {t.line}; }}
        QPushButton:checked {{ background: {soft}; color: {t.ink};
            border-color: {t.accent}; }}
        QPushButton#primary {{ background: {t.accent}; color: white;
            border: 1px solid {t.accent}; padding: 12px 21px; font-weight: 600; }}
        QPushButton#primary:hover {{ border: 1px solid {t.ink}; }}
        QPushButton#primary:disabled {{ background: {t.line}; color: {t.muted}; }}
        QToolButton {{ padding: 8px; }}
        QToolButton#iconButton, QPushButton#iconButton {{ background: transparent; border: none;
            border-radius: 5px; padding: 6px; }}
        QToolButton#iconButton:hover, QPushButton#iconButton:hover,
        QToolButton#iconButton:checked {{ background: {soft}; }}
        QPushButton#quietButton {{ padding: 7px 10px; font-size: 12px; }}
        QComboBox#modelPicker {{ background: transparent; border: none;
            border-radius: 4px; padding: 2px;
            color: {context_dim}; font-size: 12px; min-height: 0; }}
        QComboBox#modelPicker:hover {{ color: {t.ink}; }}
        QComboBox#modelPicker::drop-down {{ width: 15px; }}
        QFrame#composerCard {{ background: {t.paper};
            border: 1px solid {t.line};
            border-radius: 14px;
            }}
        QPlainTextEdit#chatComposer {{ background: transparent;
            border: none;
            padding: 0;
            font-size: 13px;
            }}
        QPushButton#sourcePickerButton {{ background: transparent;
            border: none; border-radius: 5px;
            padding: 2px 5px; font-size: 12px; color: {context_dim}; text-align: left; }}
        QPushButton#sourcePickerButton:hover {{ background: {soft}; color: {t.ink}; }}
        QPushButton#sourcePickerButton:focus {{ border: 1px solid {t.muted}; }}
        QPushButton#sourcePickerButton[empty="true"] {{ background: {soft};
            border-radius: 13px; font-size: 19px; text-align: center; padding: 0; }}
        QFrame#paperSourcePopup {{ background: {t.paper}; color: {t.ink};
            border: 1px solid {t.line}; border-radius: 10px; }}
        QLineEdit#sourceSearch, QLineEdit#sourceSearch:focus {{ background: transparent;
            border: none; border-radius: 0; padding: 5px 8px; font-size: 12px; }}
        QListWidget#sourceList {{ background: transparent; border: none; outline: none; }}
        QListWidget#sourceList::item {{ padding: 0; border: none; }}
        QFrame#paperSourcePopup QScrollBar:vertical {{ width: 5px; }}
        QFrame#sourceDivider {{ border: none; background: {t.line}; }}
        QLabel#sourceCount {{ font-size: 11px; color: {context_dim}; }}
        QLabel#sourceEmpty {{ font-size: 12px; color: {t.muted}; padding: 14px; }}
        QPushButton#sourceAction {{ border: none; background: transparent;
            padding: 3px 4px; border-radius: 3px; color: {context_dim}; font-size: 11px; }}
        QPushButton#sourceAction:hover {{ color: {t.ink}; background: {soft}; }}
        QPushButton#sourceAction:focus {{ border: 1px solid {t.muted}; }}
        QPushButton#sourceAction:disabled {{ color: {t.line}; }}
        QFrame#toolActivity {{ border: 1px solid {t.line}; border-radius: {t.radius}px;
            background: transparent; }}
        QFrame#toolActivity QToolButton {{ border: none; color: {t.ink};
            background: transparent; text-align: left; font-size: 12px; }}
        QLabel#toolActivityText {{ font-size: 11px; color: {t.muted}; }}
        QPushButton#sendButton {{ background: {t.ink};
            border: none;
            border-radius: 13px;
            padding: 4px;
            }}
        QPushButton#sendButton:disabled {{ background: {t.line}; }}
        QLabel#chatPrivacy {{ color: {t.muted}; font-size: 10px; }}
        QScrollArea {{ border: none; background: transparent; }}
        QScrollBar:vertical {{ background: transparent; width: 8px; margin: 0; }}
        QScrollBar::handle:vertical {{ background: {t.line}; border-radius: 4px;
            min-height: 30px; }}
        QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
        QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: transparent; }}
        QScrollBar:horizontal {{ background: transparent; height: 8px; margin: 0;
            border: none; }}
        QScrollBar::handle:horizontal {{ background: {t.line}; border-radius: 4px;
            min-width: 36px; }}
        QScrollBar::handle:horizontal:hover {{ background: {t.muted}; }}
        QScrollBar::handle:horizontal:pressed {{ background: {t.accent}; }}
        QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{
            width: 0; border: none; background: transparent; }}
        QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {{
            background: transparent; }}
        QSplitter::handle {{ background: {t.line}; width: 1px; }}
        QSplitter#exploreSplitter::handle:horizontal,
        QSplitter#notesSplitter::handle:horizontal {{
            background: transparent; border-left: 1px solid {t.line}; width: 6px; }}
        QSplitter#exploreSplitter::handle:horizontal:hover,
        QSplitter#notesSplitter::handle:horizontal:hover {{
            background: {soft}; border-left-color: {t.accent}; }}
        QStatusBar {{ background: {t.background}; color: {t.muted}; font-size: 11px; }}
        QProgressBar {{ border: none; background: {t.line}; height: 3px; max-height: 3px; }}
        QProgressBar::chunk {{ background: {t.accent}; }}
        QFrame#annotationPopup {{ background: {t.paper}; color: {t.ink};
            border: 1px solid {t.line}; border-radius: {t.radius}px; }}
        QMenu {{ background: {t.paper}; color: {t.ink}; border: 1px solid {t.line};
            padding: 5px; }}
        QMenu::item {{ padding: 7px 25px; }}
        QMenu::item:selected {{ background: {t.accent}; color: white; }}
        QToolTip {{ background: {t.paper}; color: {t.ink}; border: 1px solid {t.line};
            padding: 5px; }}
    """)
    if t.name == "Margin":
        target.setStyleSheet(
            target.styleSheet()
            + f"""
            QFrame#abstractCard {{ border-top: none; border-left: 2px solid {t.accent}; }}
        """
        )

    if t.name == "Margin":
        target.setStyleSheet(
            target.styleSheet()
            + f"""
            QLabel#brand {{ font-style: italic; }}
            QLabel#chatTitle {{ font-style: italic; }}
            QPushButton#primary {{ border-radius: 21px; }}
            QLabel#chip {{ border-radius: 13px; }}
            QFrame#assistantMessage {{ border-left: 1px solid {t.line}; }}
        """
        )
    elif t.name == "Moss":
        target.setStyleSheet(
            target.styleSheet()
            + f"""
            QWidget#readingSheet {{ border-radius: 3px; border-bottom-right-radius: 30px; }}
            QPushButton#primary {{ border-radius: 21px; }}
            QLabel#chip {{ background: {soft}; border: none; border-radius: 13px; }}
        """
        )
    elif t.name == "Prism":
        target.setStyleSheet(
            target.styleSheet()
            + f"""
            QFrame#abstractCard {{ border: none; }}
            QLabel#chip {{ background: {t.paper};
            color: {t.ink};
            border: none;
            padding: 16px 18px;
            }}
            QFrame#assistantMessage {{ background: {t.paper};
            border: 1px solid {t.line};
            border-radius: 12px;
            }}
            QFrame#topbar {{ border: none; }}
        """
        )
    elif t.name == "Still":
        target.setStyleSheet(
            target.styleSheet()
            + """
            QFrame#abstractCard, QFrame#topbar { border: none; }
            QLabel#chip { background: transparent; border: none; padding: 5px 8px; }
            QTextEdit#abstractText { color: #6b6b73; font-size: 14px; }
            QLabel#brand { font-size: 21px; }
        """
        )
