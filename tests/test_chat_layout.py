import pytest
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QPushButton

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
