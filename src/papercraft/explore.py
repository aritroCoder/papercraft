"""Native Shared roots workspace: citation graph, paper preview, and folder imports."""

from datetime import datetime
from pathlib import Path
from threading import Event

from PySide6.QtCore import QObject, QRunnable, Qt, QThreadPool, QTimer, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from papercraft.icons import icon
from papercraft.paper_import import import_seed
from papercraft.reference_maps import library_fingerprint
from papercraft.reference_view import ReferenceView
from papercraft.references import (
    Cancelled,
    CrossrefClient,
    DiscoveryError,
    ReferenceGraph,
    ReferencePaper,
    ReferenceStore,
    build_graph,
    normalize_doi,
)
from papercraft.themes import THEMES, serif_family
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
    idle = Signal()
    busy_changed = Signal(bool)
    graph_changed = Signal(object)

    def __init__(self, library, parent=None):
        super().__init__(parent)
        self.setObjectName("explorePanel")
        self.store = ReferenceStore(library)
        self.theme = THEMES["Fieldnotes"]
        self.root = ""
        self.papers = []
        self.seeds = set()
        self.graph = ReferenceGraph()
        self.selected = ""
        self.pending_selection = ""
        self.job = None
        self.importing = False
        self.indexing = False
        self.saved_map = None
        self.build_context = None
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(1)
        self.client_factory = CrossrefClient
        self.build_ui()

    def build_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 18, 22, 12)
        layout.setSpacing(12)
        heading = QHBoxLayout()
        self.title = text_label("Ideas in common", "exploreTitle")
        heading.addWidget(self.title, 1)
        self.summary = text_label("", "exploreMuted", wrap=False)
        heading.addWidget(self.summary)
        layout.addLayout(heading)
        layout.addWidget(
            text_label(
                "Follow references from your folder. "
                "Scroll each level independently. Select a paper to see its incoming citations.",
                "exploreMuted",
            )
        )
        controls = QHBoxLayout()
        controls.addWidget(text_label("Depth", wrap=False))
        self.depth = ComboBox()
        self.depth.setAccessibleName("Reference depth")
        self.depth.addItems(["1 level", "2 levels", "3 levels", "4 levels"])
        self.depth.setCurrentIndex(1)
        self.depth.currentIndexChanged.connect(self.depth_changed)
        controls.addWidget(self.depth)
        self.build_button = QPushButton("Build map", objectName="primary")
        self.build_button.clicked.connect(
            lambda: self.build_map(rebuild=True, fresh=self.saved_map is not None)
        )
        controls.addWidget(self.build_button)
        self.cancel_button = QPushButton("Cancel")
        self.cancel_button.clicked.connect(self.cancel)
        self.cancel_button.hide()
        controls.addWidget(self.cancel_button)
        controls.addStretch()
        self.search = QLineEdit()
        self.search.setPlaceholderText("Find in map…")
        self.search.setAccessibleName("Find a paper in the reference map")
        self.search.setClearButtonEnabled(True)
        self.search.setMaximumWidth(210)
        self.search.textChanged.connect(self.filter_papers)
        controls.addWidget(self.search)
        layout.addLayout(controls)
        self.progress_label = text_label(
            "Lookup uses Crossref, DataCite and OpenAlex. Text recognition runs locally.",
            "exploreMuted",
        )
        self.progress_label.setAccessibleName("Discovery status")
        self.progress_label.setMaximumHeight(44)
        layout.addWidget(self.progress_label)
        self.warning = text_label("", "exploreNotice")
        self.warning.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.warning.hide()
        layout.addWidget(self.warning)
        self.splitter = QSplitter()
        self.splitter.setChildrenCollapsible(False)
        layout.addWidget(self.splitter, 1)
        canvas = QWidget()
        canvas_layout = QVBoxLayout(canvas)
        canvas_layout.setContentsMargins(0, 0, 8, 0)
        picker_row = QHBoxLayout()
        picker_row.addWidget(text_label("Select paper", wrap=False))
        self.paper_picker = ComboBox()
        self.paper_picker.setAccessibleName("Select a paper to inspect")
        self.paper_picker.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.paper_picker.setMinimumWidth(100)
        self.paper_picker.setSizeAdjustPolicy(
            ComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.paper_picker.setMinimumContentsLength(10)
        self.paper_picker.currentIndexChanged.connect(self.picker_selected)
        picker_row.addWidget(self.paper_picker, 1)
        canvas_layout.addLayout(picker_row)
        self.view = ReferenceView()
        self.view.paper_selected.connect(self.select_paper)
        canvas_layout.addWidget(self.view, 1)
        footer = QHBoxLayout()
        footer.addWidget(
            text_label("Only the selected paper’s incoming citations are shown.", "exploreMuted"), 1
        )
        clear = QPushButton("Clear selection", objectName="quietButton")
        clear.clicked.connect(lambda: self.select_paper(""))
        footer.addWidget(clear)
        canvas_layout.addLayout(footer)
        self.splitter.addWidget(canvas)
        self.inspector = QScrollArea()
        self.inspector.setWidgetResizable(True)
        self.inspector.setMinimumWidth(220)
        self.inspector.setMaximumWidth(330)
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
        self.abstract = text_label()
        self.abstract.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        details.addWidget(self.abstract)
        self.provenance = text_label("", "exploreMuted")
        details.addWidget(self.provenance)
        self.paper_note = text_label("", "exploreMuted")
        details.addWidget(self.paper_note)
        self.preview_button = QPushButton("Preview", objectName="quietButton")
        self.preview_button.clicked.connect(self.preview_paper)
        details.addWidget(self.preview_button)
        self.add_button = QPushButton("Add as seed", objectName="primary")
        self.add_button.clicked.connect(self.add_seed)
        details.addWidget(self.add_button)
        self.local_button = QPushButton("Choose local PDF…", objectName="quietButton")
        self.local_button.clicked.connect(lambda: self.add_seed(local=True))
        details.addWidget(self.local_button)
        self.doi_button = QPushButton("Link DOI…", objectName="quietButton")
        self.doi_button.clicked.connect(self.link_doi)
        details.addWidget(self.doi_button)
        self.import_hint = text_label("", "exploreMuted")
        details.addWidget(self.import_hint)
        details.addStretch()
        self.inspector.setWidget(content)
        self.splitter.addWidget(self.inspector)
        self.splitter.setStretchFactor(0, 1)
        self.splitter.setSizes([680, 260])
        self.refresh_controls()

    def restore_map(self, latest=False):
        saved = self.store.maps.load(
            self.root,
            None if latest else self.seeds,
            None if latest else self.depth.currentIndex() + 1,
        )
        if not saved:
            return False
        self.saved_map = saved
        if latest:
            paths = {paper.path for paper in self.papers}
            self.seeds = saved.seeds & paths
            self.depth.blockSignals(True)
            self.depth.setCurrentIndex(saved.graph.depth - 1)
            self.depth.blockSignals(False)
        self.show_graph(saved.graph, fit=True)
        self.saved_status()
        self.refresh_controls()
        return True

    def saved_status(self):
        if not self.saved_map:
            return
        date = datetime.fromtimestamp(self.saved_map.saved).strftime("%d %b, %H:%M")
        changed = self.saved_map.fingerprint != library_fingerprint(self.papers)
        self.progress_label.setText(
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
        if same_root and old == new:
            return
        old_paths = {p.path for p in self.papers} if same_root else set()
        self.root, self.papers = root, list(papers)
        paths = {p.path for p in papers}
        self.seeds = (self.seeds & paths if same_root else set()) | (paths - old_paths)
        if same_root and self.saved_map:
            self.saved_status()
        elif not self.restore_map(latest=True):
            self.saved_map = None
            self.show_seed_graph()
            self.progress_label.setText("Choose seeds and Build map to discover their references.")
        self.refresh_controls()

    def show_seed_graph(self):
        self.saved_map = None
        self.pending_selection = ""
        graph = ReferenceGraph(depth=self.depth.currentIndex() + 1)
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
        self.progress_label.setText("Seed selection changed. Build map to follow these references.")
        self.refresh_controls()

    def depth_changed(self):
        if self.job:
            return
        if not self.restore_map():
            self.show_seed_graph()
            self.progress_label.setText("Choose Build map to generate this depth.")
            self.refresh_controls()

    def build_map(self, *, rebuild=False, fresh=False):
        if self.job or self.indexing or not self.seeds:
            return
        if not rebuild and self.restore_map():
            return
        papers = [p for p in self.papers if p.path in self.seeds]
        depth = self.depth.currentIndex() + 1
        root, seeds, all_papers = self.root, set(self.seeds), list(self.papers)
        self.build_context = (root, seeds, all_papers)

        def discover(cancel, progress):
            client = self.client_factory(self.store, cancel)
            if hasattr(client, "refresh_cache"):
                client.refresh_cache = fresh
            try:
                graph = build_graph(papers, depth, client, cancel, progress)
                self.store.maps.save(root, seeds, all_papers, graph)
                return graph
            finally:
                client.close()

        self.start_task(discover)
        self.progress_label.setText("Resolving papers · parallel lookups and batched references…")

    def start_task(self, function, importing=False):
        self.importing = importing
        self.job = ExploreTask(function)
        self.job.signals.progress.connect(self.discovery_progress)
        self.job.signals.finished.connect(self.task_finished)
        self.busy_changed.emit(True)
        self.refresh_controls()
        self.pool.start(self.job)

    def discovery_progress(self, graph, status):
        self.show_graph(graph)
        self.progress_label.setText(status)
        self.progress_label.setToolTip(status)

    def task_finished(self, result, error):
        importing = self.importing
        self.job = None
        self.importing = False
        if isinstance(result, ReferenceGraph):
            self.show_graph(result, fit=True)
            context = self.build_context
            saved = self.store.maps.load(context[0], context[1], result.depth) if context else None
            if saved and saved.graph.complete == result.complete:
                self.saved_map = saved
            self.progress_label.setText(
                "Map saved · reopen this folder to restore it instantly."
                if result.complete and not result.warnings
                else "Partial map · see discovery notices below."
            )
        elif result is not None and importing:
            self.library_changed.emit(result.path)
            self.progress_label.setText("Added to your folder and indexed as a seed.")
        self.build_context = None
        if error:
            self.warning.setText(error)
            self.warning.show()
        self.pending_selection = ""
        self.busy_changed.emit(False)
        self.refresh_controls()
        self.idle.emit()
        # Import explicitly requests a new seed, so refresh its new reference neighborhood.
        if result is not None and importing and not getattr(self.window(), "closing", False):
            QTimer.singleShot(0, self, lambda: self.build_map(rebuild=True))

    def cancel(self):
        if self.job:
            self.job.cancel.set()
            self.cancel_button.setEnabled(False)
            self.progress_label.setText("Stopping the current operation…")

    def set_indexing(self, active):
        self.indexing = active
        self.refresh_controls()

    def refresh_controls(self):
        busy = self.job is not None
        self.build_button.setEnabled(bool(self.seeds) and not busy and not self.indexing)
        self.build_button.setText("Rebuild map" if self.saved_map else "Build map")
        self.build_button.setToolTip(
            "Fetch fresh metadata and replace the saved map."
            if self.saved_map
            else "Build and save this folder's reference map."
        )
        self.depth.setEnabled(not busy and not self.indexing)
        self.cancel_button.setVisible(busy)
        self.cancel_button.setEnabled(busy)
        self.update_details()

    def show_graph(self, graph, fit=False):
        previous = self.graph.nodes.get(self.selected)
        self.graph = graph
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
        shared = sum(len(graph.parents(identity)) > 1 for identity in graph.nodes)
        self.summary.setText(f"{len(graph.nodes)} papers · {shared} shared")
        self.warning.setText("\n".join(graph.warnings))
        self.warning.setVisible(bool(graph.warnings))
        self.filter_papers()
        self.update_details()
        self.graph_changed.emit(graph)

    def filter_papers(self):
        query = self.search.text().casefold().strip()
        self.paper_picker.blockSignals(True)
        self.paper_picker.clear()
        for identity, paper in sorted(
            self.graph.nodes.items(), key=lambda item: item[1].title.casefold()
        ):
            match = query in f"{paper.title} {paper.authors} {paper.year}".casefold()
            if identity in self.view.nodes:
                self.view.nodes[identity].set_match(match)
            if match:
                if paper.needs_doi:
                    self.paper_picker.addItem(icon("warning", "#543900"), paper.title, identity)
                else:
                    self.paper_picker.addItem(paper.title, identity)
                self.paper_picker.setItemData(
                    self.paper_picker.count() - 1,
                    paper.detail,
                    Qt.ItemDataRole.ToolTipRole,
                )
        self.paper_picker.setCurrentIndex(self.paper_picker.findData(self.selected))
        self.paper_picker.blockSignals(False)
        if query and self.paper_picker.count() == 0:
            self.paper_picker.setPlaceholderText("No matches in this map")
        else:
            self.paper_picker.setPlaceholderText("Choose a paper")

    def picker_selected(self, index):
        identity = self.paper_picker.itemData(index)
        if identity:
            self.select_paper(identity)
            self.view.reveal(identity)

    def select_paper(self, identity):
        if identity and identity not in self.graph.nodes:
            return
        self.selected = identity
        self.view.highlight(identity)
        if identity:
            self.view.reveal(identity)
        self.paper_picker.blockSignals(True)
        self.paper_picker.setCurrentIndex(self.paper_picker.findData(identity))
        self.paper_picker.blockSignals(False)
        self.update_details()

    def update_details(self):
        paper = self.graph.nodes.get(self.selected)
        busy = self.job is not None or self.indexing
        self.preview_button.setEnabled(paper is not None)
        self.add_button.setEnabled(bool(paper and not paper.local_paths and self.root) and not busy)
        self.local_button.setEnabled(self.add_button.isEnabled())
        self.local_button.setVisible(bool(paper and not paper.local_paths and paper.pdf_url))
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
        if paper is None:
            self.paper_title.setText("Select a paper")
            for widget in (
                self.metadata,
                self.abstract,
                self.provenance,
                self.paper_note,
                self.import_hint,
            ):
                widget.clear()
            return
        level = self.graph.levels.get(paper.id, 0)
        self.level_label.setText(f"SELECTED PAPER · LEVEL {level}")
        self.paper_title.setText(paper.title)
        self.metadata.setText(
            "\n".join(
                filter(
                    None,
                    [
                        paper.authors,
                        paper.year,
                        paper.doi,
                        paper.source,
                        "No DOI listed; identified by OpenAlex."
                        if paper.openalex_id and not paper.doi
                        else "",
                    ],
                )
            )
        )
        self.abstract.setText(
            paper.abstract[:1800] or "No abstract available. Preview shows the full metadata."
        )
        parents = self.graph.parents(paper.id)
        self.provenance.setText(
            "Referenced by\n"
            + "\n".join(self.graph.nodes[p].title for p in parents[:6])
            + (f"\nand {len(parents) - 6} more papers" if len(parents) > 6 else "")
            if parents
            else "Seed paper from your folder."
        )
        self.paper_note.setText(paper.detail)
        self.add_button.setText("In your folder" if paper.local_paths else "Add as seed")
        self.preview_button.setText("Preview in Reading" if paper.local_paths else "Preview")
        self.import_hint.setText(
            "Already in the folder and included as a seed."
            if paper.local_paths
            else "Adds the open-access PDF to your folder and indexes it as a seed."
            if paper.pdf_url
            else "Choose a local PDF to copy into this folder and use as a seed."
        )

    def preview_paper(self):
        paper = self.graph.nodes.get(self.selected)
        if not paper:
            return
        if paper.local_paths:
            self.reading_requested.emit(paper.local_paths[0])
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("Paper preview")
        dialog.resize(660, 570)
        layout = QVBoxLayout(dialog)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        body = QWidget()
        content = QVBoxLayout(body)
        content.addWidget(text_label(paper.title, "explorePaperTitle"))
        content.addWidget(text_label(" · ".join(filter(None, [paper.authors, paper.year]))))
        content.addWidget(text_label(paper.doi, "exploreMuted"))
        abstract = text_label(paper.abstract or "No abstract available from the metadata sources.")
        abstract.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        content.addWidget(abstract)
        content.addWidget(text_label(paper.detail, "exploreMuted"))
        content.addStretch()
        scroll.setWidget(body)
        layout.addWidget(scroll, 1)
        layout.addWidget(
            text_label(
                "Metadata preview · add a PDF as a seed to read and chat with it.", "exploreMuted"
            )
        )
        row = QHBoxLayout()
        add = QPushButton("Add as seed", objectName="primary")
        add.setEnabled(self.job is None and not self.indexing)
        add.clicked.connect(lambda: (dialog.accept(), self.add_seed(identity=paper.id)))
        row.addWidget(add)
        close = QPushButton("Close")
        close.clicked.connect(dialog.accept)
        row.addWidget(close)
        layout.addLayout(row)
        dialog.exec()
        dialog.deleteLater()

    def add_seed(self, checked=False, *, local=False, identity=None):
        paper = self.graph.nodes.get(identity or self.selected)
        if not paper or paper.local_paths or self.job or self.indexing or not self.root:
            return
        source = None
        if local or not paper.pdf_url:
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
        self.start_task(
            lambda cancel, _progress: import_seed(
                paper,
                folder,
                self.store,
                cancel,
                source=source,
            ),
            importing=True,
        )
        self.progress_label.setText("Adding PDF to your folder…")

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
            self.warning.setText(str(error))
            self.warning.show()
            return
        self.build_map(rebuild=True)

    def set_theme(self, theme):
        self.theme = self.view.theme = theme
        self.build_button.setIcon(icon("tree", "#ffffff"))
        self.preview_button.setIcon(icon("book", theme.accent))
        self.add_button.setIcon(icon("plus", "#ffffff"))
        font = QFont(serif_family() if theme.serif else self.font().family())
        font.setPixelSize(29)
        self.title.setFont(font)
        self.view.set_graph(self.graph, self.selected)
        self.update_details()
