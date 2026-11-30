"""Native Shared roots workspace: citation graph, paper preview, and folder imports."""

from dataclasses import replace
from datetime import datetime
from math import ceil
from pathlib import Path
from threading import Event
from time import monotonic

from PySide6.QtCore import QObject, QRunnable, Qt, QThreadPool, QTimer, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QFileDialog,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from papercraft.citation_explore import CitationExplorer
from papercraft.citation_index import CitationIndex
from papercraft.enrichment import save_discovered_metadata
from papercraft.icons import icon
from papercraft.incoming_citations import paper_identities
from papercraft.metadata_limits import SHARED_SCHEDULER
from papercraft.paper_import import import_paper
from papercraft.paper_preview import PaperPreview, shelf_menu
from papercraft.reference_filters import incoming_counts, matches_query
from papercraft.reference_maps import library_fingerprint
from papercraft.reference_view import ReferenceView
from papercraft.references import (
    Cancelled,
    DiscoveryError,
    MetadataResolver,
    ReferenceGraph,
    ReferencePaper,
    ReferenceStore,
    build_graph,
    normalize_doi,
    reference_title_missing,
)
from papercraft.rich_text import ChatText
from papercraft.themes import THEMES
from papercraft.widgets import ComboBox


def text_label(text="", name="", wrap=True):
    label = QLabel(text)
    label.setObjectName(name)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(wrap)
    return label


class TaskSignals(QObject):
    progress = Signal(object, str)
    finished = Signal(object, str)


class ExploreTask(QRunnable):
    def __init__(self, function):
        super().__init__()
        self.function = function
        self.cancel = Event()
        self.signals = TaskSignals()

    def run(self):
        try:
            result = self.function(self.cancel, self.signals.progress.emit)
            self.signals.finished.emit(result, "")
        except Cancelled:
            self.signals.finished.emit(None, "Cancelled. No paper was added.")
        except (DiscoveryError, OSError) as error:
            self.signals.finished.emit(None, str(error))
        except Exception:
            self.signals.finished.emit(
                None, "Explore could not finish this operation. Please retry."
            )


class ExplorePanel(QWidget):
    reading_requested = Signal(str)
    library_changed = Signal(str)
    shelf_requested = Signal(str, bool)
    metadata_changed = Signal(str)
    idle = Signal()
    busy_changed = Signal(bool)
    graph_changed = Signal(object)

    def __init__(self, library, parent=None):
        super().__init__(parent)
        self.setObjectName("explorePanel")
        self.store = ReferenceStore(library)
        self.citations = CitationIndex(library)
        self.detail_job = None
        self.detail_identity = ""
        self.detail_lookup = {}
        self.queued_expansion = ""
        self.theme = THEMES["Fieldnotes"]
        self.root = ""
        self.papers = []
        self.seeds = set()
        self.graph = ReferenceGraph()
        self.selected = ""
        self.pending_selection = ""
        self.job = None
        self.importing = False
        self.import_as_seed = False
        self.import_identity = ""
        self.indexing = False
        self.saved_map = None
        self.build_context = None
        self.status = ""
        self.started_at = None
        self.activity_timer = QTimer(self)
        self.activity_timer.setInterval(1000)
        self.activity_timer.timeout.connect(self.update_activity)
        self.cooldown_timer = QTimer(self, interval=1000)
        self.cooldown_timer.timeout.connect(self.update_cooldown)
        self.dismissed_notices = set()
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(1)
        self.detail_pool = QThreadPool(self)
        self.detail_pool.setMaxThreadCount(1)
        self.client_factory = MetadataResolver
        self.build_ui()

    def build_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 18, 22, 12)
        layout.setSpacing(12)
        controls = QHBoxLayout()
        controls.addWidget(text_label("Depth", wrap=False))
        self.depth = ComboBox()
        self.depth.setAccessibleName("Reference depth")
        self.depth.addItems(["1 level", "2 levels", "3 levels", "4 levels"])
        self.depth.setCurrentIndex(1)
        self.depth.currentIndexChanged.connect(self.depth_changed)
        controls.addWidget(self.depth)
        self.show_parents = QCheckBox("Parents")
        self.show_parents.setToolTip("Show papers that cite the seeds on the left of the map.")
        self.show_parents.toggled.connect(self.depth_changed)
        controls.addWidget(self.show_parents)
        self.parent_depth = ComboBox()
        self.parent_depth.setAccessibleName("Parent depth")
        self.parent_depth.addItems(["1 level", "2 levels"])
        self.parent_depth.currentIndexChanged.connect(self.depth_changed)
        controls.addWidget(self.parent_depth)
        self.build_button = QPushButton("Build map", objectName="primary")
        self.build_button.clicked.connect(
            lambda: self.build_map(
                rebuild=True,
                fresh=self.saved_map is not None
                and not (self.graph.parent_depth and self.graph.truncated),
            )
        )
        controls.addWidget(self.build_button)
        self.cancel_button = QPushButton("Cancel")
        self.cancel_button.clicked.connect(self.cancel)
        self.cancel_button.hide()
        controls.addWidget(self.cancel_button)
        controls.addStretch()
        self.summary = text_label("", "exploreMuted", wrap=False)
        controls.addWidget(self.summary)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Find in map…")
        self.search.setAccessibleName("Find a paper in the reference map")
        self.search.setClearButtonEnabled(True)
        self.search.setMaximumWidth(210)
        self.search.textChanged.connect(self.filter_papers)
        controls.addWidget(self.search)
        layout.addLayout(controls)
        self.activity = QWidget(objectName="exploreActivity")
        activity_layout = QVBoxLayout(self.activity)
        activity_layout.setContentsMargins(0, 0, 0, 0)
        activity_layout.setSpacing(6)
        activity_row = QHBoxLayout()
        self.activity_label = text_label("", "exploreActivityText")
        self.activity_label.setAccessibleName("Map construction status")
        activity_row.addWidget(self.activity_label, 1)
        self.elapsed_label = text_label("", "exploreMuted", wrap=False)
        activity_row.addWidget(self.elapsed_label)
        activity_layout.addLayout(activity_row)
        self.activity_progress = QProgressBar()
        self.activity_progress.setAccessibleName("Map construction in progress")
        self.activity_progress.setRange(0, 0)
        self.activity_progress.setTextVisible(False)
        activity_layout.addWidget(self.activity_progress)
        self.activity.hide()
        layout.addWidget(self.activity)
        self.cooldown = text_label("", "exploreMuted")
        self.cooldown.hide()
        layout.addWidget(self.cooldown)
        self.notice_banner = QWidget(objectName="exploreNoticeBanner")
        notice_row = QHBoxLayout(self.notice_banner)
        notice_row.setContentsMargins(10, 8, 8, 8)
        self.warning = text_label("", "exploreNoticeText")
        self.warning.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        notice_row.addWidget(self.warning, 1)
        self.notice_close = QPushButton(objectName="exploreNoticeClose")
        self.notice_close.setFixedSize(24, 24)
        self.notice_close.setAccessibleName("Dismiss discovery notices")
        self.notice_close.setToolTip("Dismiss notices")
        self.notice_close.clicked.connect(self.dismiss_notice)
        notice_row.addWidget(self.notice_close, 0, Qt.AlignmentFlag.AlignTop)
        self.notice_banner.hide()
        layout.addWidget(self.notice_banner)
        self.splitter = QSplitter()
        self.splitter.setObjectName("exploreSplitter")
        self.splitter.setHandleWidth(6)
        self.splitter.setChildrenCollapsible(False)
        layout.addWidget(self.splitter, 1)
        canvas = QWidget()
        canvas_layout = QVBoxLayout(canvas)
        canvas_layout.setContentsMargins(0, 0, 8, 0)
        self.view = ReferenceView()
        self.view.paper_selected.connect(self.select_paper)
        canvas_layout.addWidget(self.view, 1)
        self.splitter.addWidget(canvas)
        self.inspector = QScrollArea()
        self.inspector.setWidgetResizable(True)
        self.inspector.setMinimumWidth(220)
        self.inspector.setObjectName("exploreInspector")
        content = QWidget()
        details = QVBoxLayout(content)
        details.setContentsMargins(16, 16, 16, 16)
        details.setSpacing(14)
        self.level_label = text_label("SELECTED PAPER", "exploreMuted")
        details.addWidget(self.level_label)
        self.paper_title = text_label("Select a paper", "explorePaperTitle")
        details.addWidget(self.paper_title)
        self.metadata = text_label("", "exploreMuted")
        details.addWidget(self.metadata)
        self.abstract = ChatText()
        self.abstract.setAccessibleName("Paper abstract")
        details.addWidget(self.abstract)
        self.provenance = text_label("", "exploreMuted")
        details.addWidget(self.provenance)
        self.paper_note = text_label("", "exploreMuted")
        details.addWidget(self.paper_note)
        self.citation_text = text_label("", "exploreMuted")
        self.citation_text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        details.addWidget(self.citation_text)
        self.detail_retry = QPushButton("Retry details", objectName="quietButton")
        self.detail_retry.clicked.connect(lambda: self.fetch_details(retry=True))
        details.addWidget(self.detail_retry)
        self.expand_button = QPushButton("Expand references", objectName="quietButton")
        self.expand_button.clicked.connect(self.expand_selected)
        details.addWidget(self.expand_button)
        self.preview_button = QPushButton("Preview", objectName="quietButton")
        self.preview_button.clicked.connect(self.preview_paper)
        details.addWidget(self.preview_button)
        self.add_button = QPushButton("Add", objectName="primary")
        self.add_menu = shelf_menu(self.add_button, lambda seed: self.add_paper(seed=seed))
        self.add_button.clicked.connect(self.move_selected)
        details.addWidget(self.add_button)
        self.local_button = QPushButton("Choose local PDF…", objectName="quietButton")
        shelf_menu(self.local_button, lambda seed: self.add_paper(local=True, seed=seed))
        details.addWidget(self.local_button)
        self.doi_button = QPushButton("Link DOI…", objectName="quietButton")
        self.doi_button.clicked.connect(self.link_doi)
        details.addWidget(self.doi_button)
        self.import_hint = text_label("", "exploreMuted")
        details.addWidget(self.import_hint)
        details.addStretch()
        self.inspector.setWidget(content)
        self.splitter.addWidget(self.inspector)
        self.splitter.handle(1).setToolTip("Drag to resize paper details")
        self.splitter.handle(1).setAccessibleName("Resize paper details")
        self.splitter.setStretchFactor(0, 1)
        self.splitter.setSizes([680, 260])
        self.refresh_controls()

    def set_status(self, text):
        self.status = text
        self.build_button.setToolTip(text)
        self.build_button.setAccessibleDescription(text)
        self.update_activity()

    def update_activity(self):
        busy = self.job is not None
        self.activity.setVisible(busy)
        self.activity_label.setText(self.status)
        elapsed = int(monotonic() - self.started_at) if self.started_at is not None else 0
        self.elapsed_label.setText(f"{elapsed // 60}:{elapsed % 60:02d} elapsed")
        self.update_cooldown()

    def update_cooldown(self):
        seconds = max(0, ceil(SHARED_SCHEDULER.next_rate_limit_expiry() - monotonic()))
        self.cooldown.setVisible(bool(seconds))
        if seconds:
            self.cooldown.setText(
                f"Some metadata sources are rate limited · next source available in {seconds}s"
            )
            if not self.cooldown_timer.isActive():
                self.cooldown_timer.start()
        else:
            self.cooldown_timer.stop()

    def show_notice(self, text, *, force=False):
        if force:
            self.dismissed_notices.discard(text)
        self.warning.setText(text)
        self.notice_banner.setVisible(bool(text) and text not in self.dismissed_notices)

    def dismiss_notice(self):
        self.dismissed_notices.add(self.warning.text())
        self.notice_banner.hide()

    def selected_parent_depth(self):
        return self.parent_depth.currentIndex() + 1 if self.show_parents.isChecked() else 0

    def restore_depths(self, graph):
        for control, setter, value in (
            (self.depth, self.depth.setCurrentIndex, graph.depth - 1),
            (self.show_parents, self.show_parents.setChecked, bool(graph.parent_depth)),
            (self.parent_depth, self.parent_depth.setCurrentIndex, max(0, graph.parent_depth - 1)),
        ):
            was_blocked = control.blockSignals(True)
            setter(value)
            control.blockSignals(was_blocked)

    def restore_map(self, latest=False):
        saved = self.store.maps.load(
            self.root,
            None if latest else self.seeds,
            None if latest else self.depth.currentIndex() + 1,
            self.selected_parent_depth(),
        )
        if latest and saved and saved.seeds & {p.path for p in self.papers} != self.seeds:
            # The latest map was built from other seeds; look for one matching the Seed shelf.
            return self.restore_map()
        if not saved:
            return False
        self.saved_map = saved
        if latest:
            self.restore_depths(saved.graph)
        self.show_graph(saved.graph, fit=True)
        self.saved_status()
        self.refresh_controls()
        return True

    def saved_status(self):
        if not self.saved_map:
            return
        date = datetime.fromtimestamp(self.saved_map.saved).strftime("%d %b, %H:%M")
        changed = self.saved_map.fingerprint != library_fingerprint(self.papers)
        self.set_status(
            f"Saved map · {date} · "
            + (
                "folder changed; Rebuild map to update."
                if changed
                else "restored locally. Rebuild map for fresh results."
            )
        )

    def set_library(self, root, papers):
        old = {(p.path, p.mtime_ns, p.size, p.title) for p in self.papers}
        new = {(p.path, p.mtime_ns, p.size, p.title) for p in papers}
        same_root = root == self.root
        if not same_root:
            if self.detail_job:
                self.detail_job.cancel.set()
            self.detail_lookup.clear()
            self.queued_expansion = ""
            self.dismissed_notices.clear()
            self.view.reset_column_options()
        if same_root and old == new:
            return
        self.root, self.papers = root, list(papers)
        seeds, self.seeds = self.seeds, {p.path for p in papers if p.seed}
        if same_root and (self.saved_map or (self.seeds == seeds and self.graph.edges)):
            # Survey imports and other folder changes keep the map that is on screen.
            self.saved_status()
        elif not self.restore_map(latest=True):
            self.saved_map = None
            self.show_seed_graph()
            self.set_status(
                "Build map to discover the references of your Seed papers."
                if self.seeds
                else "Move papers to Seed in the sidebar, then Build map to explore them."
            )
        self.refresh_controls()

    def show_seed_graph(self):
        self.saved_map = None
        self.pending_selection = ""
        graph = ReferenceGraph(
            depth=self.depth.currentIndex() + 1, parent_depth=self.selected_parent_depth()
        )
        for paper in self.papers:
            if paper.path not in self.seeds:
                continue
            identity = "local:" + paper.path
            graph.nodes[identity] = ReferencePaper(
                identity,
                paper.title,
                paper.authors,
                paper.year,
                paper.abstract,
                local_paths=(paper.path,),
                detail="Build map to discover references.",
            )
            graph.levels[identity] = 0
        self.show_graph(graph, fit=True)

    def set_seeds(self, paths):
        if self.job:
            return
        self.seeds = set(paths)
        if self.restore_map():
            return
        self.show_seed_graph()
        self.set_status(
            "Seed papers changed. Build map to follow these references."
            if self.seeds
            else "Move papers to Seed in the sidebar, then Build map to explore them."
        )
        self.refresh_controls()

    def depth_changed(self):
        if self.job:
            return
        if not self.restore_map():
            self.show_seed_graph()
            self.set_status("Choose Build map to generate this depth.")
            self.refresh_controls()

    def build_map(self, *, rebuild=False, fresh=False):
        if self.job or self.indexing or not self.seeds:
            return
        if not rebuild and self.restore_map() and not self.graph.truncated:
            return
        papers = [p for p in self.papers if p.path in self.seeds]
        depth = self.depth.currentIndex() + 1
        parent_depth = self.selected_parent_depth()
        root, seeds, all_papers = self.root, set(self.seeds), list(self.papers)
        self.build_context = (root, seeds, all_papers)
        self.dismissed_notices.clear()

        def discover(cancel, progress):
            client = self.client_factory(self.store, cancel)
            try:
                if isinstance(client, MetadataResolver) or parent_depth:
                    self.citations.import_legacy_maps(root, self.store.maps, all_papers)
                    explorer = CitationExplorer(client, self.citations, cancel, progress)
                    graph = explorer.build(papers, depth, parent_depth=parent_depth, refresh=fresh)
                else:
                    if hasattr(client, "refresh_cache"):
                        client.refresh_cache = fresh
                    graph = build_graph(papers, depth, client, cancel, progress)
                for path in save_discovered_metadata(self.store.library, all_papers, graph, cancel):
                    self.metadata_changed.emit(path)
                self.store.maps.save(root, seeds, self.store.library.papers(root), graph)
                return graph
            finally:
                client.close()

        self.set_status("Reading PDF bibliographies and checking online references…")
        self.start_task(discover)

    def expand_selected(self):
        identity = self.selected
        if identity not in self.graph.nodes or not 0 <= self.graph.levels[identity] < 4:
            return
        if self.job:
            self.queued_expansion = identity
            self.job.cancel.set()
            self.set_status("Switching to the selected branch…")
            self.update_details()
            return
        current, root, seeds, papers = self.graph, self.root, set(self.seeds), self.papers
        self.build_context = (root, seeds, papers)
        self.queued_expansion = ""

        def expand(cancel, progress):
            client = self.client_factory(self.store, cancel)
            try:
                explorer = CitationExplorer(client, self.citations, cancel, progress)
                if not current.interactive:
                    self.citations.import_map(current, papers)
                graph = explorer.expand(current, identity)
                self.store.maps.save(root, seeds, self.store.library.papers(root), graph)
                return graph
            finally:
                client.close()

        self.set_status("Fetching references for the selected paper…")
        self.start_task(expand)

    def fetch_details(self, *, retry=False):
        paper = self.graph.nodes.get(self.selected)
        if not paper or not (self.graph.interactive or self.saved_map) or paper.abstract:
            return
        if not (paper_identities(paper) or paper.citation):
            return
        if paper.id in self.detail_lookup and not retry:
            return
        if self.detail_job:
            self.detail_job.cancel.set()
            self.detail_lookup.pop(self.detail_identity, None)
        identity, root = paper.id, self.root

        def lookup(cancel, progress):
            del progress
            client = self.client_factory(self.store, cancel)
            try:
                return CitationExplorer(client, self.citations, cancel, None).details(paper)
            finally:
                client.close()

        task = ExploreTask(lookup)
        self.detail_job = task
        self.detail_identity = identity
        self.detail_lookup[identity] = (None, "Fetching abstract…")

        def finished(result, error):
            if self.detail_job is not task:
                return
            self.detail_job = None
            self.detail_identity = ""
            if self.root == root and task.cancel.is_set():
                self.detail_lookup.pop(identity, None)
            if self.root == root and not task.cancel.is_set():
                key = identity
                while key in self.graph.aliases:
                    key = self.graph.aliases[key]
                self.detail_lookup[key] = result or (None, error or "Metadata lookup unavailable")
                if key != identity:
                    self.detail_lookup.pop(identity, None)
                self.update_details()
                self.update_cooldown()
            self.idle.emit()

        task.signals.finished.connect(finished, Qt.ConnectionType.QueuedConnection)
        self.detail_pool.start(task)
        self.update_details()

    def start_task(self, function, importing=False):
        self.importing = importing
        self.job = ExploreTask(function)
        self.started_at = monotonic()
        self.activity_timer.start()
        self.job.signals.progress.connect(self.discovery_progress)
        self.job.signals.finished.connect(self.task_finished)
        self.busy_changed.emit(True)
        self.refresh_controls()
        self.pool.start(self.job)

    def discovery_progress(self, graph, status):
        if self.job and self.job.cancel.is_set():
            return
        self.show_graph(graph)
        self.set_status(status)

    def task_finished(self, result, error):
        importing = self.importing
        self.job = None
        self.importing = False
        self.activity_timer.stop()
        if isinstance(result, ReferenceGraph):
            if self.queued_expansion:
                result.warnings = [
                    notice
                    for notice in result.warnings
                    if not notice.endswith("cancelled. Discovered references were kept.")
                ]
            self.show_graph(result, fit=not result.interactive)
            if result.interactive:
                self.restore_depths(result)
            context = self.build_context
            saved = (
                self.store.maps.load(context[0], context[1], result.depth, result.parent_depth)
                if context
                else None
            )
            if saved and saved.graph.complete == result.complete:
                self.saved_map = saved
            self.set_status(
                "Map saved · reopen this folder to restore it instantly."
                if result.complete and not result.warnings
                else "Partial map · select a paper to inspect its references or retry."
            )
        elif result is not None and importing:
            node = self.graph.nodes.get(self.import_identity)
            if node and not self.import_as_seed:
                # No rebuild follows a Survey import, so link the card to its new PDF here.
                self.graph.nodes[node.id] = replace(node, local_paths=(result.path,))
                self.show_graph(self.graph)
            self.library_changed.emit(result.path)
            self.set_status(
                f"Added to your folder as a {'Seed' if self.import_as_seed else 'Survey'} paper."
                + (
                    " No PDF was found online; choose it from Reading."
                    if result.status == "missing"
                    else ""
                    if self.import_as_seed
                    else " The map is unchanged."
                )
            )
        self.build_context = None
        if error:
            self.set_status(error)
            self.show_notice(error, force=True)
        self.pending_selection = ""
        self.busy_changed.emit(False)
        self.refresh_controls()
        queued = self.queued_expansion
        self.queued_expansion = ""
        if queued:
            while queued in self.graph.aliases:
                queued = self.graph.aliases[queued]
            if queued in self.graph.nodes:
                self.selected = queued
                self.expand_selected()
                return
        self.idle.emit()
        # A new seed explicitly asks for its reference neighborhood; Survey papers are not mapped.
        if (
            result is not None
            and importing
            and self.import_as_seed
            and not getattr(self.window(), "closing", False)
        ):
            QTimer.singleShot(0, self, lambda: self.build_map(rebuild=True))

    def cancel(self):
        self.queued_expansion = ""
        if self.detail_job:
            self.detail_job.cancel.set()
        if self.job:
            self.job.cancel.set()
            self.cancel_button.setEnabled(False)
            self.set_status("Stopping the current operation…")

    def set_indexing(self, active):
        self.indexing = active
        self.refresh_controls()

    def refresh_controls(self):
        busy = self.job is not None
        self.build_button.setEnabled(bool(self.seeds) and not busy and not self.indexing)
        self.build_button.setText(
            ("Adding PDF…" if self.importing else "Building map…")
            if busy
            else ("Rebuild map" if self.saved_map else "Build map")
        )
        self.build_button.setToolTip(
            self.status
            or (
                "Refresh the saved map while keeping known references visible."
                if self.saved_map
                else "Build and save this folder's reference map."
            )
        )
        can_configure = not busy and not self.indexing
        self.depth.setEnabled(can_configure)
        self.show_parents.setEnabled(can_configure)
        self.parent_depth.setEnabled(can_configure and self.show_parents.isChecked())
        self.cancel_button.setVisible(busy)
        self.cancel_button.setEnabled(busy)
        self.update_activity()
        self.update_details()

    def show_graph(self, graph, fit=False):
        previous = self.graph.nodes.get(self.selected)
        had_selection = bool(self.selected and self.selected == self.view.connection_selection)
        selected_was_visible = bool(had_selection and self.view.anchor_rect(self.selected))
        self.graph = graph
        while self.selected in graph.aliases:
            self.selected = graph.aliases[self.selected]
        if self.selected not in graph.nodes:
            paths = set(previous.local_paths) if previous else set()
            self.selected = next(
                (node.id for node in graph.nodes.values() if paths.intersection(node.local_paths)),
                next(iter(graph.nodes), ""),
            )
        if self.pending_selection in graph.nodes:
            self.selected = self.pending_selection
            self.pending_selection = ""
        self.view.set_graph(graph, self.selected, fit=fit)
        if had_selection and self.selected:
            self.view.highlight(self.selected)
        if selected_was_visible and not fit:
            selected = self.selected
            QTimer.singleShot(
                0,
                self.view,
                lambda: (
                    self.view.reveal(selected)
                    if selected == self.selected and not self.view.anchor_rect(selected)
                    else None
                ),
            )
        if graph.parent_depth:
            parents = sum(level < 0 for level in graph.levels.values())
            references = sum(level > 0 for level in graph.levels.values())
            self.summary.setText(f"{parents} citing · {references} referenced")
        elif graph.interactive:
            shared = sum(count > 1 for count in incoming_counts(graph).values())
            references = [paper for paper in graph.nodes.values() if graph.levels[paper.id] > 0]
            matched = sum(bool(paper.source) for paper in references)
            self.summary.setText(
                f"{len(references)} references · {matched} matched online · {shared} shared"
            )
        else:
            shared = sum(count > 1 for count in incoming_counts(graph).values())
            self.summary.setText(f"{len(graph.nodes)} papers · {shared} shared")
        self.show_notice("\n".join(graph.warnings))
        self.filter_papers()
        self.update_details()
        self.graph_changed.emit(graph)

    def filter_papers(self):
        query = self.search.text().casefold().strip()
        self.view.set_query(query)
        matches = sum(matches_query(paper, query) for paper in self.graph.nodes.values())
        self.search.setToolTip(
            f"{matches} matching papers" if query else "Find a paper in this map"
        )

    def select_paper(self, identity):
        if identity and identity not in self.graph.nodes:
            return
        self.selected = identity
        self.view.highlight(identity)
        if identity:
            self.view.reveal(identity)
        self.update_details()
        if identity:
            self.fetch_details()

    def update_details(self):
        paper = self.graph.nodes.get(self.selected)
        busy = self.job is not None or self.indexing
        self.preview_button.setEnabled(paper is not None)
        self.add_button.setEnabled(bool(paper and self.root) and not busy)
        self.local_button.setEnabled(self.add_button.isEnabled())
        self.local_button.setVisible(bool(paper and not paper.local_paths))
        self.doi_button.setVisible(
            bool(paper and (paper.needs_doi or (paper.local_paths and paper.doi)))
        )
        self.doi_button.setText("Change DOI…" if paper and paper.doi else "Link DOI…")
        self.doi_button.setIcon(
            icon("warning", "#543900")
            if paper and paper.needs_doi
            else icon("note", self.theme.accent)
        )
        self.doi_button.setEnabled(not busy)
        self.expand_button.setVisible(
            bool(
                paper
                and (self.graph.interactive or self.saved_map)
                and 0 <= self.graph.levels.get(paper.id, 0) < 4
                and (paper.doi or paper.openalex_id or paper.citation or paper.local_paths)
            )
        )
        self.expand_button.setEnabled(not self.importing and not self.indexing)
        self.expand_button.setText(
            "Expansion queued…"
            if paper and paper.id == self.queued_expansion
            else "Retry references"
            if paper
            and (
                "timed out" in paper.references_status.lower()
                or "unavailable" in paper.references_status.lower()
            )
            else "Expand references"
        )
        self.detail_retry.hide()
        self.citation_text.clear()
        if paper is None:
            self.paper_title.setText("Select a paper")
            for widget in (
                self.metadata,
                self.provenance,
                self.paper_note,
                self.import_hint,
            ):
                widget.clear()
            if self.abstract.text():
                self.abstract.setText("")
            return
        level = self.graph.levels.get(paper.id, 0)
        level_text = f"PARENT LEVEL {-level}" if level < 0 else f"LEVEL {level}"
        self.level_label.setText(f"SELECTED PAPER · {level_text}")
        self.paper_title.setText(paper.title)
        self.metadata.setText(
            "\n".join(
                filter(
                    None,
                    [
                        paper.authors,
                        paper.year,
                        paper.venue,
                        paper.doi,
                        paper.source,
                        "No DOI listed; identified by OpenAlex."
                        if paper.openalex_id and not paper.doi
                        else "",
                    ],
                )
            )
        )
        detail, status = self.detail_lookup.get(paper.id, (None, ""))
        if detail:
            if not reference_title_missing(detail):
                self.paper_title.setText(detail.title)
            self.metadata.setText(
                "\n".join(
                    filter(
                        None,
                        [
                            detail.authors or paper.authors,
                            detail.year or paper.year,
                            detail.venue or paper.venue,
                            detail.doi or paper.doi,
                            detail.source or paper.source,
                        ],
                    )
                )
            )
        abstract = (
            paper.abstract
            or (detail.abstract if detail else "")
            or status
            or (
                "Select this paper to fetch its abstract."
                if self.graph.interactive and (paper_identities(paper) or paper.citation)
                else "No abstract available from the metadata sources."
            )
        )
        self.detail_retry.setVisible(
            status
            in {
                "Lookup timed out",
                "Metadata lookup unavailable",
                "Paper details unavailable",
                "No online match found",
            }
        )
        if self.abstract.text() != abstract:
            self.abstract.setText(abstract)
        related = [("Referenced by", self.graph.parents(paper.id))]
        if level < 0:
            related.insert(0, ("Cites", sorted(b for a, b in self.graph.edges if a == paper.id)))
        provenance = []
        for label, papers in related:
            if papers:
                titles = [self.graph.nodes[p].title for p in papers[:6]]
                if len(papers) > 6:
                    titles.append(f"and {len(papers) - 6} more papers")
                provenance.append("\n".join([label, *titles]))
        if level == 0 and not provenance:
            provenance.append("Seed paper from your folder.")
        self.provenance.setText("\n\n".join(provenance))
        self.paper_note.setText(
            "\n".join(filter(None, [paper.lookup_status, paper.references_status, paper.detail]))
        )
        if paper.citation:
            self.citation_text.setText("Bibliography entry\n" + paper.citation)
        seed = any(path in self.seeds for path in paper.local_paths)
        # Folder papers move between shelves on click; others choose a shelf from the menu.
        self.add_button.setMenu(None if paper.local_paths else self.add_menu)
        self.add_button.setText(
            ("Move to Survey" if seed else "Move to Seed") if paper.local_paths else "Add"
        )
        self.preview_button.setText("Preview in Reading" if paper.local_paths else "Preview")
        self.import_hint.setText(
            "In your folder as a Seed paper."
            if seed
            else "In your folder as a Survey paper. Explore doesn’t map it."
            if paper.local_paths
            else "Adds it to your folder as a Seed or Survey paper, with any PDF found online."
        )

    def preview_paper(self):
        paper = self.graph.nodes.get(self.selected)
        if not paper:
            return
        if paper.local_paths:
            self.reading_requested.emit(paper.local_paths[0])
            return
        dialog = PaperPreview(
            paper,
            self.store,
            self.theme,
            self,
            can_add=self.job is None and not self.indexing and bool(self.root),
        )
        dialog.add_requested.connect(
            lambda path, seed: self.add_paper(
                identity=paper.id, source=Path(path) if path else None, seed=seed
            )
        )
        dialog.exec()
        dialog.reader.close_document(force=True)
        dialog.deleteLater()

    def move_selected(self):
        paper = self.graph.nodes.get(self.selected)
        if paper and paper.local_paths and not self.job:
            path = paper.local_paths[0]
            self.shelf_requested.emit(path, path not in self.seeds)

    def add_paper(self, *, local=False, identity=None, source=None, seed=False):
        paper = self.graph.nodes.get(identity or self.selected)
        if not paper or paper.local_paths or self.job or self.indexing or not self.root:
            return
        if source is None and local:
            path, _ = QFileDialog.getOpenFileName(
                self,
                f"Choose the PDF for {paper.title}",
                self.root,
                "PDF documents (*.pdf)",
            )
            if not path:
                return
            source = Path(path)
        folder = Path(self.root)
        self.import_as_seed = seed
        self.import_identity = paper.id
        self.start_task(
            lambda cancel, _progress: import_paper(
                paper,
                folder,
                self.store,
                cancel,
                source=source,
                seed=seed,
            ),
            importing=True,
        )
        self.set_status("Adding PDF to your folder…" if source else "Finding a PDF to add…")

    def link_doi(self):
        paper = self.graph.nodes.get(self.selected)
        if not paper or self.job or self.indexing:
            return
        if not paper.local_paths and not paper.needs_doi:
            return
        linked = paper.doi
        if not linked and paper.local_paths:
            local = self.store.library.get(paper.local_paths[0])
            linked = self.store.linked_doi(local) if local else ""
        elif not linked:
            linked = self.store.reference_doi(paper.id)
        value, accepted = QInputDialog.getText(
            self,
            "Link paper DOI",
            "DOI or doi.org URL for this paper:",
            text=linked,
        )
        if not accepted:
            return
        try:
            doi = normalize_doi(value)
            for path in paper.local_paths:
                local = self.store.library.get(path)
                if local:
                    self.store.link(local, doi)
            if not paper.local_paths:
                self.store.link_reference(paper.id, doi)
            self.pending_selection = "doi:" + doi
        except DiscoveryError as error:
            self.show_notice(str(error), force=True)
            return
        self.build_map(rebuild=True, fresh=True)

    def set_theme(self, theme):
        self.theme = self.view.theme = theme
        self.build_button.setIcon(icon("tree", "#ffffff"))
        self.notice_close.setIcon(icon("close", theme.muted))
        self.preview_button.setIcon(icon("book", theme.accent))
        self.add_button.setIcon(icon("plus", "#ffffff"))
        self.view.set_graph(self.graph, self.selected)
        self.update_details()
