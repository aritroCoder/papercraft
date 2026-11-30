from threading import Event

import pytest
from PySide6.QtCore import QPoint, QPointF, QSettings, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtWidgets import QApplication, QPushButton

from papercraft.ai import ChatStore, Connection
from papercraft.chat import ChatPanel
from papercraft.library import Paper
from papercraft.rich_text import ChatText
from papercraft.themes import THEMES, apply_theme


@pytest.mark.parametrize("theme", THEMES.values(), ids=THEMES.keys())
def test_citations_wrap_and_messages_reflow_at_sidebar_width(qtbot, qapp, library, tmp_path, theme):
    store = ChatStore(library)
    store.save_connection(Connection(model="test.model", name="My Bedrock connection"))
    path = str(tmp_path / "paper.pdf")
    prose = (
        "The paper’s main contribution is **a dynamic reputation framework** for selecting "
        "and coordinating agents based on observed performance.\n\n"
        "- **An interactive rating network:** Agents generate solutions and evaluate one "
        "another across multiple rounds.\n"
        "- **A reputation mechanism:** Scores guide future selection.\n\n"
        + " ".join(f"[p. {page}]" for page in range(2, 10))
    )
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    panel = ChatPanel(store, settings, lambda _path: "")
    qtbot.addWidget(panel)
    apply_theme(qapp, theme, panel)
    panel.resize(560, 800)
    panel.show()
    for wide_equation in (False, True):
        answer = prose
        if wide_equation:
            answer += (
                "\n\n$$" + "+".join(rf"\frac{{x_{{{i}}}}}{{y_{{{i}}}}}" for i in range(20)) + "$$"
            )
        store.clear(panel.conversation)
        store.append(
            panel.conversation,
            {
                "question": "Summarize the main contribution.",
                "answer": answer,
                "connection": "My Bedrock connection",
                "pages": list(range(2, 10)),
                "legacy_path": path,
            },
        )
        panel.set_paper(Paper(path, title="A research paper"))
        panel.render()
        content = next(widget for widget in panel.findChildren(ChatText) if widget.source == answer)
        card = content.parentWidget()
        citations = [
            button for button in card.findChildren(QPushButton) if button.text().startswith("p. ")
        ]
        assert len(citations) == 8
        heights = []
        for width in (560, 320, 420):
            panel.setFixedWidth(width)
            qtbot.wait(80)  # Deliver Qt's queued text sizing and nested layout passes.
            viewport = panel.scroll.viewport().width()
            assert panel.scroll.widget().width() == viewport
            assert card.width() <= viewport
            assert content.width() <= viewport - 24
            assert bool(content.horizontalScrollBar().maximum()) == wide_equation
            heights.append(content.height())
            for button in citations:
                assert card.contentsRect().contains(button.geometry())
                assert button.geometry().top() >= content.geometry().bottom()
            if width == 320:
                assert len({button.y() for button in citations}) > 1
            copy = card.findChild(QPushButton, "copyMessage")
            assert card.contentsRect().contains(copy.geometry())
        assert heights[1] > heights[0]
        with qtbot.waitSignal(panel.page_requested) as signal:
            citations[-1].click()
        assert signal.args == [8]  # Page nine, zero-based native PDF navigation.


def _dense_math_answer(prefix="Section"):
    return "\n\n".join(
        f"## {prefix} {i}\n\n"
        f"Inline math $x_{i} = \\frac{{a}}{{b}}$ with prose that wraps in the chat pane.\n\n"
        f"$$\nC_1(s, w) = 0, \\quad C_2(s, w) = 0\n$$\n\n"
        f"| Wire | Constraint |\n| --- | --- |\n| Add | $a + b = c$ |"
        for i in range(6)
    )


def test_chat_text_layout_stabilizes_and_yields_vertical_wheel_to_scroll_area(
    qtbot, qapp, library, tmp_path
):
    store = ChatStore(library)
    store.save_connection(Connection(model="test.model", name="Model"))
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    panel = ChatPanel(store, settings, lambda _path: "")
    qtbot.addWidget(panel)
    apply_theme(qapp, THEMES["Margin"], panel)
    panel.resize(420, 640)
    panel.show()
    wide_eq = "$$" + "+".join(rf"\frac{{x_{{{i}}}}}{{y_{{{i}}}}}" for i in range(20)) + "$$"
    for i in range(2):
        store.append(
            panel.conversation,
            {
                "question": f"Explain section {i}",
                "answer": _dense_math_answer(f"Turn {i}") + "\n\n" + wide_eq,
                "connection": "Model",
            },
        )
    panel.render()
    qtbot.wait(80)

    texts = panel.scroll.findChildren(ChatText)
    assert texts
    spurious = []
    for widget in texts:
        assert widget.verticalScrollBar().maximum() == 0
        widget.document().documentLayout().documentSizeChanged.connect(
            lambda _sz, w=widget: spurious.append(("size", id(w)))
        )
        widget.verticalScrollBar().rangeChanged.connect(
            lambda lo, hi, w=widget: spurious.append(("range", id(w), lo, hi))
        )
    for _ in range(5):
        qapp.processEvents()
    assert not spurious

    wide_widget = texts[-1]
    assert wide_widget.horizontalScrollBar().maximum() > 0
    vertical_wheel = QWheelEvent(
        QPointF(40, 40),
        QPointF(40, 40),
        QPoint(0, 0),
        QPoint(0, -120),
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
        Qt.ScrollPhase.NoScrollPhase,
        False,
    )
    QApplication.sendEvent(wide_widget.viewport(), vertical_wheel)
    assert not vertical_wheel.isAccepted()
    assert wide_widget.verticalScrollBar().value() == 0

    horizontal_wheel = QWheelEvent(
        QPointF(40, 40),
        QPointF(40, 40),
        QPoint(0, 0),
        QPoint(-120, 0),
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
        Qt.ScrollPhase.NoScrollPhase,
        False,
    )
    QApplication.sendEvent(wide_widget.viewport(), horizontal_wheel)
    assert horizontal_wheel.isAccepted()
    assert wide_widget.horizontalScrollBar().value() > 0


@pytest.mark.parametrize("use_side_chat", [False, True])
def test_chat_scroll_position_stays_put_across_send_progress_and_response(
    qtbot, qapp, library, tmp_path, monkeypatch, use_side_chat
):
    store = ChatStore(library)
    store.save_connection(Connection(model="test.model", name="Model"))
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    root_panel = ChatPanel(store, settings, lambda _path: "")
    qtbot.addWidget(root_panel)
    apply_theme(qapp, THEMES["Margin"], root_panel)
    root_panel.resize(420, 640)
    root_panel.show()

    if use_side_chat:
        root_panel.open_side({"text": "Selected passage", "page": None, "title": "Origin"})
        panel = root_panel.side_pane.panel
        qtbot.addWidget(root_panel.side_pane)
    else:
        panel = root_panel

    for i in range(3):
        panel.store.append(
            panel.conversation,
            {
                "question": f"Earlier question {i}",
                "answer": _dense_math_answer(f"Earlier {i}"),
                "connection": "Model",
            },
        )
    panel.render()
    qtbot.wait(80)

    scroll_bar = panel.scroll.verticalScrollBar()
    assert scroll_bar.maximum() > 800
    reading_pos = scroll_bar.maximum() // 2
    scroll_bar.setValue(reading_pos)
    qtbot.wait(20)

    prior_widgets = list(panel.scroll.findChildren(ChatText))
    moves = []
    scroll_bar.valueChanged.connect(moves.append)

    progressed, release = Event(), Event()

    def reply(_connection, _secrets, _body, tools):
        tools.progress(
            {"id": "step-1", "label": "Reading paper", "detail": "Page 1", "state": "running"}
        )
        tools.progress(
            {"id": "step-1", "label": "Reading paper", "detail": "Page 1", "state": "done"}
        )
        progressed.set()
        assert release.wait(5)
        return _dense_math_answer("Follow-up"), {"outputTokens": 40}

    monkeypatch.setattr("papercraft.chat.paper_reply", reply)
    panel.composer.setPlainText("Tell me more")
    try:
        panel.send()
        qtbot.waitUntil(progressed.is_set)
        qtbot.waitUntil(
            lambda: panel.activity_label and "Reading paper" in panel.activity_label.text()
        )
        assert scroll_bar.value() == reading_pos
        assert not moves
    finally:
        release.set()
        qtbot.waitUntil(lambda: panel.job is None)

    qtbot.wait(80)
    assert scroll_bar.value() == reading_pos
    assert not moves
    # Existing turn widgets stay mounted in place rather than rebuilding on every update.
    current_widgets = set(panel.scroll.findChildren(ChatText))
    assert all(widget in current_widgets for widget in prior_widgets)
    if use_side_chat:
        root_panel.close_side()


def test_saved_history_renders_only_once_the_panel_is_shown(qtbot, library, tmp_path):
    store = ChatStore(library)
    conversation = store.create_conversation()
    store.append(conversation, {"question": "Hidden until shown", "answer": "$x$"})
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    settings.setValue("chat/active", conversation)
    panel = ChatPanel(store, settings, lambda _path: "")
    qtbot.addWidget(panel)
    rendered = lambda: any(t.source == "$x$" for t in panel.findChildren(ChatText))  # noqa: E731
    assert not rendered()
    panel.show()
    qtbot.waitUntil(rendered)
