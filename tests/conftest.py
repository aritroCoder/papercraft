import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from reportlab.pdfgen.canvas import Canvas

from papercraft.library import Library


@pytest.fixture(autouse=True)
def offline_metadata(monkeypatch):
    # Routine GUI tests must never depend on a public metadata service.
    monkeypatch.setattr("papercraft.enrichment.lookup_metadata", lambda *_args: {})


@pytest.fixture(autouse=True)
def offline_chat_titles(monkeypatch):
    # Chat replies have their own mocks; automatic naming must also stay offline.
    monkeypatch.setattr(
        "papercraft.chat.bedrock_reply", lambda *_args: ("An automatic chat title", {})
    )


@pytest.fixture
def library(tmp_path):
    return Library(tmp_path / "state" / "library.sqlite3")


@pytest.fixture
def make_pdf():
    def make(path: Path, title="A test of contextual memory", pages=3, abstract=True):
        path.parent.mkdir(parents=True, exist_ok=True)
        canvas = Canvas(str(path))
        canvas.setTitle(title)
        canvas.setAuthor("Maya Chen; Elias Weber")
        for page in range(pages):
            text = canvas.beginText(50, 780)
            text.setFont("Helvetica", 12)
            text.textLine(title)
            if page == 0 and abstract:
                text.textLine("Abstract")
                text.textLine(
                    "We study how a compact memory improves retrieval across long documents."
                )
                text.textLine(
                    "The proposed method keeps context available while reducing repeated work."
                )
            text.textLine("1 Introduction")
            text.textLine("This introduction must not appear in the extracted abstract.")
            text.textLine(f"Page {page + 1} of this test research paper.")
            canvas.drawText(text)
            canvas.showPage()
        canvas.save()
        return path

    return make
