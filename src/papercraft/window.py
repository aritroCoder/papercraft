"""The native desktop library and abstract workspace."""

import sqlite3
from dataclasses import replace
from pathlib import Path
from threading import Event

from PySide6.QtCore import QEvent, QRect, QSettings, QSize, Qt, QThreadPool, QTimer, QUrl
from PySide6.QtGui import (
    QAction,
    QColor,
    QDesktopServices,
    QFont,
    QFontMetrics,
    QKeySequence,
    QPainter,
    QPen,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QButtonGroup,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QStackedWidget,
    QStyle,
    QStyledItemDelegate,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from papercraft import __version__
from papercraft.ai import ChatStore
from papercraft.chat import ChatPanel
from papercraft.chrome import StatusStrip, TitleBar, WindowResize
from papercraft.enrichment import EnrichmentWorker, metadata_stamp, needs_enrichment
from papercraft.explore import ExplorePanel
from papercraft.icons import icon
from papercraft.indexing import IndexResult, IndexWorker
from papercraft.library import Library, Note, Paper
from papercraft.notebook import NoteDelegate, NotePane, parse_page_link, plain_to_markdown
from papercraft.paper_import import import_paper
from papercraft.reader import Reader
from papercraft.references import DiscoveryError, ReferencePaper
from papercraft.settings import ConnectionSettings
from papercraft.tags import FilterButton, TagChip, TagPicker, paint_tag
from papercraft.themes import THEMES, apply_theme
from papercraft.widgets import ComboBox as QComboBox
from papercraft.widgets import FlowLayout, ReadingText


def label(text="", name="", muted=False, wrap=False) -> QLabel:
    widget = QLabel(text)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    widget.setObjectName(name)
    widget.setProperty("muted", muted)
    widget.setWordWrap(wrap)
    return widget


def readable_size(size: int) -> str:
    return f"{size / 1024 / 1024:.1f} MB" if size >= 1024 * 1024 else f"{size / 1024:.0f} KB"


SHELF_HEADER = Qt.ItemDataRole.UserRole + 3


def shelf_groups(papers):
    """Seed papers first, then Survey papers, each led by a non-selectable heading."""
    for seed, name, hint in (
        (True, "SEED PAPERS", "Explore maps the references and citations of these papers."),
        (False, "SURVEY PAPERS", "Kept for your literature survey. Explore doesn’t map them."),
    ):
        group = [p for p in papers if p.seed == seed]
        header = QListWidgetItem(f"{name}   {len(group):02d}")
        header.setFlags(Qt.ItemFlag.NoItemFlags)
        header.setData(SHELF_HEADER, True)
        header.setToolTip(hint + " Right-click a paper to move it.")
        yield header, group


def paint_shelf_header(painter, option, index, theme):
    painter.save()
    font = QFont(option.font)
    font.setPixelSize(10)
    font.setWeight(QFont.Weight.DemiBold)
    font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 2)
    painter.setFont(font)
    painter.setPen(QColor(theme.sidebar_muted or theme.muted))
    painter.drawText(
        option.rect.adjusted(6, 0, -6, -4),
        Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignBottom,
        index.data(Qt.ItemDataRole.DisplayRole),
    )
    painter.restore()


class PaperDelegate(QStyledItemDelegate):
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        window.paper_list.viewport().installEventFilter(self)

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.Resize:
            # A scrollbar also changes the available width for wrapping.
            self.window.paper_list.scheduleDelayedItemsLayout()
        return super().eventFilter(watched, event)

    def tag_font(self):
        font = QFont(self.window.search.font())
        font.setPixelSize(11)
        font.setWeight(QFont.Weight.Normal)
        return font

    def tag_rects(self, paper, width):
        """Wrap every tag, including names wider than the sidebar, without a count limit."""
        metrics = QFontMetrics(self.tag_font())
        width = max(28, width)
        x = y = row_height = 0
        rects = []
        for tag in paper.tags:
            chip_width = min(metrics.horizontalAdvance(tag.name) + 27, width)
            if x and x + chip_width > width:
                x = 0
                y += row_height + 5
                row_height = 0
            text_bounds = metrics.boundingRect(
                QRect(0, 0, chip_width - 26, 0),
                Qt.TextFlag.TextWordWrap | Qt.TextFlag.TextWrapAnywhere,
                tag.name,
            )
            height = max(22, text_bounds.height() + 4)
            rects.append(QRect(x, y, chip_width, height))
            row_height = max(row_height, height)
            x += chip_width + 5
        return rects

    def sizeHint(self, option, index):
        if index.data(SHELF_HEADER):
            return QSize(240, 34)
        paper = index.data(Qt.ItemDataRole.UserRole)
        height = 80
        if paper and paper.tags:
            rects = self.tag_rects(paper, self.window.paper_list.viewport().width() - 28)
            height = 84 + max(rect.bottom() + 1 for rect in rects)
        return QSize(240, height)

    def paint(self, painter: QPainter, option, index):
        if index.data(SHELF_HEADER):
            paint_shelf_header(painter, option, index, self.window.theme)
            return
        paper = index.data(Qt.ItemDataRole.UserRole)
        if not paper:
            return
        theme = self.window.theme
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = option.rect.adjusted(2, 3, -2, -3)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)
        if selected or hovered:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(theme.selection))
            painter.drawRoundedRect(rect, theme.radius, theme.radius)
        if option.state & QStyle.StateFlag.State_HasFocus:
            painter.setPen(QPen(QColor(theme.sidebar_muted or theme.accent), 1))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(rect.adjusted(1, 1, -1, -1), theme.radius, theme.radius)
        text_rect = rect.adjusted(12, 9, -12, -9)
        font = QFont(self.window.search.font())
        font.setPixelSize(13)
        font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(font)
        painter.setPen(QColor(theme.sidebar_ink or theme.ink))
        painter.setClipRect(QRect(text_rect.x(), text_rect.y(), text_rect.width(), 36))
        painter.drawText(
            text_rect, Qt.TextFlag.TextWordWrap | Qt.AlignmentFlag.AlignTop, paper.title
        )
        painter.setClipping(False)
        font.setPixelSize(11)
        font.setWeight(QFont.Weight.Normal)
        painter.setFont(font)
        painter.setPen(QColor(theme.sidebar_muted or theme.muted))
        details = " · ".join(
            filter(
                None,
                [
                    paper.authors.split(";")[0].split(",")[0],
                    paper.year,
                    f"{paper.pages}p" if paper.pages else "",
                ],
            )
        )
        if paper.status in {"error", "locked", "scanned", "missing"}:
            details = (
                {
                    "error": "Unable to index",
                    "locked": "Password protected",
                    "scanned": "No text layer",
                    "missing": "PDF needed",
                }[paper.status]
                + " · "
                + details
            )
        if paper.bookmarked:
            details = "★ " + details
        painter.drawText(
            QRect(text_rect.x(), rect.top() + 51, text_rect.width(), 16),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            painter.fontMetrics().elidedText(
                details, Qt.TextElideMode.ElideRight, text_rect.width()
            ),
        )
        if paper.tags:
            painter.setFont(self.tag_font())
            for tag, chip_rect in zip(
                paper.tags, self.tag_rects(paper, text_rect.width()), strict=True
            ):
                paint_tag(
                    painter,
                    chip_rect.translated(text_rect.x(), rect.top() + 73),
                    tag,
                    theme,
                    sidebar=True,
                    wrap=True,
                )
        painter.restore()


class ShelfDelegate(QStyledItemDelegate):
    """Explore's Seed and Survey rows; selecting one finds the paper on the map."""

    def __init__(self, window):
        super().__init__(window)
        self.window = window

    def sizeHint(self, option, index):
        return QSize(220, 34 if index.data(SHELF_HEADER) else 88)

    def paint(self, painter, option, index):
        theme = self.window.theme
        if index.data(SHELF_HEADER):
            paint_shelf_header(painter, option, index, theme)
            return
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if not option.state & QStyle.StateFlag.State_Enabled:
            painter.setOpacity(0.5)
        font = QFont(option.font)
        font.setPixelSize(12)
        painter.setFont(font)
        painter.setPen(QColor(theme.sidebar_ink or theme.ink))
        needs_doi = bool(index.data(Qt.ItemDataRole.UserRole + 2))
        if needs_doi:
            self.window.doi_warning_icon.paint(
                painter,
                option.rect.right() - 23,
                option.rect.top() + 13,
                18,
                18,
            )
        title = option.rect.adjusted(9, 12, -30 if needs_doi else -9, -31)
        painter.save()
        painter.setClipRect(title)
        painter.drawText(
            title,
            Qt.TextFlag.TextWordWrap | Qt.AlignmentFlag.AlignTop,
            index.data(Qt.ItemDataRole.DisplayRole),
        )
        painter.restore()
        paper = index.data(Qt.ItemDataRole.UserRole + 1)
        if paper:
            font.setPixelSize(10)
            painter.setFont(font)
            painter.setPen(QColor(theme.sidebar_muted or theme.muted))
            painter.drawText(
                option.rect.adjusted(9, 62, -9, -8),
                "DOI match needs help"
                if needs_doi
                else f"{paper.pages} {'page' if paper.pages == 1 else 'pages'}",
            )
        if option.state & QStyle.StateFlag.State_HasFocus:
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(theme.accent), 1))
            painter.drawRoundedRect(option.rect.adjusted(1, 1, -1, -1), 5, 5)
        painter.restore()

    def editorEvent(self, event, model, option, index):
        if not index.flags() & Qt.ItemFlag.ItemIsEnabled:
            return False
        clicked = (
            event.type() == QEvent.Type.MouseButtonRelease
            and event.button() == Qt.MouseButton.LeftButton
        )
        keyed = event.type() == QEvent.Type.KeyPress and event.key() in {
            Qt.Key.Key_Space,
            Qt.Key.Key_Select,
        }
        if not (clicked or keyed):
            return False
        path = index.data(Qt.ItemDataRole.UserRole)
        for paper in self.window.explore.graph.nodes.values():
            if path in paper.local_paths:
                self.window.explore.select_paper(paper.id)
                break
        else:
            self.window.statusBar().showMessage(
                "This paper isn’t on the map. Move it to Seed to explore its references.", 6000
            )
        return True


class MainWindow(QMainWindow):
    def __init__(self, library: Library, settings: QSettings, auto_index=True, chat_store=None):
        super().__init__()
        self.library = library
        self.settings = settings
        self.chat_store = chat_store if chat_store is not None else ChatStore(library)
        self.theme = THEMES.get(settings.value("theme", "Fieldnotes"), THEMES["Fieldnotes"])
        self.root = str(settings.value("folder", ""))
        self.current: Paper | None = None
        self.all_papers: list[Paper] = []
        self.worker = None
        self.enrichment_worker = None
        self.enrichment_pending = {}
        self.enrichment_messages = {}
        self.closing = self.drop_unsaved_notes = False
        self._populating = False
        self.workspace_mode = "reading"
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(1)
        self.notes_expanded = False
        try:
            sizes = settings.value("notes/sizes", [640, 420], type=list)
            self.notes_sizes = [int(v) for v in sizes][:2]
        except (TypeError, ValueError):
            self.notes_sizes = [640, 420]
        self.setWindowTitle("Papercraft")
        self.setWindowFlag(Qt.WindowType.FramelessWindowHint)
        self.setMinimumSize(820, 620)
        self.resize(1180, 820)
        self.setAcceptDrops(True)
        self.settings_page = None
        self.build_ui()
        self.build_menu()
        self.resize_controller = WindowResize(self)
        for widget in self.findChildren(QWidget):
            widget.setMouseTracking(True)
        self.set_theme(self.theme.name)
        if settings.contains("geometry"):
            self.restoreGeometry(settings.value("geometry"))
        if settings.contains("splitter"):
            self.splitter.restoreState(settings.value("splitter"))
        if settings.contains("chat/splitter"):
            self.reading_splitter.restoreState(settings.value("chat/splitter"))
        self.chat_button.setChecked(settings.value("chat/visible", False, type=bool))
        self.sidebar.setVisible(settings.value("sidebar", True, type=bool))
        self.sidebar_action.setChecked(self.sidebar.isVisibleTo(self))
        if self.root:
            self.folder_button.setText(Path(self.root).name or self.root)
            self.folder_button.setToolTip(self.root)
            self.reload_library(str(settings.value("lastPaper", "")))
            if auto_index:
                QTimer.singleShot(0, self, self.start_index)
        else:
            self.update_empty()
        self.set_sidebar_tab(settings.value("sidebar/tab", 0, type=int))
        note = self.library.note(settings.value("notes/open", 0, type=int))
        if note and note.root == self.root:
            self.open_note(note.id, settings.value("notes/expanded", False, type=bool))

    def build_ui(self):
        shell = QFrame(objectName="windowShell")
        shell_layout = QVBoxLayout(shell)
        shell_layout.setContentsMargins(1, 1, 1, 1)
        shell_layout.setSpacing(0)
        self.title_bar = TitleBar(self)
        shell_layout.addWidget(self.title_bar)
        self.status_strip = StatusStrip()
        self.setCentralWidget(shell)
        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.splitter.setObjectName("workspace")
        self.splitter.setHandleWidth(1)
        self.splitter.setChildrenCollapsible(False)
        self.workspace_pages = QStackedWidget()
        self.workspace_pages.addWidget(self.splitter)
        shell_layout.addWidget(self.workspace_pages, 1)
        shell_layout.addWidget(self.status_strip)
        self.sidebar = QWidget(objectName="sidebar")
        self.sidebar.setMinimumWidth(240)
        self.sidebar.setMaximumWidth(480)
        side = QVBoxLayout(self.sidebar)
        side.setContentsMargins(20, 25, 20, 14)
        side.setSpacing(12)
        self.brand = label("papercraft", "brand")
        brand_row = QHBoxLayout()
        self.brand_icon = QLabel()
        self.brand_icon.setFixedSize(22, 24)
        brand_row.addWidget(self.brand_icon)
        brand_row.addWidget(self.brand, 1)
        side.addLayout(brand_row)
        self.mode_button = QPushButton("Reading", objectName="workspaceSwitch")
        self.mode_button.setAccessibleName("Switch between Reading and Explore")
        self.mode_menu = QMenu(self.mode_button)
        self.reading_action = self.mode_menu.addAction("Reading — read and chat with AI")
        self.explore_action = self.mode_menu.addAction("Explore — follow paper references")
        for action in (self.reading_action, self.explore_action):
            action.setCheckable(True)
        self.reading_action.setChecked(True)
        self.reading_action.triggered.connect(lambda: self.set_workspace("reading"))
        self.explore_action.triggered.connect(lambda: self.set_workspace("explore"))
        self.mode_button.setMenu(self.mode_menu)
        side.addWidget(self.mode_button)
        self.folder_button = QPushButton("Choose a folder", objectName="folderButton")
        self.folder_button.setMinimumHeight(40)
        self.folder_button.setAccessibleName("Choose research paper folder")
        self.folder_button.clicked.connect(self.choose_folder)
        side.addWidget(self.folder_button)
        tabs = QFrame(objectName="sidebarTabs")
        tab_row = QHBoxLayout(tabs)
        tab_row.setContentsMargins(3, 3, 3, 3)
        tab_row.setSpacing(2)
        self.sidebar_tabs = QButtonGroup(self)
        for index, text in enumerate(("All papers", "Notes")):
            button = QPushButton(text)
            button.setCheckable(True)
            button.setAccessibleName(f"Show {text.lower()} in this library")
            self.sidebar_tabs.addButton(button, index)
            tab_row.addWidget(button)
        self.sidebar_tabs.idClicked.connect(self.set_sidebar_tab)
        side.addWidget(tabs)
        self.papers_page = QWidget()
        side_papers = QVBoxLayout(self.papers_page)
        side_papers.setContentsMargins(0, 0, 0, 0)
        side_papers.setSpacing(12)
        side.addWidget(self.papers_page, 1)
        self.search = QLineEdit(objectName="librarySearch")
        self.search.setPlaceholderText("Find a paper…")
        self.search.setAccessibleName("Search library by title, author, filename, or abstract")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self.populate)
        side_papers.addWidget(self.search)
        filters = QHBoxLayout()
        filters.setSpacing(6)
        self.sort = QComboBox(objectName="librarySort")
        self.sort.addItems(["Title A–Z", "Recently modified"])
        self.sort.setAccessibleName("Sort papers")
        self.sort.currentIndexChanged.connect(self.populate)
        filters.addWidget(self.sort, 1)
        self.filter_popup = TagPicker(self, filter_mode=True)
        self.filter_popup.changed.connect(self.populate)
        self.filter_popup.manage_requested.connect(lambda: self.open_settings(page="tags"))
        self.only_saved = self.filter_popup.saved
        self.filter_button = FilterButton()
        self.filter_button.clicked.connect(self.show_filters)
        filters.addWidget(self.filter_button)
        side_papers.addLayout(filters)
        self.filter_summary = label("", muted=True, wrap=True)
        self.filter_summary.hide()
        side_papers.addWidget(self.filter_summary)
        self.paper_list = QListWidget()
        self.paper_list.setAccessibleName("Research papers")
        self.paper_list.setItemDelegate(PaperDelegate(self))
        self.paper_list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.paper_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.paper_list.setMouseTracking(True)
        self.paper_list.setUniformItemSizes(False)
        self.paper_list.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.paper_list.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.paper_list.currentItemChanged.connect(self.select_item)
        self.paper_list.itemActivated.connect(lambda _item: self.read_paper())
        side_papers.addWidget(self.paper_list, 1)
        self.shelf_list = QListWidget()
        self.shelf_list.setItemDelegate(ShelfDelegate(self))
        self.shelf_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.shelf_list.setAccessibleName(
            "Seed and Survey papers. Select a paper to find it on the map."
        )
        self.shelf_list.setWordWrap(True)
        self.shelf_list.hide()
        side_papers.addWidget(self.shelf_list, 1)
        for papers in (self.paper_list, self.shelf_list):
            papers.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            papers.customContextMenuRequested.connect(
                lambda pos, papers=papers: self.shelf_menu(papers, pos)
            )
        self.list_message = label("", muted=True, wrap=True)
        self.list_message.hide()
        side_papers.addWidget(self.list_message)
        self.notes_page = QWidget()
        side_notes = QVBoxLayout(self.notes_page)
        side_notes.setContentsMargins(0, 0, 0, 0)
        side_notes.setSpacing(12)
        self.notes_search = QLineEdit(objectName="notesSearch")
        self.notes_search.setPlaceholderText("Find a note…")
        self.notes_search.setAccessibleName("Search notes in this library")
        self.notes_search.setClearButtonEnabled(True)
        self.notes_search.textChanged.connect(self.populate_notes)
        side_notes.addWidget(self.notes_search)
        notes_head = QHBoxLayout()
        self.notes_count = label("PAGES", "sectionLabel", muted=True)
        notes_head.addWidget(self.notes_count, 1)
        self.new_note_button = QPushButton("New page", objectName="quietButton")
        self.new_note_button.setAccessibleName("Add a note page to this library")
        self.new_note_button.clicked.connect(self.new_note)
        notes_head.addWidget(self.new_note_button)
        side_notes.addLayout(notes_head)
        self.notes_list = QListWidget()
        self.notes_list.setAccessibleName("Notes in this library")
        self.notes_list.setItemDelegate(NoteDelegate(self))
        self.notes_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.notes_list.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.notes_list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.notes_list.customContextMenuRequested.connect(self.notes_menu)
        self.notes_list.itemClicked.connect(self.open_note_item)
        self.notes_list.itemActivated.connect(self.open_note_item)
        self.notes_list.itemDoubleClicked.connect(lambda item: self.open_note_item(item, True))
        side_notes.addWidget(self.notes_list, 1)
        self.notes_message = label("", muted=True, wrap=True)
        side_notes.addWidget(self.notes_message)
        self.notes_page.hide()
        side.addWidget(self.notes_page, 1)
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.hide()
        side.addWidget(self.progress)
        self.library_status = label("", muted=True, wrap=True)
        self.library_status.hide()
        refresh_row = QHBoxLayout()
        self.refresh_button = QToolButton(objectName="iconButton")
        self.refresh_button.setFixedSize(32, 32)
        self.refresh_button.setIconSize(QSize(18, 18))
        self.refresh_button.setAccessibleName("Refresh library")
        self.refresh_button.setToolTip("Refresh library")
        self.refresh_button.clicked.connect(self.start_index)
        refresh_row.addWidget(self.refresh_button)
        self.cancel_button = QPushButton("Cancel")
        self.cancel_button.clicked.connect(self.cancel_index)
        self.cancel_button.hide()
        refresh_row.addWidget(self.cancel_button)
        refresh_row.addStretch()
        self.sidebar_settings = QToolButton(objectName="iconButton")
        self.sidebar_settings.setAccessibleName("Settings")
        self.sidebar_settings.setToolTip("Settings")
        self.sidebar_settings.clicked.connect(self.open_settings)
        refresh_row.addWidget(self.sidebar_settings)
        side.addLayout(refresh_row)
        self.splitter.addWidget(self.sidebar)
        main = QWidget(objectName="main")
        main_layout = QVBoxLayout(main)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)
        bar = QFrame(objectName="topbar")
        row = QHBoxLayout(bar)
        bar.setFixedHeight(58)
        row.setContentsMargins(22, 8, 22, 8)
        row.setSpacing(10)
        self.toggle_button = QToolButton(objectName="iconButton")
        self.toggle_button.setToolTip("Toggle sidebar")
        self.toggle_button.setAccessibleName("Toggle library sidebar")
        self.toggle_button.clicked.connect(self.toggle_sidebar)
        row.addWidget(self.toggle_button)
        self.breadcrumb = label("Library", muted=True)
        row.addWidget(self.breadcrumb, 1)
        self.bookmark_button = QToolButton(objectName="iconButton")
        self.bookmark_button.setCheckable(True)
        self.bookmark_button.setToolTip("Bookmark this paper")
        self.bookmark_button.setAccessibleName("Bookmark this paper")
        self.bookmark_button.clicked.connect(self.toggle_bookmark)
        self.bookmark_button.setEnabled(False)
        row.addWidget(self.bookmark_button)
        self.tag_button = QToolButton(objectName="iconButton")
        self.tag_button.setToolTip("Edit paper tags")
        self.tag_button.setAccessibleName("Edit paper tags")
        self.tag_button.setEnabled(False)
        self.tag_button.clicked.connect(self.show_paper_tags)
        row.addWidget(self.tag_button)
        self.tag_popup = TagPicker(self)
        self.tag_popup.changed.connect(self.assign_tags)
        self.tag_popup.create_requested.connect(self.create_paper_tag)
        self.tag_popup.manage_requested.connect(lambda: self.open_settings(page="tags"))
        self.tag_popup_path = ""
        self.chat_button = QPushButton("Ask Anything", objectName="quietButton")
        self.chat_button.setCheckable(True)
        self.chat_button.setAccessibleName("Toggle Ask Anything sidebar")
        self.chat_button.toggled.connect(self.toggle_chat)
        row.addWidget(self.chat_button)
        main_layout.addWidget(bar)
        self.reading_splitter = QSplitter(Qt.Orientation.Horizontal)
        self.reading_splitter.setChildrenCollapsible(False)
        self.reading_splitter.setHandleWidth(1)
        self.notes_splitter = QSplitter(Qt.Orientation.Horizontal, objectName="notesSplitter")
        self.notes_splitter.setChildrenCollapsible(False)
        self.notes_splitter.setHandleWidth(6)
        self.reading_splitter.addWidget(self.notes_splitter)
        main_layout.addWidget(self.reading_splitter, 1)
        self.mode_pages = QStackedWidget()
        self.notes_splitter.addWidget(self.mode_pages)
        self.note_pane = NotePane(self.library)
        self.note_pane.link_target = self.current_page_link
        self.note_pane.placement_requested.connect(self.place_note)
        self.note_pane.close_requested.connect(self.close_note)
        self.note_pane.link_activated.connect(self.open_note_link)
        self.note_pane.saver.saved.connect(self.note_saved)
        self.note_pane.hide()
        self.notes_splitter.addWidget(self.note_pane)
        self.notes_splitter.setStretchFactor(0, 1)
        self.document_workspace = QWidget()
        document_layout = QVBoxLayout(self.document_workspace)
        document_layout.setContentsMargins(0, 0, 0, 0)
        document_layout.setSpacing(0)
        self.mode_pages.addWidget(self.document_workspace)
        self.stack = QStackedWidget()
        document_layout.addWidget(self.stack, 1)
        self.empty = QWidget()
        empty_layout = QVBoxLayout(self.empty)
        empty_layout.setContentsMargins(60, 60, 60, 50)
        empty_layout.setSpacing(22)
        empty_layout.addStretch()
        self.empty_title = label("Add papers", "emptyTitle", wrap=True)
        empty_layout.addWidget(self.empty_title)
        self.empty_message = label(
            "Choose a folder to index your PDFs.",
            muted=True,
            wrap=True,
        )
        empty_layout.addWidget(self.empty_message)
        self.empty_choose = QPushButton("Choose your papers folder", objectName="primary")
        self.empty_choose.clicked.connect(self.choose_folder)
        empty_layout.addWidget(self.empty_choose, alignment=Qt.AlignmentFlag.AlignLeft)
        empty_layout.addStretch(2)
        self.stack.addWidget(self.empty)
        self.overview = QScrollArea()
        self.overview.setWidgetResizable(True)
        outer = QWidget()
        outer_layout = QVBoxLayout(outer)
        outer_layout.setContentsMargins(32, 30, 32, 30)
        self.sheet = QWidget(objectName="readingSheet")
        self.sheet.setMaximumWidth(900)
        self.sheet.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.sheet_layout = QVBoxLayout(self.sheet)
        self.sheet_layout.setContentsMargins(28, 22, 28, 30)
        self.sheet_layout.setSpacing(18)
        self.title_label = label("", "title", wrap=True)
        self.title_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.sheet_layout.addWidget(self.title_label)
        self.authors_label = label("", muted=True, wrap=True)
        self.authors_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.sheet_layout.addWidget(self.authors_label)
        self.tag_row = QWidget()
        self.tag_layout = FlowLayout(self.tag_row)
        self.sheet_layout.addWidget(self.tag_row)
        chips = QHBoxLayout()
        chips.setSpacing(8)
        self.pages_chip = label("", "chip")
        self.size_chip = label("", "chip")
        self.type_chip = label("LOCAL PDF", "chip")
        for chip in (self.pages_chip, self.size_chip, self.type_chip):
            chips.addWidget(chip)
        chips.addStretch()
        self.sheet_layout.addLayout(chips)
        self.abstract_card = QFrame(objectName="abstractCard")
        self.abstract_layout = QVBoxLayout(self.abstract_card)
        self.abstract_layout.setContentsMargins(0, 24, 0, 0)
        self.abstract_layout.setSpacing(16)
        self.abstract_layout.addWidget(label("ABSTRACT", "sectionLabel"))
        self.abstract_label = ReadingText()
        self.abstract_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.abstract_label.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.abstract_label.customContextMenuRequested.connect(self.abstract_menu)
        self.abstract_layout.addWidget(self.abstract_label)
        self.extraction_note = label("", muted=True, wrap=True)
        self.abstract_layout.addWidget(self.extraction_note)
        self.sheet_layout.addWidget(self.abstract_card)
        actions = QHBoxLayout()
        actions.setContentsMargins(0, 8, 0, 0)
        self.read_button = QPushButton("Read paper", objectName="primary")
        self.read_button.clicked.connect(self.read_paper)
        actions.addWidget(self.read_button)
        self.shelf_button = QPushButton(objectName="quietButton")
        self.shelf_button.clicked.connect(self.toggle_shelf)
        actions.addWidget(self.shelf_button)
        self.reading_hint = label("", muted=True)
        actions.addWidget(self.reading_hint)
        actions.addStretch()
        self.sheet_layout.addLayout(actions)
        self.file_label = label("", muted=True, wrap=True)
        self.file_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.sheet_layout.addWidget(self.file_label)
        outer_layout.addWidget(self.sheet, alignment=Qt.AlignmentFlag.AlignHCenter)
        outer_layout.addStretch()
        self.overview.setWidget(outer)
        self.overview.viewport().installEventFilter(self)
        self.stack.addWidget(self.overview)
        self.reader = Reader(recovery_directory=self.library.path.parent / "annotation-drafts")
        self.reader.back.connect(self.show_abstract)
        self.reader.page_changed.connect(self.save_page)
        self.reader.quote_selected.connect(self.add_to_chat)
        self.stack.addWidget(self.reader)
        self.chat = ChatPanel(self.chat_store, self.settings, self.paper_password)
        self.chat.settings_requested.connect(lambda: self.open_settings(page="connections"))
        self.chat.close_requested.connect(lambda: self.chat_button.setChecked(False))
        self.chat.page_requested.connect(self.open_citation)
        self.chat.source_requested.connect(self.open_source_citation)
        self.chat.idle.connect(self.chat_idle)
        self.reader.opened.connect(self.reader_opened)
        self.reader.annotations_saved.connect(self.pdf_annotations_saved)
        self.chat.text_preparation.updated.connect(self.text_progress)
        self.chat.text_preparation.idle.connect(self.chat_idle)
        self.reading_splitter.addWidget(self.chat)
        self.reading_splitter.setStretchFactor(0, 1)
        self.reading_splitter.setSizes([650, 360])
        self.chat.hide()
        self.explore = ExplorePanel(self.library, self)
        self.explore.reading_requested.connect(self.preview_reference)
        self.explore.library_changed.connect(self.import_finished)
        self.explore.shelf_requested.connect(self.set_shelf)
        self.explore.metadata_changed.connect(self.metadata_updated)
        self.explore.idle.connect(self.chat_idle)
        self.explore.busy_changed.connect(self.explore_busy)
        self.explore.graph_changed.connect(self.update_seed_warnings)
        self.mode_pages.addWidget(self.explore)
        self.splitter.addWidget(main)
        self.splitter.setStretchFactor(1, 1)
        self.splitter.setSizes([285, 895])
        self.statusBar().clearMessage()

    def set_workspace(self, mode):
        if mode not in {"reading", "explore"}:
            return
        if mode != self.workspace_mode:
            self.reveal_document()
        self.workspace_mode = mode
        exploring = mode == "explore"
        self.mode_pages.setCurrentWidget(self.explore if exploring else self.document_workspace)
        self.chat.setVisible(not exploring and self.chat_button.isChecked())
        self.mode_button.setText("Explore" if exploring else "Reading")
        self.mode_button.setIcon(
            icon("tree" if exploring else "book", self.theme.sidebar_ink or self.theme.accent)
        )
        self.reading_action.setChecked(not exploring)
        self.explore_action.setChecked(exploring)
        for widget in (
            self.paper_list,
            self.search,
            self.sort,
            self.filter_button,
            self.tag_button,
            self.bookmark_button,
            self.chat_button,
        ):
            widget.setVisible(not exploring)
        self.shelf_list.setVisible(exploring)
        self.filter_summary.setVisible(not exploring and bool(self.filter_summary.text()))
        if exploring:
            self.filter_popup.hide()
        self.list_message.setVisible(not exploring and not self.paper_list.count())
        self.breadcrumb.setText(
            "Library / Explore"
            if exploring
            else "Library / Reading"
            if self.stack.currentWidget() is self.reader
            else "Library / Paper overview"
            if self.current
            else "Library"
        )
        if exploring and not self.explore.property("shown"):
            self.explore.setProperty("shown", True)
            QTimer.singleShot(0, self.explore, self.explore.view.update_links)

    def populate_shelves(self):
        self.shelf_list.clear()
        if not self.all_papers:
            return
        for header, papers in shelf_groups(self.all_papers):
            self.shelf_list.addItem(header)
            for paper in papers:
                item = QListWidgetItem(paper.title)
                item.setData(Qt.ItemDataRole.UserRole, paper.path)
                item.setData(Qt.ItemDataRole.UserRole + 1, paper)
                self.shelf_list.addItem(item)
        self.update_seed_warnings(self.explore.graph)

    def shelf_menu(self, papers, pos):
        item = papers.itemAt(pos)
        paper = item and item.data(Qt.ItemDataRole.UserRole + 1)
        if not paper:
            return
        menu = QMenu(papers)
        move = menu.addAction("Move to Survey" if paper.seed else "Move to Seed")
        remove = (
            menu.addAction("Remove from library")
            if paper.status == "missing" and not Path(paper.path).is_file()
            else None
        )
        chosen = menu.exec(papers.viewport().mapToGlobal(pos))
        if chosen is move:
            self.set_shelf(paper.path, not paper.seed)
        elif chosen and chosen is remove:
            self.remove_missing(paper.path)

    def set_shelf(self, path, seed):
        if self.explore.job:
            self.statusBar().showMessage("Finish or cancel Explore before moving papers.", 6000)
            return
        self.library.set_seed(self.root, path, seed)
        self.reload_library()
        self.update_overview()
        self.explore.set_seeds({p.path for p in self.all_papers if p.seed})
        title = next((p.title for p in self.all_papers if p.path == path), Path(path).name)
        self.statusBar().showMessage(f"Moved to {'Seed' if seed else 'Survey'}: {title}", 8000)

    def update_seed_warnings(self, graph):
        unresolved = {
            path: paper
            for paper in graph.nodes.values()
            if paper.needs_doi
            for path in paper.local_paths
        }
        for i in range(self.shelf_list.count()):
            item = self.shelf_list.item(i)
            path = item.data(Qt.ItemDataRole.UserRole)
            if path is None:
                continue
            paper = unresolved.get(path)
            item.setData(Qt.ItemDataRole.UserRole + 2, paper is not None)
            item.setToolTip(
                (paper.detail + "\nSelect this paper to link its DOI.\n" if paper else "") + path
            )
            item.setData(
                Qt.ItemDataRole.AccessibleTextRole,
                item.text() + (". DOI lookup needs help. " + paper.detail if paper else ""),
            )
        self.shelf_list.viewport().update()

    def explore_busy(self, busy):
        self.shelf_list.setEnabled(not busy and self.worker is None)
        self.folder_button.setEnabled(not busy and self.worker is None)
        self.open_action.setEnabled(not busy and self.worker is None)
        for control in (self.refresh_button, self.refresh_action, self.rebuild_action):
            control.setEnabled(not busy and self.worker is None)

    def import_finished(self, path):
        # Preserve the Reading selection and chat while the new PDF appears in the library.
        self.reload_library()
        self.explore.select_paper("local:" + path)
        shelf = "Seed" if path in self.explore.seeds else "Survey"
        self.statusBar().showMessage(f"Added to {shelf}: {Path(path).name}", 8000)

    def preview_reference(self, path):
        paper = self.library.get(path)
        missing = paper is not None and paper.status == "missing"
        if paper is None or not (missing or Path(path).is_file()):
            self.statusBar().showMessage("This local PDF is unavailable. Refresh the folder.", 6000)
            return
        self.set_workspace("reading")
        self.search.clear()
        self.filter_popup.clear()
        self.populate(preferred=path)
        if self.current and self.current.path == path and Path(path).is_file():
            self.read_paper()

    def update_sheet_width(self):
        available = max(240, self.overview.viewport().width() - 64)
        self.sheet.setFixedWidth(min(720 if self.theme.name == "Still" else 900, available))

    def eventFilter(self, watched, event):
        if watched is self.overview.viewport() and event.type() == QEvent.Type.Resize:
            self.update_sheet_width()
        return super().eventFilter(watched, event)

    def toggle_chat(self, visible):
        if visible and self.workspace_mode == "explore":
            self.set_workspace("reading")
        self.chat.setVisible(visible)
        self.settings.setValue("chat/visible", visible)
        if visible:
            if self.width() < 1150:
                self.resize(1250, self.height())
            self.chat.composer.setFocus()

    def statusBar(self):
        return self.status_strip

    def open_settings(self, checked=False, page="appearance"):
        if self.settings_page is None:
            self.settings_page = ConnectionSettings(self.chat_store, self, page=page)
            self.settings_page.changed.connect(self.chat.refresh_connections)
            self.settings_page.tags_changed.connect(self.tags_changed)
            self.settings_page.finished.connect(self.settings_finished)
            self.workspace_pages.addWidget(self.settings_page)
        self.settings_page.show_page(page)
        self.settings_page.refresh_theme()
        self.workspace_pages.setCurrentWidget(self.settings_page)
        self.settings_page.back_button.setFocus()

    def settings_finished(self, _result):
        self.workspace_pages.setCurrentWidget(self.splitter)
        if self.closing:
            self.close()

    def paper_password(self, path):
        return self.reader.document.password() if self.reader.path == path else ""

    def pdf_annotations_saved(self, path):
        try:
            stamp = Path(path).stat()
            with self.library.connect() as db:
                db.execute("DELETE FROM paper_text WHERE path=?", (path,))
                db.execute(
                    "UPDATE papers SET size=?, mtime_ns=? WHERE path=?",
                    (stamp.st_size, stamp.st_mtime_ns, path),
                )
            if self.current and self.current.path == path:
                self.current = self.library.get(path) or self.current
                self.update_overview()
        except (OSError, sqlite3.Error) as error:
            self.statusBar().showMessage(f"PDF saved. Library refresh failed: {error}")

    def reader_opened(self):
        task = self.chat.prepare_text()
        if task:
            self.text_progress(task.path, task.message)

    def text_progress(self, path, message):
        if self.reader.path == path:
            self.reader.ocr_status.setText(message)
            self.reader.ocr_status.setVisible(bool(message))

    def queue_enrichment(self, papers):
        if self.closing:
            return
        active = set(self.enrichment_worker.paths) if self.enrichment_worker else set()
        for paper in papers:
            try:
                if (
                    paper.path not in active
                    and needs_enrichment(paper)
                    and self.library.metadata_due(paper.path, metadata_stamp(paper.path))
                ):
                    self.enrichment_pending[paper.path] = None
            except OSError:
                continue
        self.start_enrichment()

    def start_enrichment(self):
        if self.worker or self.enrichment_worker or self.closing or not self.enrichment_pending:
            return
        paths = list(self.enrichment_pending)
        self.enrichment_pending.clear()
        job = self.enrichment_worker = EnrichmentWorker(self.library, paths)
        job.signals.progress.connect(self.enrichment_progress)
        job.signals.updated.connect(self.metadata_updated)
        job.signals.finished.connect(self.enrichment_finished)
        self.pool.start(job)

    def enrichment_progress(self, path, message):
        self.enrichment_messages[path] = message
        if self.current and self.current.path == path:
            self.update_overview()

    def metadata_updated(self, path):
        self.enrichment_messages.pop(path, None)
        if not self.closing:
            self.reload_library()
            if self.chat.paper and self.chat.paper.path == path:
                self.chat.paper = self.library.get(path)
                self.chat.paper_label.setText(self.chat.paper.title)

    def enrichment_finished(self):
        self.enrichment_worker = None
        self.enrichment_messages.clear()
        if self.closing:
            self.close()
        else:
            self.update_overview()
            self.start_enrichment()

    def cancel_enrichment(self):
        self.enrichment_pending.clear()
        if self.enrichment_worker:
            self.enrichment_worker.cancelled.set()

    def add_to_chat(self, text, page=0):
        self.chat_button.setChecked(True)
        self.chat.attach_quote(text, page)

    def abstract_menu(self, position):
        menu = self.abstract_label.createStandardContextMenu()
        menu.addSeparator()
        action = menu.addAction("Add to chat")
        selection = self.abstract_label.textCursor().selectedText().replace("\u2029", "\n")
        action.setEnabled(bool(selection))
        action.triggered.connect(lambda: self.add_to_chat(selection))
        menu.exec(self.abstract_label.mapToGlobal(position))
        menu.deleteLater()

    def open_citation(self, page):
        if self.current:
            if self.reader.path != self.current.path:
                self.read_paper()
            else:
                self.stack.setCurrentWidget(self.reader)
            self.reader.jump(page)

    def open_source_citation(self, path, page):
        paper = self.library.get(path)
        if not paper or not Path(path).is_file():
            self.statusBar().showMessage("This source is unavailable. Refresh the library.")
            return
        item = QListWidgetItem(paper.title)
        item.setData(Qt.ItemDataRole.UserRole, paper)
        if not self.select_item(item, preserve_chat=True):
            return
        # Keep the library selection in sync without replacing this conversation.
        self.paper_list.blockSignals(True)
        self.paper_list.setCurrentRow(self.paper_row(path))
        self.paper_list.blockSignals(False)
        self.read_paper()
        self.reader.jump(page)

    def chat_idle(self):
        if self.closing:
            self.close()

    def build_menu(self):
        settings_action = QAction("Settings…", self)
        settings_action.setShortcut(QKeySequence("Ctrl+,"))
        settings_action.triggered.connect(self.open_settings)
        self.addAction(settings_action)
        chat_action = QAction("Toggle chat", self)
        chat_action.setShortcut(QKeySequence("Ctrl+Shift+A"))
        chat_action.triggered.connect(self.chat_button.toggle)
        self.addAction(chat_action)
        self.app_menu = QMenu(self)
        self.title_bar.menu_button.setMenu(self.app_menu)
        self.title_bar.menu_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        menu = self.app_menu.addMenu("&File")
        self.open_action = QAction("Choose &folder…", self)
        self.open_action.setShortcut(QKeySequence.StandardKey.Open)
        self.open_action.triggered.connect(self.choose_folder)
        menu.addAction(self.open_action)
        self.refresh_action = QAction("&Refresh library", self)
        self.refresh_action.setShortcut(QKeySequence("Ctrl+R"))
        self.refresh_action.triggered.connect(self.start_index)
        menu.addAction(self.refresh_action)
        self.rebuild_action = QAction("Re-extract all metadata", self)
        self.rebuild_action.triggered.connect(lambda: self.start_index(force=True))
        menu.addAction(self.rebuild_action)
        menu.addSeparator()
        settings_action.setMenuRole(QAction.MenuRole.PreferencesRole)
        menu.addAction(settings_action)
        menu.addSeparator()
        quit_action = QAction("&Quit", self)
        quit_action.setShortcut(QKeySequence.StandardKey.Quit)
        quit_action.triggered.connect(self.close)
        menu.addAction(quit_action)
        view = self.app_menu.addMenu("&View")
        self.sidebar_action = QAction("Library &sidebar", self, checkable=True)
        self.sidebar_action.setChecked(True)
        self.sidebar_action.setShortcut(QKeySequence("Ctrl+B"))
        self.sidebar_action.triggered.connect(self.toggle_sidebar)
        view.addAction(self.sidebar_action)
        view.addAction(chat_action)
        view.addSeparator()
        view.addAction(self.reading_action)
        view.addAction(self.explore_action)
        search = QAction("&Find", self)
        search.setShortcut(QKeySequence.StandardKey.Find)
        search.triggered.connect(self.focus_search)
        view.addAction(search)
        abstract = QAction("Back to &abstract", self)
        abstract.setShortcut(QKeySequence("Escape"))
        abstract.triggered.connect(self.show_abstract)
        view.addAction(abstract)
        help_menu = self.app_menu.addMenu("&Help")
        about = QAction("About Papercraft", self)
        about.triggered.connect(
            lambda: QMessageBox.about(
                self,
                "About Papercraft",
                f"Papercraft {__version__}\n\nA native PDF library.\n"
                "Built with Qt Widgets, Qt PDF, and pypdf.\n"
                "Local reading with optional AWS Bedrock chat.\n"
                "Chat sends selected context to your configured model.\n\n"
                "Missing library details use local OCR and shared Crossref, DataCite, "
                "and OpenAlex lookups.\n"
                "Third-party license notices are included with the distribution.",
            )
        )
        help_menu.addAction(about)
        for group in (menu, view, help_menu):
            self.addActions(group.actions())

    def set_theme(self, name: str):
        if name not in THEMES:
            return
        self.theme = THEMES[name]
        self.doi_warning_icon = icon("warning", "#543900")
        apply_theme(QApplication.instance(), self.theme, self)
        self.settings.setValue("theme", name)
        self.setWindowIcon(icon("book", self.theme.accent))
        self.title_bar.set_theme(self.theme)
        self.sidebar_settings.setIcon(
            icon("settings", self.theme.sidebar_muted or self.theme.muted)
        )
        self.chat_button.setIcon(icon("chat", self.theme.accent))
        self.brand_icon.setPixmap(
            icon("book", self.theme.sidebar_ink or self.theme.accent).pixmap(22, 22)
        )
        if not hasattr(self, "search_icon"):
            self.search_icon = self.search.addAction(
                icon("search", self.theme.muted), QLineEdit.ActionPosition.LeadingPosition
            )
        self.search_icon.setIcon(icon("search", self.theme.sidebar_muted or self.theme.muted))
        if not hasattr(self, "notes_search_icon"):
            self.notes_search_icon = self.notes_search.addAction(
                icon("search", self.theme.muted), QLineEdit.ActionPosition.LeadingPosition
            )
        self.notes_search_icon.setIcon(icon("search", self.theme.sidebar_muted or self.theme.muted))
        self.toggle_button.setIcon(icon("panel", self.theme.muted))
        self.bookmark_button.setIcon(icon("bookmark", self.theme.accent))
        self.tag_button.setIcon(icon("tag", self.theme.muted))
        self.read_button.setIcon(icon("book", "#ffffff"))
        side_color = self.theme.sidebar_ink or self.theme.accent
        self.folder_button.setIcon(icon("folder", side_color))
        self.new_note_button.setIcon(icon("plus", side_color))
        self.note_pane.set_theme(self.theme)
        self.notes_list.viewport().update()
        self.filter_button.theme = self.theme
        self.filter_button.setIcon(icon("filter", side_color))
        self.filter_button.update()
        self.update_tag_row()
        self.refresh_button.setIcon(icon("refresh", side_color))
        self.abstract_layout.setContentsMargins(
            20 if name in {"Margin", "Prism"} else 0,
            24,
            20 if name == "Prism" else 0,
            20 if name == "Prism" else 0,
        )
        self.sheet_layout.setSpacing(24 if name == "Still" else 18)
        self.paper_list.viewport().update()
        self.shelf_list.viewport().update()
        self.chat.set_theme(self.theme)
        self.reader.set_theme(self.theme)
        self.explore.set_theme(self.theme)
        self.mode_button.setIcon(
            icon(
                "tree" if self.workspace_mode == "explore" else "book",
                self.theme.sidebar_ink or self.theme.accent,
            )
        )
        self.update_sheet_width()
        if self.settings_page is not None:
            self.settings_page.refresh_theme()

    def toggle_sidebar(self):
        visible = not self.sidebar.isVisibleTo(self)
        self.sidebar.setVisible(visible)
        self.sidebar_action.setChecked(visible)
        self.settings.setValue("sidebar", visible)

    def focus_search(self):
        if self.workspace_mode == "explore":
            self.explore.search.setFocus()
            self.explore.search.selectAll()
            return
        if self.stack.currentWidget() is self.reader:
            self.reader.focus_search()
        else:
            if not self.sidebar.isVisibleTo(self):
                self.toggle_sidebar()
            search = self.notes_search if self.sidebar_tabs.checkedId() == 1 else self.search
            search.setFocus()
            search.selectAll()

    def choose_folder(self):
        if self.worker:
            return
        folder = QFileDialog.getExistingDirectory(
            self, "Choose your research papers folder", self.root or str(Path.home())
        )
        if folder:
            self.set_folder(Path(folder))

    def set_folder(self, folder: Path):
        if self.explore.job:
            self.statusBar().showMessage("Finish or cancel Explore before changing folders.", 6000)
            return
        if self.worker:
            self.statusBar().showMessage("Finish or cancel indexing before changing folders.", 6000)
            return
        if not folder.is_dir():
            QMessageBox.warning(self, "Folder unavailable", f"Cannot open folder:\n{folder}")
            return
        self.note_pane.flush()
        if not self.reader.close_document():
            return
        self.cancel_enrichment()
        self.current = None
        self.root = str(folder.resolve())
        self.settings.setValue("folder", self.root)
        self.folder_button.setText(folder.name or self.root)
        self.folder_button.setToolTip(self.root)
        self.search.clear()
        self.notes_search.clear()
        self.filter_popup.clear()
        self.reload_library()
        self.start_index()

    def start_index(self, checked=False, *, force=False):
        if self.worker or self.explore.job or not self.root:
            return
        if not Path(self.root).is_dir():
            self.statusBar().showMessage(
                "Library folder unavailable. Reconnect it or choose a folder."
            )
            self.library_status.setText("Folder unavailable · showing cached library")
            return
        self.cancel_enrichment()
        self.worker = IndexWorker(self.library, Path(self.root), force=force)
        self.worker.signals.progress.connect(self.index_progress)
        self.worker.signals.finished.connect(self.index_finished)
        self.worker.signals.failed.connect(self.index_failed)
        self.set_indexing(True)
        self.statusBar().showMessage("Looking for PDFs in your folder…")
        self.pool.start(self.worker)

    def set_indexing(self, active: bool):
        self.explore.set_indexing(active)
        self.shelf_list.setEnabled(not active)
        for control in (
            self.folder_button,
            self.empty_choose,
            self.open_action,
            self.refresh_action,
            self.rebuild_action,
            self.refresh_button,
        ):
            control.setEnabled(not active)
        self.cancel_button.setVisible(active)
        self.cancel_button.setEnabled(active)
        self.progress.setVisible(active)
        if active:
            self.progress.setRange(0, 0)
            self.library_status.setText("Discovering PDFs…")

    def index_progress(self, done: int, total: int, name: str):
        self.progress.setRange(0, total)
        self.progress.setValue(done)
        self.library_status.setText(f"Indexing {done} of {total} papers")
        self.statusBar().showMessage(f"Indexing: {name}")

    def cancel_index(self):
        if self.worker:
            self.worker.cancel.set()
            self.cancel_button.setEnabled(False)
            self.statusBar().showMessage("Stopping after the current PDF…")

    def index_finished(self, result: IndexResult):
        self.worker = None
        self.set_indexing(False)
        self.reload_library()
        message = (
            "Indexing cancelled. Completed papers are available."
            if result.cancelled
            else f"{result.total} PDFs indexed · {result.updated} updated"
            + (f" · {result.errors} need attention" if result.errors else "")
        )
        self.statusBar().showMessage(message)
        if self.closing:
            self.close()
        elif not result.cancelled:
            self.queue_enrichment(self.all_papers)

    def index_failed(self, message: str):
        self.worker = None
        self.set_indexing(False)
        self.reload_library()
        self.statusBar().showMessage(f"Indexing stopped: {message}")
        if self.closing:
            self.close()
        else:
            QMessageBox.warning(self, "Could not finish indexing", message)

    def reload_library(self, preferred=""):
        self.all_papers = self.library.papers(self.root) if self.root else []
        self.chat.set_library(self.root, self.all_papers)
        self.refresh_tag_catalog()
        path = preferred or (self.current.path if self.current else "")
        if self.current and not any(p.path == self.current.path for p in self.all_papers):
            if not self.reader.close_document():
                return
            self.current = None
        self.load_notes()
        self.populate(preferred=path)
        self.explore.set_library(self.root, self.all_papers)
        self.populate_shelves()
        if self.workspace_mode == "explore":
            self.set_workspace("explore")
        self.library_status.setText(f"{len(self.all_papers)} PDFs")
        if self.current is None:
            self.update_empty()

    def populate(self, *_args, preferred=""):
        if self._populating:
            return
        self._populating = True
        path = preferred or (self.current.path if self.current else "")
        query = self.search.text().strip().casefold()
        rows = [
            p
            for p in self.all_papers
            if (not self.only_saved.isChecked() or p.bookmarked)
            and (
                not self.filter_popup.selected
                or any(t.id in self.filter_popup.selected for t in p.tags)
            )
            and (
                not query
                or query
                in f"{p.title} {p.authors} {p.year} {p.abstract} {Path(p.path).name}".casefold()
            )
        ]
        rows.sort(
            key=(lambda p: -p.mtime_ns)
            if self.sort.currentIndex()
            else (lambda p: p.title.casefold())
        )
        self.paper_list.blockSignals(True)
        self.paper_list.clear()
        target = first = None
        for header, group in shelf_groups(rows) if rows else ():
            self.paper_list.addItem(header)
            for paper in group:
                item = QListWidgetItem(paper.title)
                item.setData(Qt.ItemDataRole.UserRole, paper)
                item.setData(Qt.ItemDataRole.UserRole + 1, paper)
                tag_names = ", ".join(t.name for t in paper.tags)
                item.setToolTip(
                    f"{paper.title}\n{paper.authors}\n{paper.path}\n{paper.detail}\n{tag_names}"
                )
                item.setData(
                    Qt.ItemDataRole.AccessibleTextRole,
                    f"{paper.title}. {'Seed' if paper.seed else 'Survey'} paper. "
                    f"Tags: {tag_names or 'None'}",
                )
                self.paper_list.addItem(item)
                first = first or item
                if paper.path == path:
                    target = item
        if target is None and self.current is None:
            target = first
        if target:
            self.paper_list.setCurrentItem(target)
        self.paper_list.blockSignals(False)
        self._populating = False
        active = len(self.filter_popup.selected) + int(self.only_saved.isChecked())
        self.filter_button.set_count(active)
        names = (["Saved only"] if self.only_saved.isChecked() else []) + [
            t.name for t in self.library.tags() if t.id in self.filter_popup.selected
        ]
        summary = " · ".join(names)
        self.filter_summary.setText(summary if len(summary) <= 100 else summary[:97] + "…")
        self.filter_summary.setToolTip(summary)
        self.filter_summary.setVisible(bool(active))
        self.filter_popup.results.setText(f"{len(rows)} of {len(self.all_papers)} papers match")
        self.list_message.setText(
            "No matching papers."
            if self.all_papers
            else "Choose a folder to begin."
            if not self.root
            else "No PDFs in this folder yet."
        )
        self.list_message.setVisible(not rows)
        if target:
            # Reindexing should update the overview without tearing down an open reader.
            paper = target.data(Qt.ItemDataRole.UserRole)
            if not self.current or self.current.path != paper.path:
                self.select_item(target)
            else:
                self.current = self.library.get(paper.path)
                self.update_overview()

    def find_pdf(self):
        paper = self.current
        if not paper or self.explore.job:
            return
        source, _ = QFileDialog.getOpenFileName(
            self, f"Choose the PDF for {paper.title}", self.root, "PDF documents (*.pdf)"
        )
        if not source:
            return
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            # ponytail: copies and indexes on the UI thread; use the pool if big PDFs stall it.
            added = import_paper(
                ReferencePaper(paper.path, paper.title, doi=paper.doi),
                Path(self.root),
                self.explore.store,
                Event(),
                source=Path(source),
                seed=self.is_seed(paper.path),
                target=Path(paper.path),
            )
        except (DiscoveryError, OSError) as error:
            QMessageBox.warning(self, "PDF not added", str(error))
            return
        finally:
            QApplication.restoreOverrideCursor()
        if added.path != paper.path:
            # The chosen PDF was already in the folder, so it replaces the entry without a PDF.
            self.library.detach(self.root, paper.path)
        self.reload_library(added.path)
        self.statusBar().showMessage(f"PDF added: {Path(added.path).name}", 8000)

    def remove_missing(self, path):
        self.library.detach(self.root, path)
        self.reload_library()
        self.explore.set_seeds({p.path for p in self.all_papers if p.seed})

    def toggle_shelf(self):
        if self.current:
            self.set_shelf(self.current.path, not self.is_seed(self.current.path))

    def is_seed(self, path):
        return any(p.seed for p in self.all_papers if p.path == path)

    def paper_row(self, path):
        for row in range(self.paper_list.count()):
            paper = self.paper_list.item(row).data(Qt.ItemDataRole.UserRole)
            if paper and paper.path == path:
                return row
        return -1

    def select_item(self, item, previous=None, preserve_chat=False):
        if not item or not item.data(Qt.ItemDataRole.UserRole):
            return False
        if not self.reader.close_document():
            row = self.paper_row(self.current.path) if self.current else -1
            if row >= 0:
                self.paper_list.blockSignals(True)
                self.paper_list.setCurrentRow(row)
                self.paper_list.blockSignals(False)
            return False
        paper = item.data(Qt.ItemDataRole.UserRole)
        self.current = self.library.get(paper.path) or paper
        self.chat.set_paper(self.current, preserve_conversation=preserve_chat)
        self.settings.setValue("lastPaper", paper.path)
        self.reveal_document()
        self.update_overview()
        self.show_abstract()
        self.overview.verticalScrollBar().setValue(0)
        if not self.worker:
            self.queue_enrichment([self.current])
        return True

    def update_overview(self):
        p = self.current
        if not p:
            return
        self.title_label.setText(p.title)
        self.authors_label.setText(
            " · ".join(filter(None, [p.authors, p.year])) or "Authors unavailable"
        )
        self.pages_chip.setText(
            f"{p.pages} {'page' if p.pages == 1 else 'pages'}"
            if p.pages
            else "Page count unavailable"
        )
        missing = p.status == "missing" and not Path(p.path).is_file()
        self.size_chip.setText("No PDF yet" if missing else readable_size(p.size))
        self.type_chip.setVisible(not missing)
        self.abstract_label.setText(
            p.abstract
            or {
                "missing": "An abstract wasn’t found for this paper.",
                "locked": "This paper is password protected.",
                "scanned": "An abstract is not available for this scanned PDF.",
                "error": "This PDF could not be indexed.",
            }.get(p.status, "An abstract wasn’t found in this PDF.")
        )
        self.extraction_note.setText(self.enrichment_messages.get(p.path, p.detail))
        self.extraction_note.setVisible(bool(self.extraction_note.text()))
        self.file_label.setText(Path(p.path).name)
        self.file_label.setToolTip(p.path)
        self.bookmark_button.setEnabled(True)
        self.bookmark_button.setChecked(bool(p.bookmarked))
        self.tag_button.setEnabled(True)
        self.update_tag_row()
        self.read_button.setEnabled(missing or Path(p.path).is_file())
        self.read_button.setText(
            "Find PDF…" if missing else "Unlock & read" if p.status == "locked" else "Read paper"
        )
        seed = self.is_seed(p.path)
        self.shelf_button.setText("Move to Survey" if seed else "Move to Seed")
        self.shelf_button.setToolTip(
            "Seed paper · Explore maps its references and citations."
            if seed
            else "Survey paper · kept for your literature review. Explore doesn’t map it."
        )
        self.reading_hint.setText(f"Continue on page {p.page + 1}" if p.page else "")

    def update_empty(self):
        if not self.reader.close_document():
            return
        self.chat.set_paper(None)
        self.stack.setCurrentWidget(self.empty)
        self.bookmark_button.setEnabled(False)
        self.bookmark_button.setChecked(False)
        self.tag_button.setEnabled(False)
        self.tag_popup.close()
        self.update_tag_row()
        self.read_button.setEnabled(False)
        if self.all_papers:
            self.empty_title.setText("No matching papers.")
            self.empty_message.setText("Clear the search or paper filters to choose another paper.")
        elif self.root:
            self.empty_title.setText("No papers found")
            self.empty_message.setText(
                "No indexed PDFs yet. Add papers to this folder and refresh, "
                "or choose another folder. Subfolders are included."
            )
        self.breadcrumb.setText(
            "Library / Explore" if self.workspace_mode == "explore" else "Library"
        )

    def read_paper(self):
        if self.workspace_mode == "explore":
            self.set_workspace("reading")
        if not self.current:
            return
        if self.current.status == "missing" and not Path(self.current.path).is_file():
            self.find_pdf()
            return
        if not Path(self.current.path).is_file():
            QMessageBox.warning(
                self,
                "Paper unavailable",
                "This PDF has moved or is unavailable. Refresh your library.",
            )
            return
        self.reveal_document()
        self.current = self.library.get(self.current.path)
        self.stack.setCurrentWidget(self.reader)
        self.breadcrumb.setText("Library / Reading")
        self.reader.open(self.current.path, self.current.page)

    def show_abstract(self):
        if self.workspace_pages.currentWidget() is self.settings_page:
            self.settings_page.accept()
            return
        if self.workspace_mode == "explore":
            self.explore.search.clear()
            return
        if self.current:
            if self.stack.currentWidget() is self.reader and not self.reader.confirm_close():
                return
            self.stack.setCurrentWidget(self.overview)
            self.breadcrumb.setText("Library / Paper overview")
            self.current = self.library.get(self.current.path) or self.current
            self.update_overview()

    def toggle_bookmark(self, checked: bool):
        if self.current:
            self.library.set_reader_state(self.current.path, bookmarked=checked)
            self.current = self.library.get(self.current.path)
            self.reload_library()

    def refresh_tag_catalog(self):
        tags = self.library.tags()
        counts = {}
        for paper in self.all_papers:
            for tag in paper.tags:
                counts[tag.id] = counts.get(tag.id, 0) + 1
        self.filter_popup.set_tags(tags, self.filter_popup.selected, counts)

    def show_filters(self):
        self.refresh_tag_catalog()
        self.filter_button.set_count(
            len(self.filter_popup.selected) + int(self.only_saved.isChecked())
        )
        self.filter_popup.open_at(self.filter_button)

    def update_tag_row(self):
        if not hasattr(self, "tag_layout"):
            return
        while self.tag_layout.count():
            widget = self.tag_layout.takeAt(0).widget()
            widget.hide()
            widget.deleteLater()
        if not self.current:
            self.tag_row.hide()
            return
        self.tag_row.show()
        for tag in self.current.tags:
            chip = TagChip(tag, self.theme)
            chip.clicked.connect(self.show_paper_tags)
            self.tag_layout.addWidget(chip)
        button = QPushButton(
            "Edit tags" if self.current.tags else "Add tags", objectName="quietButton"
        )
        button.setIcon(icon("tag", self.theme.accent))
        button.clicked.connect(self.show_paper_tags)
        self.tag_layout.addWidget(button)

    def show_paper_tags(self):
        if not self.current:
            return
        self.tag_popup_path = self.current.path
        paper = self.library.get(self.tag_popup_path)
        self.tag_popup.search.clear()
        self.tag_popup.set_tags(self.library.tags(), {t.id for t in paper.tags})
        anchor = self.sender()
        self.tag_popup.open_at(anchor if isinstance(anchor, QWidget) else self.tag_button)

    def create_paper_tag(self, name):
        try:
            # Reuse a tag created since the picker opened, preserving its color.
            tag = next(
                (t for t in self.library.tags() if t.name.casefold() == name.casefold()), None
            )
            if tag is None:
                tag = self.library.save_tag(name, "#6292c9")
            selected = self.tag_popup.selected | {tag.id}
            self.library.set_paper_tags(self.tag_popup_path, selected)
        except (ValueError, sqlite3.Error) as error:
            self.tag_popup.status.setText(str(error))
            self.tag_popup.status.show()
            self.tag_popup.adjustSize()
            return
        self.tag_popup.search.clear()
        self.tag_popup.set_tags(self.library.tags(), selected)
        self.tags_changed(refresh_picker=False)
        self.tag_popup.search.setFocus()

    def assign_tags(self):
        try:
            self.library.set_paper_tags(self.tag_popup_path, self.tag_popup.selected)
        except (ValueError, sqlite3.Error) as error:
            self.tag_popup.close()
            QMessageBox.warning(self, "Could not update tags", str(error))
            return
        self.tags_changed(refresh_picker=False)

    def tags_changed(self, refresh_picker=True):
        if self.current:
            self.current = self.library.get(self.current.path)
        self.reload_library()
        # The open paper may be excluded by the active filters; keep its labels current.
        if self.current:
            self.update_overview()
        if refresh_picker and self.tag_popup.isVisible():
            paper = self.library.get(self.tag_popup_path)
            self.tag_popup.set_tags(
                self.library.tags(), {t.id for t in paper.tags} if paper else set()
            )

    def set_sidebar_tab(self, index):
        index = 1 if index == 1 else 0
        self.sidebar_tabs.button(index).setChecked(True)
        self.papers_page.setVisible(index == 0)
        self.notes_page.setVisible(index == 1)
        self.settings.setValue("sidebar/tab", index)

    def load_notes(self):
        """Show this library's notebook, adopting legacy per-paper notes into it once."""
        for paper in self.all_papers:
            if paper.notes.strip():
                self.library.adopt_paper_notes(
                    self.root, paper.path, paper.title, plain_to_markdown(paper.notes)
                )
        opened = self.note_pane.note
        if opened and opened.root != self.root:
            recent = max(self.library.notes(self.root), key=lambda n: n.updated, default=None)
            if recent:
                self.open_note(recent.id)
            else:
                self.close_note()
        self.populate_notes()

    def populate_notes(self, *_args):
        notes = self.library.notes(self.root) if self.root else []
        query = self.notes_search.text().strip().casefold()
        opened = self.note_pane.note.id if self.note_pane.note else None
        self.notes_list.clear()
        section, shown = None, 0
        for note in notes:
            if query and query not in f"{note.section} {note.title} {note.body}".casefold():
                continue
            if note.section != section:
                section = note.section
                header = QListWidgetItem(section)
                header.setData(Qt.ItemDataRole.UserRole, section)
                header.setFlags(Qt.ItemFlag.ItemIsEnabled)
                self.notes_list.addItem(header)
            item = QListWidgetItem(note.title)
            item.setData(Qt.ItemDataRole.UserRole, note)
            item.setData(Qt.ItemDataRole.AccessibleTextRole, f"{note.title}, in {note.section}")
            self.notes_list.addItem(item)
            if note.id == opened:
                self.notes_list.setCurrentItem(item)
            shown += 1
        self.notes_count.setText(f"PAGES   {len(notes):02d}")
        self.notes_message.setText(
            "No matching notes."
            if notes
            else "No notes yet. Pages you add here belong to this library."
            if self.root
            else "Choose a folder to keep notes."
        )
        self.notes_message.setVisible(not shown)
        self.new_note_button.setEnabled(bool(self.root))

    def open_note_item(self, item, expanded=None):
        note = item.data(Qt.ItemDataRole.UserRole)
        if isinstance(note, Note):
            self.open_note(note.id, expanded)

    def open_note(self, note_id, expanded=None):
        if not self.note_pane.note or self.note_pane.note.id != note_id:
            if not self.note_pane.saver.wait(note_id, timeout=3):
                # Opening the stored row now would show, and later save over, older content.
                self.statusBar().showMessage("This page is still saving. Try again shortly.", 6000)
                return
            note = self.library.note(note_id)
            if note is None:
                self.populate_notes()
                return
            self.note_pane.open(note)
        if expanded is None:
            expanded = self.notes_expanded and not self.note_pane.isHidden()
        self.place_note(expanded)
        for index in range(self.notes_list.count()):
            data = self.notes_list.item(index).data(Qt.ItemDataRole.UserRole)
            if isinstance(data, Note) and data.id == note_id:
                self.notes_list.setCurrentRow(index)

    def place_note(self, expanded):
        """Show the open note beside the document, or across the whole reading area."""
        if not self.note_pane.isHidden() and not self.notes_expanded:
            self.notes_sizes = self.notes_splitter.sizes()
        self.notes_expanded = expanded
        self.note_pane.set_placement(expanded)
        self.note_pane.show()
        self.mode_pages.setVisible(not expanded)
        if not expanded:
            self.notes_splitter.setSizes(self.notes_sizes)

    def reveal_document(self):
        if self.notes_expanded and not self.note_pane.isHidden():
            self.place_note(False)

    def close_note(self):
        if not self.note_pane.isHidden() and not self.notes_expanded:
            self.notes_sizes = self.notes_splitter.sizes()
        self.note_pane.release()
        self.note_pane.hide()
        self.notes_expanded = False
        self.mode_pages.show()
        self.notes_list.setCurrentItem(None)

    def note_saved(self, note_id, values, stamp):
        for index in range(self.notes_list.count()):
            item = self.notes_list.item(index)
            data = item.data(Qt.ItemDataRole.UserRole)
            if isinstance(data, Note) and data.id == note_id:
                note = replace(data, **values, updated=stamp)
                item.setData(Qt.ItemDataRole.UserRole, note)
                item.setText(note.title)

    def new_note(self):
        if not self.root:
            return
        self.note_pane.flush()
        section = self.note_pane.note.section if self.note_pane.note else "Notes"
        note = self.library.create_note(self.root, section, "Untitled page")
        self.notes_search.clear()
        self.populate_notes()
        self.open_note(note.id)
        self.note_pane.title.setFocus()
        self.note_pane.title.selectAll()

    def notes_menu(self, position):
        item = self.notes_list.itemAt(position)
        if not item:
            return
        data = item.data(Qt.ItemDataRole.UserRole)
        menu = QMenu(self)
        if isinstance(data, Note):
            menu.addAction("Open beside paper", lambda: self.open_note(data.id, False))
            menu.addAction("Open expanded", lambda: self.open_note(data.id, True))
            menu.addSeparator()
            menu.addAction("Move to section…", lambda: self.move_note(data))
            menu.addAction("Delete page…", lambda: self.delete_note(data))
        else:
            menu.addAction("Rename section…", lambda: self.rename_note_section(data))
        menu.exec(self.notes_list.viewport().mapToGlobal(position))
        menu.deleteLater()

    def move_note(self, note):
        self.note_pane.flush()
        sections = sorted({n.section for n in self.library.notes(self.root)}, key=str.casefold)
        name, ok = QInputDialog.getItem(
            self,
            "Move page",
            "Section (pick one or type a new name):",
            sections,
            sections.index(note.section) if note.section in sections else 0,
            True,
        )
        if ok and name.strip() and name.strip() != note.section:
            self.library.save_note(note.id, section=name.strip())
            self.note_pane.refresh()
            self.populate_notes()

    def rename_note_section(self, section):
        name, ok = QInputDialog.getText(self, "Rename section", "Section name:", text=section)
        if ok and name.strip() and name.strip() != section:
            self.note_pane.flush()
            self.library.rename_section(self.root, section, name.strip())
            self.note_pane.refresh()
            self.populate_notes()

    def delete_note(self, note):
        answer = QMessageBox.question(
            self, "Delete page", f"Delete “{note.title}”? Its text and drawings can’t be recovered."
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        if self.note_pane.note and self.note_pane.note.id == note.id:
            self.note_pane.discard()
            self.close_note()
        self.library.delete_note(note.id)
        self.populate_notes()

    def open_note_link(self, href):
        target = parse_page_link(href)
        if target:
            self.open_source_citation(*target)
        elif QUrl(href).scheme() in {"http", "https"}:
            QDesktopServices.openUrl(QUrl(href))

    def current_page_link(self):
        if not self.current or self.stack.currentWidget() is not self.reader:
            return None
        page = self.reader.page.value() - 1
        words = self.current.title.split()
        short = " ".join(words[:4]) + ("…" if len(words) > 4 else "")
        return self.current.path, page, f"{short} · p.{page + 1}"

    def save_page(self, path: str, page: int):
        self.library.set_reader_state(path, page=page)

    def dragEnterEvent(self, event):
        urls = event.mimeData().urls()
        if len(urls) == 1 and urls[0].isLocalFile() and Path(urls[0].toLocalFile()).is_dir():
            event.acceptProposedAction()

    def dropEvent(self, event):
        urls = event.mimeData().urls()
        if urls and urls[0].isLocalFile():
            self.set_folder(Path(urls[0].toLocalFile()))
            event.acceptProposedAction()

    def closeEvent(self, event):
        if self.chat.stop_side_requests() or self.chat.stop_title_requests():
            self.closing = True
            self.statusBar().showMessage("Stopping the temporary side chat…")
            event.ignore()
            return
        if self.explore.job or self.explore.detail_job:
            self.closing = True
            self.explore.cancel()
            self.cancel_enrichment()
            self.statusBar().showMessage("Stopping reference discovery or PDF import…")
            event.ignore()
            return
        if self.enrichment_worker:
            self.closing = True
            self.cancel_enrichment()
            self.chat.text_preparation.cancel()
            self.chat.stop()
            self.statusBar().showMessage("Stopping paper metadata recovery…")
            event.ignore()
            return
        if self.chat.text_preparation.workers:
            self.closing = True
            self.chat.text_preparation.cancel()
            self.chat.stop()
            self.statusBar().showMessage("Stopping local text recognition…")
            event.ignore()
            return
        if self.settings_page is not None and self.settings_page.job:
            self.closing = True
            self.settings_page.done(0)
            event.ignore()
            return
        if self.chat.job:
            self.closing = True
            self.chat.stop()
            self.statusBar().showMessage("Finishing the active AI request before closing…")
            event.ignore()
            return
        if self.worker:
            self.closing = True
            self.cancel_index()
            event.ignore()
            return
        self.note_pane.flush()
        if not self.note_pane.saver.wait() and not self.drop_unsaved_notes:
            self.drop_unsaved_notes, self.closing = True, False
            self.statusBar().showMessage("Notes are not saved yet. Close again to quit anyway.")
            event.ignore()
            return
        self.drop_unsaved_notes = False
        if not self.reader.close_document():
            self.closing = False
            event.ignore()
            return
        if not self.note_pane.isHidden() and not self.notes_expanded:
            self.notes_sizes = self.notes_splitter.sizes()
        self.settings.setValue("notes/sizes", self.notes_sizes)
        self.settings.setValue("notes/open", self.note_pane.note.id if self.note_pane.note else 0)
        self.settings.setValue("notes/expanded", self.notes_expanded)
        self.settings.setValue("geometry", self.saveGeometry())
        self.settings.setValue("splitter", self.splitter.saveState())
        self.settings.setValue("chat/splitter", self.reading_splitter.saveState())
        self.settings.sync()
        event.accept()
