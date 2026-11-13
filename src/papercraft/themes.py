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
    motto: str = "THE READING ROOM"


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
        motto="IDEAS WORTH KEEPING",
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
        motto="MAKE SPACE FOR THOUGHT",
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
        motto="A LITTLE MORE CLARITY",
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
        motto="ONE PAPER AT A TIME",
    ),
}


def serif_family() -> str:
    available = set(QFontDatabase.families())
    return next(
        (f for f in ("Georgia", "Iowan Old Style", "Noto Serif", "DejaVu Serif") if f in available),
        "Times New Roman",
    )


def apply_theme(app: QApplication, theme: Theme):
    t = theme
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
    font.setPointSize(10)
    app.setFont(font)
    family = serif_family() if t.serif else font.family()
    side_ink, side_muted = t.sidebar_ink or t.ink, t.sidebar_muted or t.muted
    sheet = t.paper if t.name == "Moss" else t.background
    abstract_bg = t.paper if t.name == "Prism" else sheet
    app.setStyleSheet(f"""
        QMainWindow, QWidget#workspace, QWidget#main, QStackedWidget {{
            background: {t.background}; color: {t.ink};
        }}
        QLabel {{ background: transparent; color: {t.ink}; }}
        QWidget#sidebar {{ background: {t.sidebar}; border-right: 1px solid {t.line}; }}
        QWidget#sidebar QLabel {{ color: {side_ink}; }}
        QWidget#sidebar QLabel[muted="true"] {{ color: {side_muted}; }}
        QWidget#chatPanel {{ background: {t.paper}; border-left: 1px solid {t.line}; }}
        QWidget#chatMessages {{ background: {t.paper}; }}
        QLabel#chatTitle {{ font: 25px "{family}"; color: {t.ink}; }}
        QLabel#chatPaper {{ color: {t.muted}; font-size: 12px; }}
        QLabel#chatPrompt {{ font: 19px "{family}"; padding: 10px 0; }}
        QLabel#chatStatus {{ color: {t.muted}; font-size: 11px; }}
        QLabel#messageRole {{ color: {t.accent}; font-size: 10px; font-weight: 600; }}
        QLabel#messageQuote {{ color: {t.muted}; font-size: 12px; }}
        QTextEdit#chatText {{ background: transparent; color: {t.ink};
            font-size: 13px; border: none; padding: 0; }}
        QFrame#userMessage {{ background: {t.background}; border: 1px solid {t.line};
            border-radius: {t.radius}px; }}
        QFrame#assistantMessage {{ background: transparent; }}
        QFrame#quoteCard {{ background: {t.background}; border-left: 2px solid {t.accent};
            border-radius: {t.radius}px; }}
        QPushButton#copyMessage {{ padding: 3px 7px; font-size: 11px; }}
        QPushButton#suggestion {{ text-align: left; font-size: 12px; padding: 11px; }}
        QLabel#brand {{ font: 25px "{family}"; }}
        QLabel#eyebrow {{ color: {t.accent}; font-size: 10px; font-weight: 600;
            letter-spacing: 2px; }}
        QLabel#title {{ font: {"400" if t.serif else "500"} 36px "{family}"; }}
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
        QFrame#topbar, QFrame#readerbar {{ border-bottom: 1px solid {t.line};
            background: {t.background}; }}
        QLineEdit, QPlainTextEdit, QComboBox, QSpinBox, QDoubleSpinBox {{
            background: {t.paper}; color: {t.ink}; border: 1px solid {t.line};
            border-radius: 5px; padding: 7px; selection-background-color: {t.accent};
            selection-color: white;
        }}
        QLineEdit:focus, QPlainTextEdit:focus, QComboBox:focus, QSpinBox:focus {{
            border-color: {t.accent};
        }}
        QWidget#sidebar QLineEdit {{ background: {t.sidebar}; color: {side_ink}; }}
        QWidget#sidebar QPushButton {{ background: {t.sidebar}; color: {side_ink}; }}
        QWidget#sidebar QPushButton:hover {{ background: {t.selection}; }}
        QWidget#sidebar QPushButton:checked {{ background: {t.selection}; color: {side_ink}; }}
        QListWidget {{ background: transparent; border: none; outline: 0; }}
        QPushButton, QToolButton {{ background: transparent; border: 1px solid {t.line};
            border-radius: {t.radius}px; padding: 8px 12px; color: {t.ink}; }}
        QPushButton:hover, QToolButton:hover {{ background: {t.paper}; border-color: {t.accent}; }}
        QPushButton:focus, QToolButton:focus {{ border-color: {t.accent}; }}
        QPushButton:disabled, QToolButton:disabled {{ color: {t.muted}; border-color: {t.line}; }}
        QPushButton:checked {{ background: {t.selection}; color: {side_ink};
            border-color: {t.accent}; }}
        QPushButton#primary {{ background: {t.accent}; color: white;
            border: 1px solid {t.accent}; padding: 12px 21px; font-weight: 600; }}
        QPushButton#primary:hover {{ border: 1px solid {t.ink}; }}
        QPushButton#primary:disabled {{ background: {t.line}; color: {t.muted}; }}
        QToolButton {{ padding: 8px; }}
        QScrollArea {{ border: none; background: transparent; }}
        QScrollBar:vertical {{ background: transparent; width: 8px; margin: 0; }}
        QScrollBar::handle:vertical {{ background: {t.line}; border-radius: 4px;
            min-height: 30px; }}
        QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
        QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: transparent; }}
        QSplitter::handle {{ background: {t.line}; width: 1px; }}
        QStatusBar {{ background: {t.background}; color: {t.muted}; font-size: 11px; }}
        QProgressBar {{ border: none; background: {t.line}; height: 3px; max-height: 3px; }}
        QProgressBar::chunk {{ background: {t.accent}; }}
        QMenu {{ background: {t.paper}; color: {t.ink}; border: 1px solid {t.line};
            padding: 5px; }}
        QMenu::item {{ padding: 7px 25px; }}
        QMenu::item:selected {{ background: {t.accent}; color: white; }}
        QToolTip {{ background: {t.paper}; color: {t.ink}; border: 1px solid {t.line};
            padding: 5px; }}
    """)
    if t.name == "Margin":
        app.setStyleSheet(
            app.styleSheet()
            + f"""
            QFrame#abstractCard {{ border-top: none; border-left: 2px solid {t.accent}; }}
        """
        )
