import pytest
from PySide6.QtCore import QUrl
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPalette, QTextCursor, QTextTable
from PySide6.QtSvg import QSvgRenderer

from papercraft.math_rendering import MathRenderError, render_math
from papercraft.rich_text import MATH_OBJECT, ChatText
from papercraft.themes import THEMES, apply_theme


@pytest.mark.parametrize(
    "source",
    [
        r"E = mc^2",
        r"\frac{\partial\mathcal{L}}{\partial\theta} = \nabla_\theta\mathcal{L}",
        r"\sum_{i=1}^{n} x_i + \int_0^\infty e^{-x^2}\,dx",
        r"\begin{bmatrix} a & b \\ c & d \end{bmatrix}",
        r"\begin{aligned} a &= b + c \\ d &= e + f \end{aligned}",
        r"f(x)=\begin{cases} x^2 & x\geq 0 \\ -x & x<0 \end{cases}",
        r"\mathbb{E}_{x\sim p(x)}\left[\log p_\theta(x)\right]",
        r"\underbrace{a+b+\cdots+z}_{26\text{ terms}}",
        r"\left\lVert\mathbf{x}\right\rVert_2\leq\sqrt{\sum_i x_i^2}",
        r"\newcommand{\R}{\mathbb{R}} x\in\R",
        r"\begin{equation} a=b \tag{1}\end{equation}",
        r"\bra{\psi}\hat{H}\ket{\psi}",
        r"\llbracket W \rrbracket \leftarrow \operatorname{Commit}(W),\ \bm{x} = \argmax_y f(y)",
    ],
)
def test_research_latex_is_standalone_native_svg(qapp, source):
    formula = render_math(source, True)
    assert formula.width_em > 0 and formula.height_em > 0
    renderer = QSvgRenderer(formula.svg.replace("currentColor", "#123456").encode())
    assert renderer.isValid()
    image = QImage(640, 220, QImage.Format.Format_ARGB32)
    image.fill(QColor("white"))
    painter = QPainter(image)
    renderer.render(painter)
    painter.end()
    assert any(
        image.pixelColor(x, y) != QColor("white")
        for x in range(0, 640, 3)
        for y in range(0, 220, 3)
    )


def view(qtbot, source, width=360):
    widget = ChatText()
    widget.resize(width, 500)
    qtbot.addWidget(widget)
    widget.setText(source)
    widget.show()
    qtbot.wait(30)
    return widget


def fragments(widget):
    result = []
    block = widget.document().begin()
    while block.isValid():
        it = block.begin()
        while not it.atEnd():
            fragment = it.fragment()
            if fragment.isValid():
                result.append(fragment)
            it += 1
        block = block.next()
    return result


def test_markdown_structure_and_native_math_objects(qtbot):
    widget = view(
        qtbot,
        r"""# Contribution

**Bold** and *emphasis*, ~~removed~~, and $x^2$.

- First item
- Second item

> A quoted finding.

| Method | Score |
| --- | --- |
| Proposed | **95** |

```python
value = "$not_math$"
```

\[
\frac{1}{1+x}
\]
""",
    )
    assert len(widget.equations) == 2
    assert not widget.math_errors
    pieces = fragments(widget)
    assert sum(f.charFormat().objectType() == MATH_OBJECT for f in pieces) == 2
    assert any(
        f.text() == "Bold" and f.charFormat().fontWeight() >= QFont.Weight.Bold for f in pieces
    )
    assert any(f.text() == "emphasis" and f.charFormat().fontItalic() for f in pieces)
    assert any(f.text() == "removed" and f.charFormat().fontStrikeOut() for f in pieces)
    assert any(
        isinstance(frame, QTextTable) for frame in widget.document().rootFrame().childFrames()
    )
    assert "$not_math$" in widget.toPlainText()
    assert not widget.grab().isNull()


@pytest.mark.parametrize(
    "source",
    [
        r"Inline $\alpha+\beta$.",
        r"Inline \(\alpha+\beta\).",
        "$$\n\\alpha+\\beta\n$$",
        r"\[\alpha+\beta\]",
        r"\begin{align} a&=b+c\\ d&=e \end{align}",
        "> $$\n> x^2\n> $$",
        r"- An item with $x^2$.",
    ],
)
def test_latex_delimiters_and_nested_markdown(qtbot, source):
    widget = view(qtbot, source)
    assert len(widget.equations) == 1
    assert not widget.math_errors


def test_math_looking_code_currency_and_escaped_dollars_remain_literal(qtbot):
    source = r"""The costs are $5 and $10; escape \$x\$.

`$x^2$` and `\(x\)` are code.

```latex
\[\frac{a}{b}\]
$$x$$
```
"""
    widget = view(qtbot, source)
    assert not widget.equations
    assert "$5 and $10" in widget.toPlainText()
    assert r"\frac{a}{b}" in widget.toPlainText()


def test_copy_retains_latex_and_unicode(qtbot):
    widget = view(qtbot, r"Text 😀 with $\frac{1}{2}$ and **bold**.")
    widget.selectAll()
    text = widget.createMimeDataFromSelection().text()
    assert text == r"Text 😀 with $\frac{1}{2}$ and bold."
    assert "\ufffc" not in text
    assert widget.text() == r"Text 😀 with $\frac{1}{2}$ and **bold**."


def test_bad_equations_show_source_without_losing_the_answer(qtbot):
    widget = view(qtbot, r"Before $\notARealCommand{x}$ after. Good $x^2$.")
    assert widget.math_errors == [r"\notARealCommand{x}"]
    assert r"\notARealCommand{x}" in widget.toPlainText()
    assert "Before" in widget.toPlainText() and "after" in widget.toPlainText()
    assert len(widget.equations) == 1
    with pytest.raises(MathRenderError):
        render_math("x" * 16_001, True)


def test_raw_html_images_and_unsafe_links_cannot_load_resources(qtbot, monkeypatch, tmp_path):
    secret = tmp_path / "secret.txt"
    secret.write_text("PRIVATE CANARY")
    widget = view(
        qtbot,
        f"""<script>alert(1)</script>

![remote](https://example.com/tracker.png)
![local]({secret.as_uri()})

[local link]({secret.as_uri()})
""",
    )
    assert "<script>" in widget.toPlainText()
    assert "[Image: remote]" in widget.toPlainText()
    assert "PRIVATE CANARY" not in widget.toPlainText()
    called = []
    monkeypatch.setattr(
        "papercraft.rich_text.QDesktopServices.openUrl", lambda url: called.append(url)
    )
    for url in [secret.as_uri(), "javascript:alert(1)", "data:text/html,test", "https:///bad"]:
        widget.follow_link(QUrl(url))
    assert not called
    widget.follow_link(QUrl("https://example.com/paper"))
    assert len(called) == 1
    with pytest.raises(MathRenderError):
        render_math(r"\href{https://example.com}{click}", False)


def test_wide_equations_scroll_instead_of_clipping_or_stretching_sidebar(qtbot):
    widget = view(
        qtbot, "$$" + "+".join(rf"\frac{{x_{{{i}}}}}{{y_{{{i}}}}}" for i in range(20)) + "$$", 300
    )
    assert widget.width() == 300
    assert widget.horizontalScrollBar().maximum() > 0
    assert widget.height() >= widget.document().size().height()
    widget.horizontalScrollBar().setValue(widget.horizontalScrollBar().maximum())
    assert not widget.grab().isNull()


def test_theme_changes_recolor_math_and_preserve_selection(qtbot, qapp):
    widget = view(qtbot, r"**Evidence**: $\sum_i x_i$ with [paper](https://example.com).")
    cursor = widget.textCursor()
    cursor.setPosition(0)
    cursor.setPosition(8, QTextCursor.MoveMode.KeepAnchor)
    widget.setTextCursor(cursor)
    for theme in THEMES.values():
        apply_theme(qapp, theme)
        qtbot.wait(30)
        assert not widget.math_errors
        assert len(widget.equations) == 1
        assert widget.textCursor().selectedText() == "Evidence"
        widget.grab()
        assert any(
            color == widget.palette().color(QPalette.ColorRole.Text).name()
            for _, color in widget.math_objects.renderers
        )


def test_macro_definitions_do_not_leak_between_equations():
    assert render_math(r"\newcommand{\privatecommand}{x}\privatecommand", True)
    with pytest.raises(MathRenderError):
        render_math(r"\privatecommand", True)


def test_math_survives_document_replacement_and_whitespace(qtbot):
    widget = view(qtbot, r"First $ x^2 $ and second $y$.")
    assert len(widget.equations) == 2
    widget.setText("Replacement **text** with no equations.")
    qtbot.wait(20)
    assert not widget.equations
    assert "Replacement text" in widget.toPlainText()
    widget.setText(r"Again \(\alpha\).")
    qtbot.wait(20)
    assert len(widget.equations) == 1


def test_copy_table_preserves_rows_columns_math_and_unicode(qtbot):
    widget = view(qtbot, "| One | Two |\n| --- | --- |\n| Alpha 😀 | $x^2$ |")
    widget.selectAll()
    copied = widget.createMimeDataFromSelection().text()
    assert copied == "One\tTwo\nAlpha 😀\t$x^2$"
    assert not any(marker in copied for marker in ["\ufdd0", "\ufdd1", "\ufffc"])


def test_copy_rectangular_table_selection_omits_unselected_cells(qtbot):
    widget = view(qtbot, "| One | Two |\n| --- | --- |\n| Alpha | $x^2$ |")
    table = next(
        f for f in widget.document().rootFrame().childFrames() if isinstance(f, QTextTable)
    )
    cursor = table.cellAt(0, 1).firstCursorPosition()
    cursor.setPosition(table.cellAt(1, 1).lastPosition(), QTextCursor.MoveMode.KeepAnchor)
    widget.setTextCursor(cursor)
    assert cursor.hasComplexSelection()
    assert widget.createMimeDataFromSelection().text() == "Two\n$x^2$"
    cursor = table.cellAt(1, 0).firstCursorPosition()
    cursor.setPosition(cursor.position() + 3, QTextCursor.MoveMode.KeepAnchor)
    widget.setTextCursor(cursor)
    assert widget.createMimeDataFromSelection().text() == "Alp"


def test_copy_prose_around_table_keeps_boundaries(qtbot):
    widget = view(qtbot, "Before\n\n| A | B |\n| - | - |\n| 1 | 2 |\n\nAfter")
    widget.selectAll()
    assert widget.createMimeDataFromSelection().text() == "Before\nA\tB\n1\t2\nAfter"
