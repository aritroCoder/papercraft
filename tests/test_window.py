import pytest
from PySide6.QtCore import QSettings, QSize, Qt
from PySide6.QtPdf import QPdfDocument
from PySide6.QtWidgets import QApplication

from papercraft.indexing import index_folder
from papercraft.themes import THEMES
from papercraft.window import MainWindow


def create_window(qtbot, library, tmp_path, folder=""):
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    if folder:
        settings.setValue("folder", str(folder))
    window = MainWindow(library, settings, auto_index=False)
    qtbot.addWidget(window)
    window.show()
    return window


def test_empty_start_and_native_themes(qtbot, library, tmp_path):
    window = create_window(qtbot, library, tmp_path)
    global_stylesheet = QApplication.instance().styleSheet()
    assert window.stack.currentWidget() is window.empty
    assert not hasattr(window, "theme_picker")
    for name in THEMES:
        window.open_settings()
        window.settings_page.theme_cards[name].click()
        window.settings_page.back_button.click()
        assert window.theme.name == name
        assert window.settings.value("theme") == name
        assert window.styleSheet()
        assert QApplication.instance().styleSheet() == global_stylesheet
        window.toggle_sidebar()
        assert not window.sidebar.isVisible()
        window.toggle_sidebar()
        assert window.sidebar.isVisible()
    assert not window.bookmark_button.isEnabled()


def test_background_index_selection_search_and_reader(qtbot, library, make_pdf, tmp_path):
    root = tmp_path / "papers"
    make_pdf(root / "one.pdf", title="Memory and context")
    make_pdf(root / "two.pdf", title="A smaller language model")
    window = create_window(qtbot, library, tmp_path)
    window.set_folder(root)
    qtbot.waitUntil(lambda: window.worker is None, timeout=10000)
    # Rows 0 and 1 are the Seed and Survey headings; new folder papers start in Survey.
    assert window.paper_list.count() == 2 + 2
    assert window.current.title == "A smaller language model"
    window.search.setText("Memory")
    # Both abstracts mention memory; title and abstract search are intentionally supported.
    assert window.paper_list.count() == 2 + 2
    window.search.setText("Memory and context")
    assert window.paper_list.count() == 1 + 2
    window.paper_list.setCurrentRow(2)
    assert window.current.title == "Memory and context"
    assert "compact memory" in window.abstract_label.text()
    window.read_paper()
    qtbot.waitUntil(lambda: window.reader.document.status() == QPdfDocument.Status.Ready)
    assert window.stack.currentWidget() is window.reader
    assert not window.reader.document.render(0, QSize(300, 400)).isNull()
    window.reader.jump(1)
    assert library.get(window.current.path).page == 1
    window.reader.zoom.setCurrentText("150%")
    assert window.reader.view.zoomFactor() == 1.5
    window.reader.search.setText("retrieval")
    qtbot.waitUntil(lambda: window.reader.search_model.count() > 0)
    window.reader.next_match()
    assert window.reader.view.currentSearchResultIndex() >= 0
    window.show_abstract()
    assert window.stack.currentWidget() is window.overview


def test_bookmarks_and_theme_survive_restart(qtbot, library, make_pdf, tmp_path):
    root = tmp_path / "papers"
    path = make_pdf(root / "one.pdf")
    make_pdf(root / "two.pdf", title="Another paper for selection")
    index_folder(library, root)
    window = create_window(qtbot, library, tmp_path, root)
    window.paper_list.setCurrentRow(3)
    window.paper_list.setCurrentRow(2)
    assert window.current.path == str(path)
    window.bookmark_button.click()
    assert library.get(str(path)).bookmarked
    window.set_theme("Moss")
    window.reader.page_changed.emit(str(path), 2)
    window.close()
    reopened = create_window(qtbot, library, tmp_path, root)
    assert reopened.theme.name == "Moss"
    assert reopened.current.path == str(path)
    reopened.only_saved.setChecked(True)
    assert reopened.paper_list.count() == 1 + 2
    reopened.read_paper()
    assert reopened.reader.page.value() == 3


def test_text_is_never_treated_as_markup(qtbot, library, make_pdf, tmp_path):
    root = tmp_path / "papers"
    title = "<b>A paper & its metadata</b>"
    make_pdf(root / "one.pdf", title=title)
    index_folder(library, root)
    window = create_window(qtbot, library, tmp_path, root)
    assert window.title_label.text() == title
    assert window.title_label.textFormat().name == "PlainText"


def test_refresh_does_not_close_reader(qtbot, library, make_pdf, tmp_path):
    root = tmp_path / "papers"
    make_pdf(root / "one.pdf")
    index_folder(library, root)
    window = create_window(qtbot, library, tmp_path, root)
    window.read_paper()
    window.start_index()
    qtbot.waitUntil(lambda: window.worker is None, timeout=10000)
    assert window.stack.currentWidget() is window.reader
    assert window.reader.document.status() == QPdfDocument.Status.Ready


def test_password_unlock_and_cancel(qtbot, library, make_pdf, tmp_path, monkeypatch):
    from pypdf import PdfReader, PdfWriter
    from PySide6.QtWidgets import QInputDialog

    root = tmp_path / "papers"
    path = make_pdf(root / "locked.pdf")
    writer = PdfWriter(clone_from=PdfReader(path))
    writer.encrypt("secret")
    writer.write(path)
    index_folder(library, root)
    window = create_window(qtbot, library, tmp_path, root)
    assert window.current.status == "locked"
    monkeypatch.setattr(QInputDialog, "getText", lambda *args: ("secret", True))
    window.read_paper()
    qtbot.waitUntil(lambda: window.reader.document.status() == QPdfDocument.Status.Ready)
    assert not window.reader.document.render(0, QSize(300, 400)).isNull()
    window.show_abstract()
    monkeypatch.setattr(QInputDialog, "getText", lambda *args: ("", False))
    window.read_paper()
    assert window.stack.currentWidget() is window.overview


def test_deleted_current_paper_selects_remaining_paper(qtbot, library, make_pdf, tmp_path):
    root = tmp_path / "papers"
    first = make_pdf(root / "one.pdf", title="A first paper")
    second = make_pdf(root / "two.pdf", title="B remaining paper")
    index_folder(library, root)
    window = create_window(qtbot, library, tmp_path, root)
    assert window.current.path == str(first)
    first.unlink()
    window.start_index()
    qtbot.waitUntil(lambda: window.worker is None, timeout=10000)
    assert window.current.path == str(second)


def test_themed_chrome_and_settings_navigation(qtbot, library, tmp_path):
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtWidgets import QMenuBar

    window = create_window(qtbot, library, tmp_path)
    assert window.windowFlags() & Qt.WindowType.FramelessWindowHint
    assert not window.findChildren(QMenuBar)
    assert window.resize_controller.edges_at(QPoint(1, 1)) == (Qt.Edge.TopEdge | Qt.Edge.LeftEdge)
    window.title_bar.buttons["maximize"].click()
    assert window.isMaximized()
    assert not window.resize_controller.edges_at(QPoint(1, 1))
    window.title_bar.buttons["maximize"].click()
    assert not window.isMaximized()
    window.statusBar().showMessage("Indexing finished", 20)
    assert window.statusBar().currentMessage() == "Indexing finished"
    qtbot.waitUntil(lambda: window.statusBar().currentMessage() != "Indexing finished")
    window.open_settings()
    dialog = window.settings_page
    assert dialog.window() is window
    assert not dialog.isWindow()
    assert window.workspace_pages.currentWidget() is dialog
    assert dialog.pages.currentIndex() == 1
    dialog.theme_cards["Moss"].click()
    dialog.connections_button.click()
    assert dialog.pages.currentIndex() == 0
    dialog.appearance_button.click()
    assert dialog.theme_cards["Moss"].isChecked()
    dialog.accept()
    assert window.workspace_pages.currentWidget() is window.splitter
    window.open_settings()
    assert window.settings_page is dialog
    assert dialog.theme_cards["Moss"].isChecked()


def test_find_shortcut_opens_collapsed_pdf_search(qtbot, library, make_pdf, tmp_path):
    root = tmp_path / "papers"
    make_pdf(root / "paper.pdf")
    index_folder(library, root)
    window = create_window(qtbot, library, tmp_path, str(root))
    window.read_paper()
    assert not window.reader.search_panel.isVisible()
    window.focus_search()
    assert window.reader.search_panel.isVisible()
    assert window.reader.search_button.isChecked()
    window.reader.search.setText("memory")
    window.activateWindow()
    qtbot.waitUntil(window.isActiveWindow)
    qtbot.keyClick(window.reader.search, Qt.Key.Key_Escape)
    assert not window.reader.search_panel.isVisible()
    assert not window.reader.search_button.isChecked()
    assert window.reader.search.text() == ""
    assert window.reader.isVisible()


def test_settings_preserves_open_paper_and_chat_draft(qtbot, library, make_pdf, tmp_path):
    root = tmp_path / "papers"
    make_pdf(root / "paper.pdf")
    index_folder(library, root)
    window = create_window(qtbot, library, tmp_path, str(root))
    window.read_paper()
    window.reader.jump(1)
    window.chat_button.setChecked(True)
    window.chat.composer.setPlainText("Keep this question")
    window.chat.attach_quote("Keep this passage", 2)
    path = window.reader.path
    window.open_settings()
    window.settings_page.theme_cards["Moss"].click()
    window.settings_page.name.setText("Unfinished connection")
    window.settings_page.back_button.click()
    assert window.workspace_pages.currentWidget() is window.splitter
    assert window.stack.currentWidget() is window.reader
    assert window.reader.path == path
    assert window.reader.view.pageNavigator().currentPage() == 1
    assert window.chat.isVisible()
    assert window.chat.composer.toPlainText() == "Keep this question"
    assert window.chat.quote["text"] == "Keep this passage"
    window.open_settings(page="connections")
    assert window.settings_page.name.text() == "Unfinished connection"
    window.show_abstract()  # Escape returns from Settings without leaving the PDF.
    assert window.workspace_pages.currentWidget() is window.splitter
    assert window.stack.currentWidget() is window.reader


@pytest.mark.parametrize("close_window", [False, True])
def test_settings_navigation_waits_for_active_request(
    qtbot, library, tmp_path, monkeypatch, close_window
):
    from threading import Event

    release = Event()
    started = Event()

    def discover(*_args):
        started.set()
        release.wait(5)
        return [("test.model", "Provider")]

    monkeypatch.setattr("papercraft.settings.discover_models", discover)
    window = create_window(qtbot, library, tmp_path)
    window.open_settings(page="connections")
    page = window.settings_page
    page.discover()
    try:
        qtbot.waitUntil(started.is_set)
        job = page.job
        if close_window:
            window.close()
        else:
            page.back_button.click()
        assert job.cancelled.is_set()
        assert window.isVisible()
        assert window.workspace_pages.currentWidget() is page
    finally:
        release.set()
    qtbot.waitUntil(lambda: page.job is None)
    if close_window:
        qtbot.waitUntil(lambda: not window.isVisible())
    else:
        assert window.workspace_pages.currentWidget() is window.splitter
        window.open_settings(page="connections")
        assert page.close_result is None
        assert page.model.findText("test.model") < 0
