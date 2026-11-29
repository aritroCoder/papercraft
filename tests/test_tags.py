import sqlite3
from dataclasses import replace

import pytest
from PySide6.QtCore import QRect, QSettings, Qt
from PySide6.QtGui import QColor, QPainter, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QColorDialog,
    QMessageBox,
    QStyleOptionViewItem,
    QToolButton,
)

from papercraft.indexing import index_folder
from papercraft.library import Library, Paper
from papercraft.tags import TagChip, paint_tag
from papercraft.themes import THEMES
from papercraft.window import MainWindow


def test_upgrade_legacy_library_keeps_reader_state(library):
    paper = Paper("/papers/one.pdf", "A paper")
    library.upsert("/papers", paper)
    library.set_reader_state(paper.path, notes="Keep my notes", bookmarked=True, page=4)
    with library.connect() as db:
        db.executescript("DROP TABLE paper_tags; DROP TABLE tags; PRAGMA user_version=1;")
    reopened = Library(library.path)
    result = reopened.get(paper.path)
    assert (result.notes, result.bookmarked, result.page, result.tags) == (
        "Keep my notes",
        True,
        4,
        (),
    )
    tag = reopened.save_tag("Methods", "#6292C9")
    reopened.set_paper_tags(paper.path, [tag.id])
    assert Library(library.path).get(paper.path).tags == (tag,)


def test_tags_survive_reindex_removal_return_and_overlapping_roots(library, make_pdf, tmp_path):
    root = tmp_path / "papers"
    child = root / "sub"
    path = make_pdf(child / "one.pdf")
    index_folder(library, root)
    index_folder(library, child)
    tags = [library.save_tag("Methods", "#6292c9"), library.save_tag("To read", "#ca8b59")]
    library.set_paper_tags(str(path), [t.id for t in tags])
    library.set_reader_state(str(path), notes="A note", bookmarked=True, page=2)
    assert index_folder(library, root, force=True).updated == 1
    assert library.papers(str(child))[0].tags == tuple(tags)
    path.unlink()
    index_folder(library, root)
    assert library.papers(str(root)) == []
    make_pdf(path, title="A revised paper")
    index_folder(library, root)
    reopened = Library(library.path)
    paper = reopened.get(str(path))
    assert paper.title == "A revised paper"
    assert paper.tags == tuple(tags)
    assert (paper.notes, paper.bookmarked, paper.page) == ("A note", True, 2)
    renamed = reopened.save_tag("Foundations", "#ffffff", tags[0].id)
    assert reopened.papers(str(root))[0].tags == (renamed, tags[1])
    assert reopened.papers(str(child))[0].tags == (renamed, tags[1])
    assert reopened.tag_usage() == {t.id: 1 for t in tags}
    reopened.delete_tag(renamed.id)
    result = reopened.get(str(path))
    assert result.tags == (tags[1],)
    assert (result.notes, result.bookmarked, result.page) == ("A note", True, 2)


def test_tag_validation_uniqueness_and_atomic_assignments(library):
    tag = library.save_tag("  Straße  ", "#AABBCC")
    assert (tag.name, tag.color) == ("Straße", "#aabbcc")
    with pytest.raises(ValueError, match="already exists"):
        library.save_tag("STRASSE", "#112233")
    for name, color in [
        (" ", "#112233"),
        ("a" * 81, "#112233"),
        ("a\nb", "#112233"),
        ("valid", "red"),
        ("valid", "#abc"),
        ("valid", "#12345678"),
    ]:
        with pytest.raises(ValueError):
            library.save_tag(name, color)
    another = library.save_tag("Methods", "#123456")
    with pytest.raises(ValueError, match="already exists"):
        library.save_tag("strasse", "#112233", another.id)
    with pytest.raises(ValueError, match="no longer exists"):
        library.save_tag("Missing", "#112233", 9999)
    paper = Paper("/one.pdf", "One")
    library.upsert("/", paper)
    library.set_paper_tags(paper.path, [tag.id, tag.id])
    assert library.get(paper.path).tags == (tag,)
    with pytest.raises(ValueError, match="no longer exists"):
        library.set_paper_tags(paper.path, [another.id, 9999])
    assert library.get(paper.path).tags == (tag,)
    with pytest.raises(ValueError, match="no longer in"):
        library.set_paper_tags("/absent.pdf", [])
    library.set_paper_tags(paper.path, [])
    assert library.get(paper.path).tags == ()


def test_no_fixed_tag_limit_and_root_isolation(library):
    tags = [library.save_tag(f"Tag {i:03}", "#123456") for i in range(125)]
    paper = Paper("/one.pdf", "One")
    library.upsert("/a", paper)
    library.upsert("/b", replace(paper, path="/two.pdf"))
    library.set_paper_tags(paper.path, [t.id for t in tags])
    assert library.get(paper.path).tags == tuple(tags)
    assert library.papers("/a")[0].tags == tuple(tags)
    assert library.papers("/b")[0].tags == ()
    assert len(Library(library.path).tags()) == 125


@pytest.fixture
def tagged_window(qtbot, library, make_pdf, tmp_path):
    root = tmp_path / "papers"
    paths = [
        make_pdf(root / f"{i}.pdf", title=title)
        for i, title in enumerate(
            [
                "Alpha methods",
                "Beta foundations",
                "Gamma both",
                "Delta untagged",
            ]
        )
    ]
    index_folder(library, root)
    methods = library.save_tag("Methods", "#6292c9")
    foundations = library.save_tag("Foundations", "#7d9c69")
    for path, tags in zip(
        paths[:3], [[methods.id], [foundations.id], [methods.id, foundations.id]], strict=True
    ):
        library.set_paper_tags(str(path), tags)
    for path in paths[:2]:
        library.set_reader_state(str(path), bookmarked=True)
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    settings.setValue("folder", str(root))
    window = MainWindow(library, settings, auto_index=False)
    qtbot.addWidget(window)
    window.show()
    return window, methods, foundations


def check_tag(picker, tag, checked=True):
    for index in range(picker.list.count()):
        item = picker.list.item(index)
        if item.data(Qt.ItemDataRole.UserRole).id == tag.id:
            item.setCheckState(Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)
            return item
    raise AssertionError("Missing tag")


def titles(window):
    items = [window.paper_list.item(i) for i in range(window.paper_list.count())]
    return {item.text() for item in items if item.data(Qt.ItemDataRole.UserRole)}


@pytest.mark.parametrize("count", [3, 40, 125])
def test_paper_list_shows_every_tag_and_reflows_on_resize(qtbot, tagged_window, monkeypatch, count):
    window, _, _ = tagged_window
    names = ["A long research topic " * 3, "Unbroken" * 10]
    names += [f"Topic {i}" for i in range(count - len(names))]
    tags = [window.library.save_tag(name, "#6292c9") for name in names]
    path = window.current.path
    window.library.set_paper_tags(path, [tag.id for tag in tags])
    window.tags_changed()
    paper_list = window.paper_list
    painted = []

    def record(painter, rect, tag, theme, **kwargs):
        painted.append((tag, QRect(rect)))
        assert kwargs == {"sidebar": True, "wrap": True}
        paint_tag(painter, rect, tag, theme, **kwargs)

    monkeypatch.setattr("papercraft.window.paint_tag", record)
    heights = []
    for width in (480, 240, 480):
        window.splitter.setSizes([width, window.splitter.width() - width])
        qtbot.wait(50)
        item = paper_list.currentItem()
        index = paper_list.indexFromItem(item)
        paper = item.data(Qt.ItemDataRole.UserRole)
        rect = paper_list.visualItemRect(item)
        heights.append(rect.height())
        option = QStyleOptionViewItem()
        option.rect = QRect(0, 0, rect.width(), rect.height())
        pixmap = QPixmap(option.rect.size())
        pixmap.fill(Qt.GlobalColor.transparent)
        painted.clear()
        painter = QPainter(pixmap)
        try:
            paper_list.itemDelegate().paint(painter, option, index)
        finally:
            painter.end()
        assert [tag for tag, _ in painted] == list(paper.tags)
        for i, (_, chip) in enumerate(painted):
            assert option.rect.contains(chip)
            assert chip.top() >= 76
            assert all(not chip.intersects(other) for _, other in painted[:i])
        # The next paper starts after all tags, even for a very tall entry.
        next_rect = paper_list.visualItemRect(paper_list.item(paper_list.row(item) + 1))
        assert next_rect.top() >= rect.top() + rect.height()
    assert heights[1] > heights[0]
    assert heights[2] == heights[0]


def test_combined_filters_any_tag_and_saved_and_search(tagged_window):
    window, methods, foundations = tagged_window
    assert window.filter_button.text() == ""
    assert not any(
        b.toolTip() == "Show bookmarked papers" for b in window.sidebar.findChildren(QToolButton)
    )
    window.filter_button.click()
    assert window.filter_popup.isVisible()
    check_tag(window.filter_popup, methods)
    assert titles(window) == {"Alpha methods", "Gamma both"}
    check_tag(window.filter_popup, foundations)
    assert titles(window) == {"Alpha methods", "Beta foundations", "Gamma both"}
    window.only_saved.setChecked(True)
    assert titles(window) == {"Alpha methods", "Beta foundations"}
    assert window.filter_button.count == 3
    window.search.setText("Gamma")
    assert titles(window) == set()
    assert "0 of 4" in window.filter_popup.results.text()
    window.search.clear()
    window.filter_popup.clear_button.click()
    assert len(titles(window)) == 4
    assert window.filter_button.count == 0
    assert not window.filter_button.isChecked()


def test_assign_tags_while_reader_open_and_keep_keyboard_selection(qtbot, tagged_window):
    window, methods, foundations = tagged_window
    window.new_note()
    window.note_pane.page.text.setPlainText("Unfinished note")
    window.read_paper()
    path = window.current.path
    window.tag_button.click()
    assert window.tag_popup.isVisible()
    item = check_tag(window.tag_popup, foundations)
    window.tag_popup.list.setCurrentItem(item)
    window.tag_popup.list.setFocus()
    qtbot.keyClick(window.tag_popup.list, Qt.Key.Key_Space)
    assert window.tag_popup.list.currentItem() is item
    assert window.library.get(path).tags == (methods,)
    qtbot.keyClick(window.tag_popup.list, Qt.Key.Key_Space)
    assert {t.id for t in window.library.get(path).tags} == {methods.id, foundations.id}
    assert len(window.tag_row.findChildren(TagChip)) >= 2
    assert window.stack.currentWidget() is window.reader
    assert window.note_pane.page.text.toPlainText() == "Unfinished note"
    qtbot.keyClick(window.tag_popup.search, Qt.Key.Key_Escape)
    assert not window.tag_popup.isVisible()
    assert window.stack.currentWidget() is window.reader
    assert window.reader.path == path


def test_picker_row_click_search_and_manage(qtbot, tagged_window):
    window, methods, _ = tagged_window
    window.show_filters()
    picker = window.filter_popup
    picker.search.setText("METHODS")
    visible = [
        picker.list.item(i)
        for i in range(picker.list.count())
        if not picker.list.item(i).isHidden()
    ]
    assert len(visible) == 1
    qtbot.mouseClick(
        picker.list.viewport(),
        Qt.MouseButton.LeftButton,
        pos=picker.list.visualItemRect(visible[0]).center(),
    )
    assert picker.selected == {methods.id}
    qtbot.mouseClick(
        picker.list.viewport(),
        Qt.MouseButton.LeftButton,
        pos=picker.list.visualItemRect(visible[0]).center(),
    )
    assert not picker.selected
    picker.manage()
    assert not picker.isVisible()
    assert window.workspace_pages.currentWidget() is window.settings_page
    assert window.settings_page.tags_button.isChecked()


@pytest.mark.parametrize("use_enter", [False, True])
def test_paper_picker_creates_and_assigns_tag(qtbot, tagged_window, use_enter):
    window, methods, _ = tagged_window
    window.show_paper_tags()
    picker = window.tag_popup
    path = window.current.path
    picker.search.setText("  Methods review  ")
    assert picker.create_button.isVisible()
    if use_enter:
        qtbot.keyClick(picker.search, Qt.Key.Key_Return)
    else:
        qtbot.mouseClick(picker.create_button, Qt.MouseButton.LeftButton)
    created = next(t for t in window.library.tags() if t.name == "Methods review")
    assert created.color == "#6292c9"
    assert picker.isVisible()
    assert picker.search.text() == ""
    assert picker.selected == {methods.id, created.id}
    assert Library(window.library.path).get(path).tags == (methods, created)
    assert window.current.tags == (methods, created)
    assert any(chip.tag == created for chip in window.tag_row.findChildren(TagChip))
    assert any(
        window.filter_popup.list.item(i).data(Qt.ItemDataRole.UserRole) == created
        for i in range(window.filter_popup.list.count())
    )
    picker.close()
    window.open_settings(page="tags")
    assert any(
        window.settings_page.tags_page.list.item(i).data(Qt.ItemDataRole.UserRole) == created
        for i in range(window.settings_page.tags_page.list.count())
    )


def test_paper_picker_creates_first_tag_in_reader(qtbot, tagged_window):
    window, _, _ = tagged_window
    for tag in window.library.tags():
        window.library.delete_tag(tag.id)
    window.tags_changed()
    window.read_paper()
    path = window.reader.path
    window.tag_button.click()
    picker = window.tag_popup
    assert "Type a name" in picker.empty.text()
    picker.search.setText("First tag")
    qtbot.keyClick(picker.search, Qt.Key.Key_Return)
    assert [t.name for t in window.library.get(path).tags] == ["First tag"]
    assert window.reader.path == path
    assert window.stack.currentWidget() is window.reader
    assert picker.isVisible()


@pytest.mark.parametrize("query", ["", "   ", " METHODS ", " STRASSE ", "a" * 81])
def test_paper_picker_rejects_empty_duplicate_and_overlong_creation(qtbot, tagged_window, query):
    window, _, _ = tagged_window
    window.library.save_tag("Straße", "#123456")
    before = window.library.tags()
    window.show_paper_tags()
    picker = window.tag_popup
    picker.search.setText(query)
    assert picker.create_button.isHidden() or not picker.create_button.isEnabled()
    qtbot.keyClick(picker.search, Qt.Key.Key_Return)
    assert window.library.tags() == before


def test_filter_picker_does_not_offer_tag_creation(qtbot, tagged_window):
    window, _, _ = tagged_window
    before = window.library.tags()
    window.show_filters()
    window.filter_popup.search.setText("New tag")
    assert window.filter_popup.create_button.isHidden()
    qtbot.keyClick(window.filter_popup.search, Qt.Key.Key_Return)
    assert window.library.tags() == before


def test_paper_picker_can_create_with_partial_matches_and_stale_catalog(tagged_window):
    window, methods, _ = tagged_window
    window.show_paper_tags()
    picker = window.tag_popup
    picker.search.setText("Method")
    assert picker.create_button.isVisible()
    assert any(not picker.list.item(i).isHidden() for i in range(picker.list.count()))
    # A tag created after opening the popup should be reused without changing its color.
    created = window.library.save_tag("Method", "#123456")
    picker.create_button.click()
    assert picker.selected == {methods.id, created.id}
    assert set(window.current.tags) == {methods, created}
    assert len(window.library.tags()) == 3


def test_paper_picker_reports_creation_failure_and_allows_retry(qtbot, tagged_window, monkeypatch):
    window, _, _ = tagged_window
    window.show_paper_tags()
    picker = window.tag_popup
    before = window.current.tags
    picker.search.setText("New tag")
    save = window.library.save_tag

    def fail(*args):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(window.library, "save_tag", fail)
    picker.create_button.click()
    assert picker.isVisible()
    assert picker.search.text() == "New tag"
    assert picker.status.text() == "database is locked"
    assert window.library.get(window.current.path).tags == before
    monkeypatch.setattr(window.library, "save_tag", save)
    picker.create_button.click()
    assert picker.status.isHidden()
    assert "New tag" in {t.name for t in window.current.tags}


def test_settings_create_edit_delete_updates_filtered_paper(tagged_window, monkeypatch):
    window, methods, _ = tagged_window
    check_tag(window.filter_popup, methods)
    window.only_saved.setChecked(True)
    window.open_settings(page="tags")
    settings = window.settings_page
    page = settings.tags_page
    page.name.setText("<b>Review & discuss</b>")
    monkeypatch.setattr(QColorDialog, "getColor", lambda *args: QColor("#cc8844"))
    page.color_button.click()
    page.save_button.click()
    created = next(t for t in window.library.tags() if "Review" in t.name)
    assert created.color == "#cc8844"
    page.name.setText(created.name.upper())
    page.save_button.click()
    assert "already exists" in page.status.text()
    for i in range(page.list.count()):
        item = page.list.item(i)
        if item.data(Qt.ItemDataRole.UserRole).id == methods.id:
            page.list.setCurrentItem(item)
            break
    page.name.setText("Analysis")
    page.color = "#ffffff"
    page.save_button.click()
    assert window.current.tags[0].name == "Analysis"
    assert window.current.tags[0].color == "#ffffff"
    assert "Analysis" in window.filter_summary.text()
    assert titles(window) == {"Alpha methods"}
    for i in range(page.list.count()):
        item = page.list.item(i)
        if item.data(Qt.ItemDataRole.UserRole).id == methods.id:
            page.list.setCurrentItem(item)
            break
    monkeypatch.setattr(QMessageBox, "exec", lambda self: QMessageBox.StandardButton.Yes)
    page.delete_button.click()
    assert methods.id not in window.filter_popup.selected
    assert window.filter_button.count == 1
    assert window.current.tags == ()
    assert titles(window) == {"Alpha methods", "Beta foundations"}
    settings.back_button.click()
    assert window.workspace_pages.currentWidget() is window.splitter


@pytest.mark.parametrize("theme", THEMES)
def test_tags_use_existing_themes_at_minimum_window_size(qtbot, tagged_window, theme):
    window, methods, foundations = tagged_window
    stylesheet = QApplication.instance().styleSheet()
    window.library.set_paper_tags(window.current.path, [methods.id, foundations.id])
    long_tag = window.library.save_tag("A long research topic " * 3, "#000000")
    window.library.set_paper_tags(window.current.path, [methods.id, foundations.id, long_tag.id])
    window.tags_changed()
    window.resize(820, 620)
    window.set_theme(theme)
    qtbot.wait(10)
    assert QApplication.instance().styleSheet() == stylesheet
    assert window.filter_button.theme == THEMES[theme]
    assert window.tag_row.width() <= window.sheet.width()
    for chip in window.tag_row.findChildren(TagChip):
        if not chip.isHidden():
            assert chip.theme == THEMES[theme]
            assert chip.width() <= 210
    window.show_filters()
    assert window.filter_popup.width() == 320
    assert not window.filter_popup.grab().isNull()
    assert window.filter_popup.palette().windowText().color() == QColor(THEMES[theme].ink)
    window.filter_popup.close()
    window.open_settings(page="tags")
    assert not window.grab().isNull()
    assert window.settings_page.tags_page.heading.text() == "Create a tag"


def test_tag_filters_and_source_citations_survive_library_refresh(tagged_window):
    window, methods, foundations = tagged_window
    panel = window.chat
    conversation = panel.conversation
    sources = {p.path for p in window.all_papers}
    panel.set_sources(sources)
    panel.composer.setPlainText("Compare these papers")
    check_tag(window.filter_popup, methods)
    assert titles(window) == {"Alpha methods", "Gamma both"}
    other = next(p for p in window.all_papers if p.title == "Beta foundations")
    window.open_source_citation(other.path, 0)
    assert window.reader.path == other.path
    assert panel.conversation == conversation
    assert panel.source_paths == sources
    window.library.set_paper_tags(other.path, [methods.id, foundations.id])
    window.tags_changed()
    assert titles(window) == {"Alpha methods", "Beta foundations", "Gamma both"}
    assert panel.source_paths == sources
    assert panel.conversation == conversation
    assert panel.composer.toPlainText() == "Compare these papers"
    assert window.reader.path == other.path
    # Reconciliation must refresh the tag counts and available AI sources together.
    removed = next(p for p in window.all_papers if p.title == "Gamma both")
    window.library.reconcile(window.root, sources - {removed.path})
    window.reload_library()
    assert titles(window) == {"Alpha methods", "Beta foundations"}
    assert panel.source_paths == sources - {removed.path}
    assert {p.path for p in panel.available_papers} == sources - {removed.path}
    assert panel.conversation == conversation
    assert window.filter_popup.selected == {methods.id}
