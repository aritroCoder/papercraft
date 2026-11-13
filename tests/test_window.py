from PySide6.QtCore import QSettings, QSize
from PySide6.QtPdf import QPdfDocument

from papercraft.indexing import index_folder
from papercraft.settings import ConnectionSettings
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
    assert window.stack.currentWidget() is window.empty
    assert not hasattr(window, "theme_picker")
    dialog = ConnectionSettings(window.chat_store, window, page="appearance")
    qtbot.addWidget(dialog)
    dialog.show()
    for name in THEMES:
        dialog.theme_cards[name].click()
        assert window.theme.name == name
        assert window.settings.value("theme") == name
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
    assert window.paper_list.count() == 2
    assert window.current.title == "A smaller language model"
    window.search.setText("Memory")
    # Both abstracts mention memory; title and abstract search are intentionally supported.
    assert window.paper_list.count() == 2
    window.search.setText("Memory and context")
    assert window.paper_list.count() == 1
    window.paper_list.setCurrentRow(0)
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


def test_notes_bookmarks_and_theme_survive_restart(qtbot, library, make_pdf, tmp_path):
    root = tmp_path / "papers"
    path = make_pdf(root / "one.pdf")
    make_pdf(root / "two.pdf", title="Another paper for selection")
    index_folder(library, root)
    window = create_window(qtbot, library, tmp_path, root)
    window.paper_list.setCurrentRow(0)
    assert window.current.path == str(path)
    window.notes_button.setChecked(True)
    window.notes_edit.setPlainText("My own note, not extracted metadata")
    # Selection must flush a pending debounced edit to the previous paper.
    window.paper_list.setCurrentRow(1)
    assert library.get(str(path)).notes == "My own note, not extracted metadata"
    window.paper_list.setCurrentRow(0)
    window.bookmark_button.click()
    assert library.get(str(path)).bookmarked
    window.set_theme("Moss")
    window.reader.page_changed.emit(str(path), 2)
    window.close()
    reopened = create_window(qtbot, library, tmp_path, root)
    assert reopened.theme.name == "Moss"
    assert reopened.current.path == str(path)
    assert reopened.notes_edit.toPlainText() == "My own note, not extracted metadata"
    reopened.only_saved.setChecked(True)
    assert reopened.paper_list.count() == 1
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
    dialog = ConnectionSettings(window.chat_store, window, page="appearance")
    qtbot.addWidget(dialog)
    dialog.show()
    assert dialog.pages.currentIndex() == 1
    dialog.theme_cards["Moss"].click()
    dialog.connections_button.click()
    assert dialog.pages.currentIndex() == 0
    dialog.appearance_button.click()
    assert dialog.theme_cards["Moss"].isChecked()
    dialog.accept()
    reopened = ConnectionSettings(window.chat_store, window, page="appearance")
    qtbot.addWidget(reopened)
    assert reopened.theme_cards["Moss"].isChecked()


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
