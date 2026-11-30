from pathlib import Path

import pytest
from PySide6.QtCore import QSettings, Qt
from PySide6.QtWidgets import QFileDialog, QMessageBox

from papercraft.annotations import Annotation
from papercraft.indexing import index_folder
from papercraft.references import (
    Cancelled,
    DiscoveryError,
    ReferenceGraph,
    ReferencePaper,
    ReferenceStore,
)
from papercraft.themes import THEMES
from papercraft.window import MainWindow


def make_window(qtbot, library, tmp_path, make_pdf):
    folder = tmp_path / "papers"
    make_pdf(folder / "a.pdf", title="A paper about agent trust")
    make_pdf(folder / "b.pdf", title="B paper about agent trust")
    index_folder(library, folder)
    for paper in library.papers(str(folder)):
        library.set_seed(str(folder), paper.path, True)
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    settings.setValue("folder", str(folder))
    window = MainWindow(library, settings, auto_index=False)
    qtbot.addWidget(window)
    window.resize(1400, 900)
    window.show()
    return window


def fake_graph(window):
    paths = [p.path for p in window.all_papers]
    return ReferenceGraph(
        nodes={
            "a": ReferencePaper("a", "Agent identity", local_paths=(paths[0],)),
            "b": ReferencePaper("b", "Agent reputation", local_paths=(paths[1],)),
            "doi:10.1234/shared": ReferencePaper(
                "doi:10.1234/shared",
                "A shared foundation",
                doi="10.1234/shared",
                abstract="Verifiable claims give agents a common basis for establishing trust.",
            ),
        },
        levels={"a": 0, "b": 0, "doi:10.1234/shared": 1},
        edges={("a", "doi:10.1234/shared"), ("b", "doi:10.1234/shared")},
        depth=2,
        complete=True,
    )


def test_new_folder_papers_start_in_survey_and_only_seeds_are_mapped(
    qtbot, library, tmp_path, make_pdf
):
    from papercraft.explore import ExplorePanel

    folder = tmp_path / "papers"
    make_pdf(folder / "a.pdf", title="A paper about agent trust")
    make_pdf(folder / "b.pdf", title="B paper about agent trust")
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    window = MainWindow(library, settings, auto_index=False)
    qtbot.addWidget(window)
    window.show()
    window.set_folder(folder)
    qtbot.waitUntil(lambda: window.worker is None, timeout=10000)
    headings = [window.paper_list.item(i).text() for i in (0, 1)]
    assert headings == ["SEED PAPERS   00", "SURVEY PAPERS   02"]
    assert not window.explore.seeds
    assert not window.explore.build_button.isEnabled()
    assert window.shelf_button.text() == "Move to Seed"
    window.shelf_button.click()
    path = window.current.path
    assert window.explore.seeds == {path}
    assert window.explore.build_button.isEnabled()
    assert window.paper_list.item(0).text() == "SEED PAPERS   01"
    assert window.paper_list.item(1).data(Qt.ItemDataRole.UserRole).path == path
    assert window.shelf_button.text() == "Move to Survey"
    reopened = ExplorePanel(library)
    qtbot.addWidget(reopened)
    reopened.set_library(window.root, library.papers(window.root))
    assert reopened.seeds == {path}


def test_existing_seeds_migrate_from_each_folders_latest_saved_map(library, tmp_path, make_pdf):
    from papercraft.library import Library

    folder = tmp_path / "papers"
    for name in "abc":
        make_pdf(folder / f"{name}.pdf", title=f"{name.upper()} paper")
    index_folder(library, folder)
    root = str(folder)
    a, b, c = (str(folder / f"{name}.pdf") for name in "abc")
    node = ReferencePaper("a", "Agent identity", local_paths=(a,))
    graph = ReferenceGraph(nodes={"a": node}, levels={"a": 0}, depth=1, complete=True)
    maps = ReferenceStore(library).maps
    papers = library.papers(root)
    maps.save(root, {a}, papers, graph)
    maps.save(root, {b, c}, papers, graph)
    with library.connect() as db:
        db.execute("UPDATE reference_maps SET used=json_array_length(payload, '$.seeds')")
        db.execute("ALTER TABLE library_files DROP COLUMN seed")
    migrated = Library(library.path)
    assert {p.path for p in migrated.papers(root) if p.seed} == {b, c}


def test_reading_explore_switch_preserves_reader_chat_and_map(qtbot, library, tmp_path, make_pdf):
    window = make_window(qtbot, library, tmp_path, make_pdf)
    window.read_paper()
    original_path = window.current.path
    window.chat.composer.setPlainText("Keep my unsent question")
    window.set_workspace("explore")
    qtbot.wait(10)
    graph = fake_graph(window)
    window.explore.show_graph(graph, fit=True)
    window.explore.select_paper("doi:10.1234/shared")
    connection_selection = window.explore.view.connection_selection
    scroll_positions = {
        level: column.scroll.verticalScrollBar().value()
        for level, column in window.explore.view.columns.items()
    }
    assert window.shelf_list.isVisible()
    assert not window.paper_list.isVisible()
    assert not window.chat_button.isVisible()
    window.set_workspace("reading")
    assert window.stack.currentWidget() is window.reader
    assert window.current.path == original_path
    assert window.reader.path == original_path
    assert window.chat.composer.toPlainText() == "Keep my unsent question"
    window.set_workspace("explore")
    assert window.explore.graph is graph
    assert window.explore.selected == "doi:10.1234/shared"
    assert window.explore.view.connection_selection == connection_selection
    assert {
        level: column.scroll.verticalScrollBar().value()
        for level, column in window.explore.view.columns.items()
    } == scroll_positions


def test_explore_preview_cancel_preserves_unsaved_annotations(
    qtbot, library, tmp_path, make_pdf, monkeypatch
):
    window = make_window(qtbot, library, tmp_path, make_pdf)
    window.read_paper()
    original_path = window.current.path
    original_pdf = Path(original_path).read_bytes()
    mark = Annotation.create(0, "ink", "#3569ce", paths=(((50, 80), (100, 100)),))
    window.reader.view.commit_annotations([mark])
    window.set_workspace("explore")
    assert window.reader.path == original_path
    assert window.reader.view.annotations == [mark]
    assert window.reader.view.dirty
    window.explore.show_graph(fake_graph(window))
    window.explore.select_paper("b")
    prompts = []

    def cancel(*args):
        prompts.append(args)
        return QMessageBox.StandardButton.Cancel

    monkeypatch.setattr(QMessageBox, "warning", cancel)
    window.explore.preview_button.click()
    assert len(prompts) == 1
    assert window.workspace_mode == "reading"
    assert window.current.path == original_path
    assert window.reader.path == original_path
    assert window.stack.currentWidget() is window.reader
    assert window.reader.view.annotations == [mark]
    assert window.reader.view.dirty
    assert Path(original_path).read_bytes() == original_pdf
    window.reader.close_document(force=True)


def test_native_graph_all_themes_search_and_seed_selection(qtbot, library, tmp_path, make_pdf):
    window = make_window(qtbot, library, tmp_path, make_pdf)
    window.set_workspace("explore")
    window.explore.show_graph(fake_graph(window))
    for theme in THEMES:
        window.set_theme(theme)
        assert window.explore.view.theme.name == theme
        assert len(window.explore.view.nodes) == 3
        assert not window.explore.view.links
        assert window.explore.view.nodes["doi:10.1234/shared"].shared == 2
    window.explore.search.setText("shared")
    assert sum(card.match for card in window.explore.view.nodes.values()) == 1
    qtbot.mouseClick(window.explore.view.nodes["doi:10.1234/shared"], Qt.MouseButton.LeftButton)
    assert window.explore.selected == "doi:10.1234/shared"
    assert window.explore.add_button.isEnabled()
    window.explore.search.setText("not found")
    assert not any(card.match for card in window.explore.view.nodes.values())
    for paper in window.all_papers:
        window.set_shelf(paper.path, False)
    assert not window.explore.seeds
    assert not any(p.seed for p in library.papers(window.root))
    assert not window.explore.build_button.isEnabled()
    assert not window.explore.graph.nodes
    assert not window.explore.preview_button.isEnabled()


def test_local_preview_returns_to_existing_reading_workspace(qtbot, library, tmp_path, make_pdf):
    window = make_window(qtbot, library, tmp_path, make_pdf)
    window.set_workspace("explore")
    window.explore.show_graph(fake_graph(window))
    window.explore.select_paper("b")
    assert window.explore.add_button.text() == "Move to Survey"
    assert window.explore.add_button.menu() is None
    window.explore.preview_button.click()
    assert window.workspace_mode == "reading"
    assert window.current.path.endswith("b.pdf")
    assert window.stack.currentWidget() is window.reader


def test_add_seed_copies_pdf_and_rebuilds_without_changing_current_paper(
    qtbot,
    library,
    tmp_path,
    make_pdf,
    monkeypatch,
):
    window = make_window(qtbot, library, tmp_path, make_pdf)
    original = window.current.path
    source = make_pdf(tmp_path / "outside" / "reference.pdf", title="A shared foundation")
    window.set_workspace("explore")
    window.explore.show_graph(fake_graph(window))
    window.explore.select_paper("doi:10.1234/shared")
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args: (str(source), ""))

    class LocalClient:
        def __init__(self, store, cancel):
            self.store = store

        def resolve(self, paper):
            doi = self.store.linked_doi(paper)
            return {"DOI": doi, "title": [paper.title]} if doi else None

        def close(self):
            pass

    window.explore.client_factory = LocalClient
    seed_action = window.explore.local_button.menu().actions()[0]
    assert seed_action.text().startswith("Seed")
    seed_action.trigger()
    qtbot.waitUntil(lambda: len(window.all_papers) == 3, timeout=10000)
    qtbot.waitUntil(
        lambda: (
            window.explore.job is None
            and window.explore.graph.levels.get("doi:10.1234/shared") == 0
        ),
        timeout=10000,
    )
    assert window.current.path == original
    assert window.workspace_mode == "explore"
    assert len(list(Path(window.root).glob("*.pdf"))) == 3
    assert source.is_file()
    assert window.explore.graph.levels["doi:10.1234/shared"] == 0
    assert all(p.seed for p in window.all_papers)
    assert window.shelf_list.count() == 3 + 2  # Papers plus the Seed and Survey headings.
    window.explore.select_paper("doi:10.1234/shared")
    assert window.explore.add_button.text() == "Move to Survey"
    window.explore.preview_button.click()
    assert window.workspace_mode == "reading"
    assert window.current.title == "A shared foundation"


def test_add_without_a_pdf_keeps_the_paper_until_its_pdf_is_chosen_in_reading(
    qtbot, library, tmp_path, make_pdf, monkeypatch
):
    window = make_window(qtbot, library, tmp_path, make_pdf)
    window.set_workspace("explore")
    window.explore.show_graph(fake_graph(window))
    window.explore.select_paper("doi:10.1234/shared")

    def nothing_online(*_args, **_kwargs):
        raise DiscoveryError("No readable online PDF was found.")

    monkeypatch.setattr("papercraft.preview_pdf.prepare_preview", nothing_online)
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_: pytest.fail("Unexpected picker"))
    survey_action = window.explore.add_button.menu().actions()[1]
    assert survey_action.text().startswith("Survey")
    survey_action.trigger()
    qtbot.waitUntil(
        lambda: window.explore.job is None and len(window.all_papers) == 3, timeout=10000
    )
    added = next(p for p in window.all_papers if p.title == "A shared foundation")
    assert added.status == "missing" and not added.seed and not Path(added.path).exists()
    assert "No PDF was found" in window.explore.status
    index_folder(library, Path(window.root))
    assert added.path in {p.path for p in library.papers(window.root)}

    window.explore.preview_button.click()
    assert window.workspace_mode == "reading"
    assert window.current.path == added.path
    assert window.read_button.text() == "Find PDF…"
    source = make_pdf(tmp_path / "downloads" / "shared.pdf", title="A shared foundation")
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_: (str(source), ""))
    window.read_button.click()
    assert Path(added.path).is_file()
    assert window.current.path == added.path and window.current.status != "missing"
    assert window.read_button.text() == "Read paper"
    assert not window.is_seed(added.path)


def test_close_cancels_background_work_and_folder_changes_are_guarded(
    qtbot,
    library,
    tmp_path,
    make_pdf,
):
    window = make_window(qtbot, library, tmp_path, make_pdf)

    class WaitingClient:
        def __init__(self, store, cancel):
            self.cancel = cancel

        def resolve(self, paper):
            self.cancel.wait(3)
            raise Cancelled()

        def close(self):
            pass

    window.explore.client_factory = WaitingClient
    window.set_workspace("explore")
    window.explore.build_button.click()
    assert window.explore.job is not None
    assert not window.shelf_list.isEnabled()
    old_root = window.root
    other = tmp_path / "other"
    other.mkdir()
    window.set_folder(other)
    assert window.root == old_root
    window.close()
    qtbot.waitUntil(lambda: window.explore.job is None, timeout=5000)
    qtbot.waitUntil(lambda: not window.isVisible(), timeout=5000)


def test_folder_switch_clears_reference_graph_and_import_controls(
    qtbot, library, tmp_path, make_pdf
):
    window = make_window(qtbot, library, tmp_path, make_pdf)
    window.set_workspace("explore")
    window.explore.show_graph(fake_graph(window))
    other = tmp_path / "other"
    other.mkdir()
    window.set_folder(other)
    qtbot.waitUntil(lambda: window.worker is None, timeout=5000)
    assert window.explore.root == str(other)
    assert not window.explore.graph.nodes
    assert not window.explore.add_button.isEnabled()


def test_escape_in_explore_preserves_open_reader_and_seed_row_selects_map_paper(
    qtbot,
    library,
    tmp_path,
    make_pdf,
):
    window = make_window(qtbot, library, tmp_path, make_pdf)
    window.read_paper()
    window.set_workspace("explore")
    window.explore.search.setText("missing")
    window.show_abstract()
    assert window.explore.search.text() == ""
    assert window.stack.currentWidget() is window.reader
    assert window.breadcrumb.text() == "Library / Explore"
    assert window.shelf_list.item(0).text().startswith("SEED PAPERS")
    item = window.shelf_list.item(1)
    seeds = set(window.explore.seeds)
    rect = window.shelf_list.visualItemRect(item)
    qtbot.mouseClick(window.shelf_list.viewport(), Qt.MouseButton.LeftButton, pos=rect.center())
    assert window.explore.selected == "local:" + item.data(Qt.ItemDataRole.UserRole)
    assert window.explore.seeds == seeds


def test_reading_filters_do_not_hide_seeds_or_block_preview(
    qtbot,
    library,
    tmp_path,
    make_pdf,
):
    window = make_window(qtbot, library, tmp_path, make_pdf)
    tag = library.save_tag("Focus", "#3569ce")
    library.set_paper_tags(window.all_papers[0].path, [tag.id])
    window.reload_library()
    window.filter_popup.set_tags(library.tags(), {tag.id})
    window.populate()
    assert window.paper_list.count() == 1 + 2  # The filtered paper plus both headings.
    window.set_workspace("explore")
    assert window.shelf_list.count() == 2 + 2
    assert not window.filter_button.isVisible()
    assert not window.filter_summary.isVisible()
    assert not window.tag_button.isVisible()
    window.explore.show_graph(fake_graph(window))
    window.explore.select_paper("b")
    window.explore.preview_button.click()
    assert window.current.path.endswith("b.pdf")
    assert not window.filter_popup.selected
    assert window.filter_button.isVisible()
    assert window.tag_button.isVisible()


def test_doi_warning_only_after_failed_lookup_and_badge_selects_without_toggling(
    qtbot, library, tmp_path, make_pdf
):
    from dataclasses import replace

    from PySide6.QtCore import QPoint

    window = make_window(qtbot, library, tmp_path, make_pdf)
    window.set_workspace("explore")
    panel = window.explore
    graph = fake_graph(window)
    panel.show_graph(graph)
    panel.select_paper("a")
    assert not panel.doi_button.isVisible()
    assert not window.shelf_list.item(1).data(Qt.ItemDataRole.UserRole + 2)
    graph.nodes["a"] = replace(
        graph.nodes["a"], needs_doi=True, detail="Automatic DOI lookup found no unique match."
    )
    graph.nodes["b"] = replace(graph.nodes["b"], doi="10.1234/b")
    panel.show_graph(graph)
    item = window.shelf_list.item(1)
    for theme in THEMES:
        window.set_theme(theme)
        assert item.data(Qt.ItemDataRole.UserRole + 2)
        assert "link its DOI" in item.toolTip()
        assert "needs help" in item.data(Qt.ItemDataRole.AccessibleTextRole)
        assert panel.view.nodes["a"].paper.needs_doi
        panel.select_paper("b")
        assert panel.doi_button.text() == "Change DOI…"
        seeds = set(panel.seeds)
        rect = window.shelf_list.visualItemRect(item)
        qtbot.mouseClick(
            window.shelf_list.viewport(),
            Qt.MouseButton.LeftButton,
            pos=QPoint(rect.right() - 14, rect.top() + 22),
        )
        assert panel.selected == "a"
        assert panel.graph is graph
        assert panel.seeds == seeds
        assert panel.doi_button.isVisible()
        assert panel.doi_button.text() == "Link DOI…"
    graph.nodes["a"] = replace(graph.nodes["a"], needs_doi=False, doi="10.1234/a")
    panel.show_graph(graph)
    assert not item.data(Qt.ItemDataRole.UserRole + 2)
    assert "link its DOI" not in item.toolTip()


def test_manual_reference_link_rebuilds_and_clears_warning(
    qtbot, library, tmp_path, make_pdf, monkeypatch
):
    from PySide6.QtWidgets import QInputDialog

    from papercraft.references import CrossrefClient, build_graph, reference_stub

    window = make_window(qtbot, library, tmp_path, make_pdf)
    window.set_workspace("explore")
    panel = window.explore
    panel.depth.setCurrentIndex(0)
    reference = {"unstructured": "An obscure reference without sufficient metadata"}
    identity = reference_stub(reference, "doi:10.1234/seed", 0).id

    class LocalClient(CrossrefClient):
        def resolve(self, paper):
            return {"DOI": "10.1234/seed", "title": [paper.title], "reference": [reference]}

        def search_match(self, *args):
            return None

        def work(self, doi):
            return {"DOI": doi, "title": ["The manually linked reference"]}

    from threading import Event

    client = LocalClient(panel.store, Event())
    try:
        graph = build_graph(window.all_papers, 1, client, Event())
    finally:
        client.close()
    panel.show_graph(graph)
    panel.select_paper(identity)
    assert panel.doi_button.isVisible()
    assert panel.graph.nodes[identity].needs_doi
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **kw: ("10.1234/manual", True))
    panel.client_factory = LocalClient
    panel.doi_button.click()
    qtbot.waitUntil(lambda: panel.job is None, timeout=10000)
    assert panel.store.reference_doi(identity) == "10.1234/manual"
    assert identity not in panel.graph.nodes
    assert panel.selected == "doi:10.1234/manual"
    assert not panel.graph.nodes[panel.selected].needs_doi
    assert not panel.doi_button.isVisible()
    assert not panel.graph.warnings


def test_saved_folder_map_restores_without_network_and_depth_changes_do_not_rebuild(
    qtbot, library, tmp_path, make_pdf, monkeypatch
):
    from papercraft.explore import ExplorePanel

    window = make_window(qtbot, library, tmp_path, make_pdf)
    panel = window.explore
    graph = fake_graph(window)
    panel.store.maps.save(window.root, panel.seeds, window.all_papers, graph)
    calls = []
    monkeypatch.setattr("httpx.Client.get", lambda *a, **kw: calls.append(a))
    reopened = ExplorePanel(library)
    qtbot.addWidget(reopened)
    reopened.set_library(window.root, window.all_papers)
    assert reopened.graph == graph
    assert reopened.job is None
    assert reopened.build_button.text() == "Rebuild map"
    assert "restored locally" in reopened.status
    reopened.build_map()
    assert reopened.job is None
    reopened.depth.setCurrentIndex(2)
    assert reopened.job is None
    assert not reopened.graph.complete
    assert reopened.build_button.text() == "Build map"
    reopened.depth.setCurrentIndex(1)
    assert reopened.graph == graph
    assert not calls


def test_build_saves_map_and_explicit_rebuild_refreshes_results(qtbot, library, tmp_path, make_pdf):
    from papercraft.explore import ExplorePanel

    window = make_window(qtbot, library, tmp_path, make_pdf)
    panel = window.explore
    generation = [0]
    clients = []

    class LocalClient:
        def __init__(self, store, cancel):
            self.refresh_cache = False
            clients.append(self)

        def resolve(self, paper):
            return {"DOI": "10.1234/test", "title": [f"Generation {generation[0]}"]}

        def close(self):
            pass

    panel.client_factory = LocalClient
    panel.build_button.click()
    qtbot.waitUntil(lambda: panel.job is None, timeout=10000)
    assert panel.saved_map
    assert not clients[0].refresh_cache
    generation[0] = 1
    panel.build_map()
    assert len(clients) == 1  # Default opening uses the saved graph.
    panel.build_button.click()
    qtbot.waitUntil(lambda: panel.job is None, timeout=10000)
    assert clients[-1].refresh_cache
    assert panel.graph.nodes["doi:10.1234/test"].title == "Generation 1"
    reopened = ExplorePanel(library)
    qtbot.addWidget(reopened)
    reopened.set_library(window.root, window.all_papers)
    assert reopened.graph == panel.graph
    assert reopened.seeds == panel.seeds


def test_folder_changes_keep_saved_map_until_explicit_rebuild(qtbot, library, tmp_path, make_pdf):
    from dataclasses import replace

    from papercraft.explore import ExplorePanel

    window = make_window(qtbot, library, tmp_path, make_pdf)
    graph = fake_graph(window)
    window.explore.store.maps.save(window.root, window.explore.seeds, window.all_papers, graph)
    reopened = ExplorePanel(library)
    qtbot.addWidget(reopened)
    papers = [replace(p, mtime_ns=p.mtime_ns + 1) for p in window.all_papers]
    reopened.set_library(window.root, papers)
    assert reopened.graph == graph
    assert "folder changed" in reopened.status
    reopened.set_library(window.root, [replace(p, mtime_ns=p.mtime_ns + 1) for p in papers])
    assert reopened.graph == graph
    assert reopened.job is None
    assert "folder changed" in reopened.status


def test_notice_can_be_dismissed_to_expand_columns_and_stays_hidden_on_redraw(
    qtbot, library, tmp_path, make_pdf
):
    window = make_window(qtbot, library, tmp_path, make_pdf)
    window.set_workspace("explore")
    panel = window.explore
    graph = fake_graph(window)
    graph.warnings = ["Some references need DOI linking.", "Partial map: paper limit reached."]
    panel.show_graph(graph)
    qtbot.waitUntil(panel.notice_banner.isVisible)
    qtbot.wait(10)
    original_height = panel.view.height()
    panel.notice_close.click()
    qtbot.waitUntil(lambda: panel.view.height() > original_height)
    assert panel.graph is graph
    assert panel.job is None
    for theme in THEMES:
        window.set_theme(theme)
        panel.discovery_progress(graph, "Reading reference metadata")
        assert not panel.notice_banner.isVisible()
        assert panel.build_button.toolTip() == "Reading reference metadata"
    graph.warnings.append("A new discovery notice.")
    panel.show_graph(graph)
    assert panel.notice_banner.isVisible()


def test_construction_progress_is_visible_ticks_and_stops_on_cancel(
    qtbot, library, tmp_path, make_pdf
):
    from time import monotonic

    window = make_window(qtbot, library, tmp_path, make_pdf)
    window.set_workspace("explore")
    panel = window.explore

    class WaitingClient:
        def __init__(self, store, cancel):
            self.cancel = cancel

        def resolve(self, paper):
            self.cancel.wait(5)
            raise Cancelled()

        def close(self):
            pass

    panel.client_factory = WaitingClient
    panel.build_button.click()
    assert panel.activity.isVisible()
    assert panel.activity_label.text()
    assert panel.build_button.text() == "Building map…"
    assert panel.activity_progress.minimum() == panel.activity_progress.maximum() == 0
    panel.started_at = monotonic() - 65
    panel.update_activity()
    assert panel.elapsed_label.text() == "1:05 elapsed"
    panel.cancel_button.click()
    assert panel.activity_label.text() == "Stopping the current operation…"
    assert not panel.cancel_button.isEnabled()
    qtbot.waitUntil(lambda: panel.job is None, timeout=5000)
    assert not panel.activity.isVisible()
    assert not panel.activity_timer.isActive()
    assert panel.build_button.isEnabled()
    assert "cancelled" in " ".join(panel.graph.warnings)


def test_changing_folders_resets_column_controls(qtbot, library, tmp_path, make_pdf):
    window = make_window(qtbot, library, tmp_path, make_pdf)
    window.explore.show_graph(fake_graph(window))
    column = window.explore.view.columns[0]
    column.query.setText("no match")
    column.sort.setCurrentIndex(column.sort.findData("year_asc"))
    other = tmp_path / "other"
    other.mkdir()
    window.explore.set_library(str(other), [])
    assert not window.explore.view.column_options
