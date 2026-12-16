from papercraft.abstracts import abstract_markdown


def test_native_math_inequalities_and_line_breaks_survive_cleanup():
    source = "<jats:p>Bounds $x<y$ and $z>w$.\n\\[\n\\frac{a}{b}\n\\]</jats:p>"
    result = abstract_markdown(source)
    assert "$x<y$ and $z>w$" in result
    assert "\\[\n\\frac{a}{b}\n\\]" in result
    assert "jats:p" not in result
    assert abstract_markdown("A safe &lt;plain&gt; abstract.") == "A safe <plain> abstract."
