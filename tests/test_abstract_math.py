import pytest
from PySide6.QtWidgets import QDialog

from papercraft.abstracts import abstract_markdown
from papercraft.explore import ExplorePanel
from papercraft.references import ReferenceGraph, ReferencePaper, parse_work
from papercraft.rich_text import ChatText
from papercraft.themes import THEMES, apply_theme


@pytest.mark.parametrize(
    ("source", "formula", "display"),
    [
        (
            r"<jats:p>Bound <inline-formula><tex-math><![CDATA[x < y]]>"
            r"</tex-math></inline-formula>.</jats:p>",
            "x < y",
            False,
        ),
        (
            r"<jats:disp-formula><jats:tex-math><![CDATA[\frac{a}{b}]]></jats:tex-math></jats:disp-formula>",
            r"\frac{a}{b}",
            True,
        ),
        (
            r'<mml:math display="block"><mml:semantics><mml:mi>x</mml:mi>'
            r'<mml:annotation encoding="application/x-tex">x^2</mml:annotation>'
            r"</mml:semantics></mml:math>",
            "x^2",
            True,
        ),
        (
            "Equation:\n\n" + r"\begin{align} a&=b+c\\ d&=e \end{align}",
            r"\begin{align} a&=b+c\\ d&=e \end{align}",
            True,
        ),
        (
            r"<tex-math><![CDATA[\documentclass{minimal}\begin{document}$x^2$\end{document}]]></tex-math>",
            "x^2",
            False,
        ),
    ],
)
def test_publisher_tex_survives_metadata_cleanup_and_renders(qtbot, source, formula, display):
    item = parse_work({"DOI": "10.1234/test", "title": ["Test"], "abstract": source})
    widget = ChatText()
    qtbot.addWidget(widget)
    widget.setText(item.abstract)
    assert len(widget.equations) == 1
    assert widget.equations[0].source == formula
    assert widget.equations[0].display == display
    assert not widget.math_errors


def test_native_math_inequalities_and_line_breaks_survive_cleanup():
    source = "<jats:p>Bounds $x<y$ and $z>w$.\n\\[\n\\frac{a}{b}\n\\]</jats:p>"
    result = abstract_markdown(source)
    assert "$x<y$ and $z>w$" in result
    assert "\\[\n\\frac{a}{b}\n\\]" in result
    assert "jats:p" not in result
    assert abstract_markdown("A safe &lt;plain&gt; abstract.") == "A safe <plain> abstract."


def panel_with_abstract(qtbot, library, source):
    panel = ExplorePanel(library)
    qtbot.addWidget(panel)
    panel.resize(1100, 760)
    panel.show()
    paper = ReferencePaper("doi:10.1234/test", "Equations in a research abstract", abstract=source)
    graph = ReferenceGraph(nodes={paper.id: paper}, levels={paper.id: 0}, complete=True)
    panel.show_graph(graph)
    panel.select_paper(paper.id)
    qtbot.wait(20)
    return panel


def test_sidebar_renders_full_abstract_and_copy_retains_latex(qtbot, library):
    source = (
        "Research context. " * 130
        + r"Inline $\alpha+\beta$ and \(E=mc^2\)."
        + "\n\n"
        + r"\[\frac{a}{b}=\sum_i x_i\]"
        + "\nFinal conclusion."
    )
    panel = panel_with_abstract(qtbot, library, source)
    assert len(source) > 1800
    assert panel.abstract.text() == source
    assert len(panel.abstract.equations) == 3
    assert not panel.abstract.math_errors
    panel.abstract.selectAll()
    copied = panel.abstract.createMimeDataFromSelection().text()
    assert r"\alpha+\beta" in copied and r"\frac{a}{b}" in copied
    assert "Final conclusion." in copied
    assert "\ufffc" not in copied


def test_abstract_reflows_when_sidebar_is_resized_and_math_tracks_themes(qtbot, qapp, library):
    equation = "+".join(rf"\frac{{x_{{{i}}}}}{{y_{{{i}}}}}" for i in range(16))
    source = "Research evidence and discussion. " * 30 + "\n\n$$" + equation + "$$"
    panel = panel_with_abstract(qtbot, library, source)
    panel.splitter.setSizes([800, 250])
    qtbot.waitUntil(lambda: panel.abstract.horizontalScrollBar().maximum() > 0)
    assert panel.inspector.width() < 300
    narrow_height = panel.abstract.height()
    panel.splitter.setSizes([400, 650])
    qtbot.waitUntil(lambda: panel.inspector.width() > 500)
    qtbot.waitUntil(lambda: panel.abstract.height() < narrow_height)
    for theme in THEMES.values():
        apply_theme(qapp, theme, panel)
        panel.set_theme(theme)
        qtbot.wait(20)
        assert len(panel.abstract.equations) == 1
        assert not panel.abstract.math_errors
        assert not panel.abstract.grab().isNull()
    panel.select_paper("")
    qtbot.wait(20)
    assert panel.abstract.text() == ""
    assert not panel.abstract.equations
    panel.set_theme(THEMES["Margin"])
    qtbot.wait(20)
    assert not panel.abstract.toPlainText()


def test_preview_uses_math_renderer_and_bad_equations_keep_readable_source(
    qtbot, library, monkeypatch
):
    source = r"Good $x^2$ with unsupported $\notARealCommand{x}$ and surrounding text."
    panel = panel_with_abstract(qtbot, library, source)
    assert len(panel.abstract.equations) == 1
    assert panel.abstract.math_errors == [r"\notARealCommand{x}"]
    inspected = []

    def inspect(dialog):
        abstract = dialog.findChild(ChatText)
        assert abstract.text() == source
        assert len(abstract.equations) == 1
        assert r"\notARealCommand{x}" in abstract.toPlainText()
        inspected.append(True)
        return 0

    monkeypatch.setattr(QDialog, "exec", inspect)
    panel.preview_paper()
    assert inspected
