"""Readable reference columns with independent scrolling and selection-only incoming links."""

import math

from PySide6.QtCore import QPoint, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen, QPolygonF, QRegion
from PySide6.QtWidgets import (
    QAbstractButton,
    QApplication,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLayout,
    QLineEdit,
    QMenu,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QToolButton,
    QVBoxLayout,
    QWidget,
    QWidgetAction,
)

from papercraft.icons import icon
from papercraft.reference_filters import (
    ColumnOptions,
    incoming_counts,
    matches,
    matches_query,
    ordered_papers,
)
from papercraft.references import ReferenceGraph
from papercraft.themes import THEMES
from papercraft.widgets import ComboBox

PAGE_SIZE = 30


class PaperCard(QAbstractButton):
    def __init__(self, paper, level, shared, theme, parent=None):
        super().__init__(parent)
        self.paper, self.level, self.shared, self.theme = paper, level, shared, theme
        self.incoming_count = shared
        self.match = True
        self.setFixedSize(228, 112)
        self.setCheckable(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAccessibleName(
            paper.title + (". DOI lookup needs help." if paper.needs_doi else "")
        )
        self.setAccessibleDescription(
            "Select to inspect this paper and show its incoming citations."
        )
        self.setToolTip(
            "\n".join(
                filter(None, [paper.title, paper.authors, paper.year, paper.venue, paper.detail])
            )
        )
        self.warning_icon = icon("warning", "#543900")

    def set_match(self, match):
        self.match = match
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if not self.match:
            painter.setOpacity(0.25)
        t = self.theme
        selected = self.isChecked()
        soft = "#e3e9d7" if t.name == "Moss" else t.selection
        painter.setBrush(QColor(soft if selected else t.paper))
        painter.setPen(QPen(QColor(t.accent if selected else t.line), 2 if selected else 1))
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), t.radius, t.radius)
        if self.paper.local_paths:
            painter.fillRect(QRectF(1, 15, 3, self.height() - 30), QColor(t.accent))
        font = QFont(self.font())
        font.setPixelSize(9)
        painter.setFont(font)
        painter.setPen(QColor(t.accent))
        caption = (
            "SEED"
            if self.level == 0
            else (f"PARENT LEVEL {-self.level}" if self.level < 0 else f"LEVEL {self.level}")
        )
        if self.level:
            caption += f" · CITED BY {self.incoming_count} ON MAP"
        painter.drawText(QRectF(13, 11, 174 if self.paper.needs_doi else 202, 14), caption)
        if self.paper.needs_doi:
            self.warning_icon.paint(painter, 199, 9, 18, 18)
        font.setPixelSize(12)
        painter.setFont(font)
        painter.setPen(QColor(t.ink))
        painter.save()
        painter.setClipRect(QRectF(13, 31, 202, 52))
        painter.drawText(
            QRectF(13, 31, 202, 52),
            Qt.TextFlag.TextWordWrap | Qt.AlignmentFlag.AlignTop,
            self.paper.title,
        )
        painter.restore()
        font.setPixelSize(10)
        painter.setFont(font)
        painter.setPen(QColor(t.muted))
        metadata = " · ".join(
            filter(
                None,
                [
                    self.paper.lookup_status or self.paper.references_status or self.paper.year,
                    self.paper.venue if not self.paper.lookup_status else "",
                    "Local PDF" if self.paper.local_paths else "",
                ],
            )
        )
        painter.drawText(
            QRectF(13, 91, 202, 14),
            painter.fontMetrics().elidedText(metadata, Qt.TextElideMode.ElideRight, 202),
        )
        if self.hasFocus():
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(t.accent), 1, Qt.PenStyle.DotLine))
            painter.drawRoundedRect(QRectF(self.rect()).adjusted(5, 5, -5, -5), t.radius, t.radius)

    def keyPressEvent(self, event):
        if event.key() in {Qt.Key.Key_Return, Qt.Key.Key_Enter}:
            self.click()
            event.accept()
        else:
            super().keyPressEvent(event)


class ColumnBody(QWidget):
    cleared = Signal()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.cleared.emit()
        super().mousePressEvent(event)


class LevelColumn(QFrame):
    def __init__(self, level, papers, counts, theme, board):
        super().__init__()
        self.level, self.papers, self.counts, self.board = level, papers, counts, board
        self.paged = len(papers) > PAGE_SIZE
        self.page = 0
        self.setObjectName("referenceColumn")
        self.setFixedWidth(256)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Expanding)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.caption = caption = (
            "FOLDER SEEDS"
            if level == 0
            else "DIRECT CITING PAPERS"
            if level == -1
            else f"PARENT LEVEL {-level}"
            if level < 0
            else "DIRECT REFERENCES"
            if level == 1
            else f"LEVEL {level}"
        )
        self.header = QWidget()
        header_layout = QVBoxLayout(self.header)
        header_layout.setContentsMargins(10, 8, 10, 8)
        header_layout.setSpacing(6)
        self.heading = QLabel(f"{caption} · {len(papers)}")
        self.heading.setObjectName("exploreMuted")
        self.heading.setFixedHeight(22)
        header_layout.addWidget(self.heading)
        controls = QHBoxLayout()
        controls.setSpacing(6)
        self.sort = ComboBox()
        self.sort.setObjectName("referenceSort")
        self.sort.setMinimumWidth(0)
        self.sort.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.sort.setAccessibleName(f"{caption}: sort papers")
        for label, value in (
            ("Most incoming refs", "incoming_desc"),
            ("Fewest incoming refs", "incoming_asc"),
            ("Year: newest first", "year_desc"),
            ("Year: oldest first", "year_asc"),
            ("Title: A–Z", "title_asc"),
            ("Title: Z–A", "title_desc"),
            ("Author: A–Z", "authors_asc"),
            ("Author: Z–A", "authors_desc"),
            ("Venue: A–Z", "venue_asc"),
            ("Venue: Z–A", "venue_desc"),
        ):
            self.sort.addItem(label, value)
        self.sort.setToolTip(
            "Sort this column. Incoming references count papers in earlier columns."
        )
        controls.addWidget(self.sort, 1)
        self.filter_button = QToolButton()
        self.filter_button.setObjectName("referenceFilter")
        self.filter_button.setText("Filter")
        self.filter_button.setAccessibleName(f"{caption}: filter papers")
        self.filter_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.filter_menu = QMenu(self.filter_button)
        self.filter_button.setMenu(self.filter_menu)
        self.build_filters()
        controls.addWidget(self.filter_button)
        header_layout.addLayout(controls)
        if self.paged:
            search = QLineEdit()
            search.setPlaceholderText(f"Search all {len(papers)} papers…")
            search.setAccessibleName(f"Search all papers in {caption.lower()}")
            search.setClearButtonEnabled(True)
            search.textChanged.connect(self.query.setText)
            self.query.textChanged.connect(search.setText)
            self.column_search = search
            header_layout.addWidget(search)
        layout.addWidget(self.header)
        self.scroll = QScrollArea()
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
        self.scroll.setAccessibleName(f"{caption}. Scroll papers vertically.")
        self.scroll.verticalScrollBar().setSingleStep(36)
        body = ColumnBody()
        body.cleared.connect(lambda: board.paper_selected.emit(""))
        self.content = content = QVBoxLayout(body)
        content.setContentsMargins(10, 4, 10, 10)
        content.setSpacing(12)
        content.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)
        self.cards = {}
        if not self.paged:
            for paper in papers:
                content.addWidget(self.make_card(paper))
        self.empty = QLabel()
        self.empty.setObjectName("exploreMuted")
        self.empty.setWordWrap(True)
        content.addWidget(self.empty)
        content.addStretch(1)
        self.scroll.setWidget(body)
        layout.addWidget(self.scroll, 1)
        if self.paged:
            self.page_controls = QWidget()
            navigation = QHBoxLayout(self.page_controls)
            navigation.setContentsMargins(10, 6, 10, 6)
            self.previous_page = QPushButton("Previous")
            self.next_page = QPushButton("Show more")
            self.previous_page.clicked.connect(lambda: self.render_page(self.page - 1))
            self.next_page.clicked.connect(lambda: self.render_page(self.page + 1))
            navigation.addWidget(self.previous_page)
            navigation.addWidget(self.next_page)
            layout.addWidget(self.page_controls)
        self.scroll.verticalScrollBar().valueChanged.connect(board.update_links)
        self.restore_options(board.column_options.get(level, ColumnOptions()))
        self.sort.currentIndexChanged.connect(self.apply_options)
        self.query.textChanged.connect(self.apply_options)
        for control in (self.year_min, self.year_max, self.incoming_min, self.incoming_max):
            control.valueChanged.connect(self.apply_options)
        self.venue.currentIndexChanged.connect(self.apply_options)
        self.availability.currentIndexChanged.connect(self.apply_options)

    def make_card(self, paper):
        count = self.counts[paper.id]
        card = PaperCard(paper, self.level, count if count > 1 else 0, self.board.theme)
        card.incoming_count = count
        connections = "citation links" if self.level < 0 else "incoming citations"
        card.setAccessibleDescription(
            f"{count} incoming references from earlier columns. "
            f"Select to inspect this paper and show its {connections}."
        )
        card.setToolTip(card.toolTip() + f"\n{count} incoming references from earlier columns")
        card.setChecked(paper.id == self.board.selected)
        card.set_match(matches_query(paper, self.board.query))
        card.clicked.connect(
            lambda checked=False, identity=paper.id: self.board.paper_selected.emit(identity)
        )
        self.cards[paper.id] = card
        return card

    def render_page(self, page, *, scroll_to_top=True):
        total = len(self.results)
        self.page = max(0, min(page, (total - 1) // PAGE_SIZE))
        first = self.page * PAGE_SIZE
        last = min(first + PAGE_SIZE, total)
        for identity, card in self.cards.items():
            self.board.nodes.pop(identity, None)
            self.content.removeWidget(card)
            card.hide()
            card.deleteLater()
        self.cards.clear()
        for index, paper in enumerate(self.results[first:last]):
            self.content.insertWidget(index, self.make_card(paper))
        self.board.nodes.update(self.cards)
        self.previous_page.setEnabled(first > 0)
        self.next_page.setEnabled(last < total)
        self.page_controls.setVisible(total > PAGE_SIZE)
        self.empty.setVisible(total == 0)
        shown = f"{first + 1}–{last}" if total else "0"
        count = f"{shown} of {total}" + (
            f" / {len(self.papers)}" if total != len(self.papers) else ""
        )
        self.heading.setText(f"{self.caption} · {count}")
        if scroll_to_top:
            self.scroll.verticalScrollBar().setValue(0)
        QTimer.singleShot(0, self.board, self.board.update_links)

    def reveal(self, identity):
        if self.paged:
            for index, paper in enumerate(self.results):
                if paper.id == identity:
                    page = index // PAGE_SIZE
                    if page != self.page:
                        self.render_page(page)
                        self.content.activate()
                    break
        return self.cards.get(identity)

    def build_filters(self):
        panel = QWidget()
        panel.setMinimumWidth(300)
        form = QFormLayout(panel)
        form.setContentsMargins(12, 12, 12, 12)
        self.query = QLineEdit()
        self.query.setPlaceholderText("Title, author, venue, DOI…")
        self.query.setClearButtonEnabled(True)
        form.addRow("Search", self.query)

        def bounds(label, minimum, maximum):
            row = QHBoxLayout()
            controls = []
            for name in ("minimum", "maximum"):
                control = QSpinBox()
                control.setRange(minimum, maximum)
                control.setSpecialValueText("Any")
                control.setValue(minimum)
                control.setAccessibleName(f"{self.caption}: {label} {name}")
                control.setToolTip(f"{label} {name}, inclusive")
                controls.append(control)
            row.addWidget(controls[0])
            row.addWidget(QLabel("to"))
            row.addWidget(controls[1])
            form.addRow(label, row)
            return controls

        self.year_min, self.year_max = bounds("Year", 0, 9999)
        self.incoming_min, self.incoming_max = bounds("Incoming refs", -1, 9999)
        self.incoming_min.setToolTip("Number of citing papers in earlier columns, inclusive")
        self.venue = ComboBox()
        self.venue.addItem("All venues", None)
        self.venue.addItem("Unknown venue", "")
        venues = {}
        for paper in self.papers:
            if paper.venue:
                venues.setdefault(paper.venue.casefold(), paper.venue)
        for key, label in sorted(venues.items()):
            self.venue.addItem(label, key)
        form.addRow("Conference / journal", self.venue)
        self.availability = ComboBox()
        for label, value in (
            ("All papers", "all"),
            ("Local PDFs", "local"),
            ("References only", "reference"),
        ):
            self.availability.addItem(label, value)
        form.addRow("Availability", self.availability)
        for control, name in (
            (self.query, "search"),
            (self.venue, "conference or journal venue"),
            (self.availability, "PDF availability"),
        ):
            control.setAccessibleName(f"{self.caption}: {name}")
        reset = QPushButton("Clear filters")
        reset.clicked.connect(
            lambda: self.restore_options(ColumnOptions(sort=self.sort.currentData()))
        )
        form.addRow(reset)
        action = QWidgetAction(self.filter_menu)
        action.setDefaultWidget(panel)
        self.filter_menu.addAction(action)

    def restore_options(self, options):
        values = (
            (self.sort, options.sort),
            (self.venue, options.venue),
            (self.availability, options.availability),
        )
        for control, value in values:
            # Keep an active venue even if a progressive rebuild has not found it yet.
            index = control.findData(value)
            if index < 0:
                control.addItem(str(value), value)
                index = control.count() - 1
            control.blockSignals(True)
            control.setCurrentIndex(index)
            control.blockSignals(False)
        for control, value in (
            (self.query, options.query),
            (self.year_min, options.year_min),
            (self.year_max, options.year_max),
            (self.incoming_min, options.incoming_min),
            (self.incoming_max, options.incoming_max),
        ):
            control.blockSignals(True)
            if isinstance(control, QLineEdit):
                control.setText(value)
            else:
                control.setValue(value)
            control.blockSignals(False)
        if self.paged:
            self.column_search.blockSignals(True)
            self.column_search.setText(options.query)
            self.column_search.blockSignals(False)
        self.apply_options()

    def apply_options(self, *_args):
        options = ColumnOptions(
            self.sort.currentData(),
            self.query.text(),
            self.year_min.value(),
            self.year_max.value(),
            self.incoming_min.value(),
            self.incoming_max.value(),
            self.venue.currentData(),
            self.availability.currentData(),
        )
        self.board.column_options[self.level] = options
        self.ordered_papers = ordered_papers(self.papers, self.counts, options.sort)
        self.results = [
            paper
            for paper in self.ordered_papers
            if matches(paper, self.counts[paper.id], options)
            and (not self.paged or matches_query(paper, self.board.query))
        ]
        self.filter_button.setText(
            f"Filter ({options.filter_count})" if options.filter_count else "Filter"
        )
        self.empty.setText(
            "No papers match your search or filters."
            if self.papers
            else "No papers at this level yet."
        )
        if self.paged:
            self.render_page(0)
            return
        visible = {paper.id for paper in self.results}
        for index, paper in enumerate(self.ordered_papers):
            card = self.cards[paper.id]
            self.content.removeWidget(card)
            self.content.insertWidget(index, card)
            card.setVisible(paper.id in visible)
        count = (
            f"{len(visible)} / {len(self.papers)}"
            if options.filter_count
            else str(len(self.papers))
        )
        self.heading.setText(f"{self.caption} · {count}")
        self.empty.setVisible(not visible)
        self.scroll.verticalScrollBar().setValue(0)
        self.board.update_links()
        QTimer.singleShot(0, self.board, self.board.update_links)


class ConnectionOverlay(QWidget):
    def __init__(self, board):
        super().__init__(board.scroll.viewport())
        self.board = board
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        # Lines pass behind paper cards and pinned headings rather than covering their text.
        visible = QRegion(self.rect())
        for card in self.board.nodes.values():
            rect = self.board.card_rect(card)
            if rect is not None:
                visible -= QRegion(rect.toAlignedRect().adjusted(1, 1, -1, -1))
        for column in self.board.columns.values():
            visible -= QRegion(
                column.header.rect().translated(
                    self.mapFromGlobal(column.header.mapToGlobal(QPoint()))
                )
            )
        painter.setClipRegion(visible)
        color = QColor(self.board.theme.accent)
        painter.setPen(QPen(color, 1.8))
        for _source, _target, path, tip in self.board.links:
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(path)
            painter.setBrush(color)
            painter.drawPolygon(tip)


class ReferenceView(QWidget):
    paper_selected = Signal(str)

    def __init__(self):
        super().__init__()
        self.setObjectName("referenceView")
        self.setMinimumSize(276, 220)
        self.graph = ReferenceGraph()
        self.theme = THEMES["Fieldnotes"]
        self.nodes, self.columns, self.links = {}, {}, []
        self.column_options = {}
        self.query = ""
        self.connections = {}
        self.selected = self.connection_selection = ""
        self.generation = 0
        self._rendered_nodes, self._rendered_levels, self._rendered_edges = {}, {}, set()
        self._rendered_depths = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.scroll = QScrollArea()
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setWidgetResizable(True)
        self.scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.scroll.setAccessibleName("Citation levels. Each level scrolls vertically on its own.")
        self.content = QWidget()
        self.row = QHBoxLayout(self.content)
        self.row.setContentsMargins(6, 0, 6, 0)
        self.row.setSpacing(48)
        self.row.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)
        self.scroll.setWidget(self.content)
        self.scroll.horizontalScrollBar().valueChanged.connect(self.update_links)
        self.scroll.horizontalScrollBar().rangeChanged.connect(self.update_links)
        layout.addWidget(self.scroll)
        self.overlay = ConnectionOverlay(self)

    def set_graph(self, graph, selected="", fit=False):
        depths = (graph.depth, graph.parent_depth)
        if (
            self.row.count()
            and graph.nodes == self._rendered_nodes
            and graph.levels == self._rendered_levels
            and graph.edges == self._rendered_edges
            and depths == self._rendered_depths
        ):
            # Status updates and theme changes do not recreate hundreds of card widgets.
            self.graph = graph
            if self.connection_selection != selected:
                self.connection_selection = ""
            for card in self.nodes.values():
                card.theme = self.theme
            self.highlight(selected, reveal_connections=False)
            if fit:
                for column in self.columns.values():
                    column.scroll.verticalScrollBar().setValue(0)
                self.scroll_to_seeds()
            return
        positions = {
            level: col.scroll.verticalScrollBar().value() for level, col in self.columns.items()
        }
        pages = {level: col.page for level, col in self.columns.items()}
        focused = QApplication.focusWidget()
        search_focus = next(
            (
                (level, focused.cursorPosition())
                for level, col in self.columns.items()
                if col.paged and focused is col.column_search
            ),
            None,
        )
        horizontal = self.scroll.horizontalScrollBar().value()
        self.generation += 1
        generation = self.generation
        self.graph, self.selected = graph, selected
        self._rendered_nodes = dict(graph.nodes)
        self._rendered_levels = dict(graph.levels)
        self._rendered_edges = set(graph.edges)
        self._rendered_depths = depths
        while self.row.count():
            item = self.row.takeAt(0)
            if item.widget():
                item.widget().hide()
                item.widget().deleteLater()
        self.nodes, self.columns, self.links = {}, {}, []
        counts = incoming_counts(graph)
        self.connections = {}
        for source, target in graph.edges:
            self.connections.setdefault(target, []).append((source, target))
            if graph.levels[source] < 0 and source != target:
                self.connections.setdefault(source, []).append((source, target))
        by_level = {}
        for paper in graph.nodes.values():
            by_level.setdefault(graph.levels[paper.id], []).append(paper)
        for level in range(-graph.parent_depth, graph.depth + 1) if graph.nodes else ():
            papers = by_level.get(level, [])
            column = LevelColumn(level, papers, counts, self.theme, self)
            self.row.addWidget(column)
            self.columns[level] = column
            if column.paged and not fit and pages.get(level, 0):
                column.render_page(pages[level])
            self.nodes.update(column.cards)
        if not self.columns:
            message = QLabel("Choose seed papers in the sidebar to begin.")
            message.setObjectName("exploreMuted")
            self.row.addWidget(message)
        self.row.addStretch(1)
        if self.connection_selection != selected or selected not in graph.nodes:
            self.connection_selection = ""
        self.highlight(selected, reveal_connections=False)
        if search_focus:
            level, cursor = search_focus
            column = self.columns.get(level)
            if column and column.paged:
                column.column_search.setFocus()
                column.column_search.setCursorPosition(cursor)

        def restore_positions():
            if generation != self.generation:
                return
            for level, column in self.columns.items():
                column.scroll.verticalScrollBar().setValue(0 if fit else positions.get(level, 0))
            if fit:
                self.scroll_to_seeds()
            else:
                self.scroll.horizontalScrollBar().setValue(horizontal)
            self.update_links()

        QTimer.singleShot(0, self, restore_positions)

    def scroll_to_seeds(self):
        seed, parent = self.columns.get(0), self.columns.get(-1)
        position = 0
        if seed and parent:
            margin = self.row.contentsMargins().left()
            available = max(0, self.scroll.viewport().width() - seed.width() - 2 * margin)
            position = seed.x() - margin - min(available, seed.x() - parent.x())
        self.scroll.horizontalScrollBar().setValue(position)

    def set_query(self, query):
        if query == self.query:
            return
        self.query = query
        for column in self.columns.values():
            if column.paged:
                column.apply_options()
            else:
                for card in column.cards.values():
                    card.set_match(matches_query(card.paper, query))

    def reset_column_options(self):
        self.column_options.clear()
        for column in self.columns.values():
            column.restore_options(ColumnOptions())
        self.column_options.clear()

    def highlight(self, selected, *, reveal_connections=True):
        self.selected = selected
        if reveal_connections:
            self.connection_selection = selected
        for identity, card in self.nodes.items():
            card.setChecked(identity == selected)
            card.update()
        self.update_links()

    def reveal(self, identity):
        column = self.columns.get(self.graph.levels.get(identity))
        if column is None or (card := column.reveal(identity)) is None or card.isHidden():
            return
        column.scroll.ensureWidgetVisible(card, 0, 12)
        self.scroll.ensureWidgetVisible(column, 12, 0)
        self.update_links()

    def card_rect(self, card):
        if not card.isVisible():
            return None
        return QRectF(
            card.rect().translated(self.overlay.mapFromGlobal(card.mapToGlobal(QPoint())))
        )

    def anchor_rect(self, identity):
        card = self.nodes.get(identity)
        if card is None:
            return None
        rect = self.card_rect(card)
        if rect is None:
            return None
        column = self.columns.get(self.graph.levels[identity])
        if column is None:
            return None
        viewport = column.scroll.viewport()
        clip = QRectF(
            viewport.rect().translated(self.overlay.mapFromGlobal(viewport.mapToGlobal(QPoint())))
        )
        clip = clip.intersected(QRectF(self.overlay.rect()))
        # Offscreen endpoints never leave floating arrows at viewport boundaries.
        return (
            rect
            if (
                clip.contains(rect.center())
                and clip.left() <= rect.left()
                and clip.right() >= rect.right()
            )
            else None
        )

    def update_links(self, *_args):
        if not hasattr(self, "overlay"):
            return
        self.overlay.setGeometry(self.scroll.viewport().rect())
        self.overlay.raise_()
        self.links = []
        selected = self.connection_selection
        if selected not in self.nodes:
            self.overlay.update()
            return
        selected_rect = self.anchor_rect(selected)
        if selected_rect is None:
            self.overlay.update()
            return
        for source, target in sorted(self.connections.get(selected, ())):
            if source == target:
                continue
            start = selected_rect if source == selected else self.anchor_rect(source)
            end = selected_rect if target == selected else self.anchor_rect(target)
            if start is None or end is None:
                continue
            if self.graph.levels[source] == self.graph.levels[target]:
                p1, p2 = (
                    QPointF(start.right(), start.center().y()),
                    QPointF(end.right(), end.center().y()),
                )
                path = QPainterPath(p1)
                path.cubicTo(p1 + QPointF(24, 0), p2 + QPointF(24, 0), p2)
            else:
                forward = start.center().x() < end.center().x()
                p1 = QPointF(start.right() if forward else start.left(), start.center().y())
                p2 = QPointF(end.left() if forward else end.right(), end.center().y())
                middle = (p1.x() + p2.x()) / 2
                path = QPainterPath(p1)
                path.cubicTo(QPointF(middle, p1.y()), QPointF(middle, p2.y()), p2)
            tangent = path.pointAtPercent(0.98)
            angle = math.atan2(p2.y() - tangent.y(), p2.x() - tangent.x())
            tip = QPolygonF(
                [
                    p2,
                    p2 - QPointF(8 * math.cos(angle - 0.5), 8 * math.sin(angle - 0.5)),
                    p2 - QPointF(8 * math.cos(angle + 0.5), 8 * math.sin(angle + 0.5)),
                ]
            )
            self.links.append((source, target, path, tip))
        self.overlay.update()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.update_links()
        QTimer.singleShot(0, self, self.update_links)

    def showEvent(self, event):
        super().showEvent(event)
        QTimer.singleShot(0, self, self.update_links)
