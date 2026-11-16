"""Preserve TeX while converting publisher abstract markup into displayable text."""

import html
import re

TAG = r"(?:[\w.-]+:)?"
TEX = re.compile(rf"<{TAG}tex-math\b[^>]*>(.*?)</{TAG}tex-math\s*>", re.I | re.S)
ANNOTATION = re.compile(
    rf"<{TAG}annotation\b[^>]*encoding\s*=\s*['\"]"
    rf"(?:application/x-tex|text/(?:x-tex|latex))['\"][^>]*>(.*?)</{TAG}annotation\s*>",
    re.I | re.S,
)
CONTAINER = re.compile(
    rf"<{TAG}(inline-formula|disp-formula|math)\b([^>]*)>(.*?)</{TAG}\1\s*>", re.I | re.S
)
NATIVE_MATH = re.compile(
    r"\\\[.*?\\\]|\\\(.*?\\\)|(?<!\\)\$\$.*?(?<!\\)\$\$|"
    r"(?<!\\)\$(?!\$)(?:\\.|[^$])*?(?<!\\)\$",
    re.S,
)


def abstract_markdown(value):
    fragments = []
    prefix = "\ue000math:"
    while prefix in value:
        prefix += ":"

    def protect(text):
        key = f"{prefix}{len(fragments)}\ue001"
        fragments.append((key, text))
        return key

    def equation(source, display=False):
        source = html.unescape(source.strip().removeprefix("<![CDATA[").removesuffix("]]>")).strip()
        document = re.search(r"\\begin\{document\}(.*?)\\end\{document\}", source, re.S)
        if document:
            source = document[1].strip()
        for left, right in (("$$", "$$"), (r"\[", r"\]"), (r"\(", r"\)"), ("$", "$")):
            if source.startswith(left) and source.endswith(right):
                source = source[len(left) : -len(right)].strip()
                break
        return protect("\n\n$$\n" + source + "\n$$\n\n" if display else r"\(" + source + r"\)")

    def container(match):
        tex = TEX.search(match[3]) or ANNOTATION.search(match[3])
        if not tex:
            return match[0]
        display = match[1].casefold() == "disp-formula" or bool(
            re.search(r"\bdisplay\s*=\s*['\"]block['\"]", match[2], re.I)
        )
        return equation(tex[1], display)

    value = CONTAINER.sub(container, value)
    value = TEX.sub(lambda match: equation(match[1]), value)
    # Protect native delimiters too: x < y ... z > w must not look like an HTML tag.
    value = NATIVE_MATH.sub(lambda match: protect(match[0]), value)
    value = re.sub(
        r"\\begin\{(equation\*?|align\*?|aligned|gather\*?|multline\*?|split)\}"
        r".*?\\end\{\1\}",
        lambda match: equation(match[0], True),
        value,
        flags=re.S,
    )
    value = re.sub(rf"</{TAG}p\s*>", "\n\n", value, flags=re.I)
    value = html.unescape(re.sub(r"<[^>]+>", " ", value))
    value = re.sub(r"[^\S\n]+", " ", value)
    value = re.sub(r"\n{3,}", "\n\n", value).strip()
    for key, text in reversed(fragments):
        value = value.replace(key, text)
    return value
