"""Small vector icons rendered by Qt, independent of installed icon themes."""

from PySide6.QtCore import QByteArray, Qt
from PySide6.QtGui import QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

PATHS = {
    "book": '<path d="M3 4h5a4 4 0 0 1 4 4v13a5 5 0 0 0-5-3H3z"/>'
    '<path d="M21 4h-5a4 4 0 0 0-4 4v13a5 5 0 0 1 5-3h4z"/>',
    "folder": '<path d="M3 7V4h6l3 3h9v13H3z"/>',
    "panel": '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M9 4v16"/>',
    "bookmark": '<path d="M6 3h12v19l-6-4-6 4z"/>',
    "left": '<path d="m14 6-6 6 6 6"/>',
    "right": '<path d="m10 6 6 6-6 6"/>',
    "refresh": '<path d="M20 8a8 8 0 1 0 0 8M20 3v5h-5"/>',
    "note": '<path d="M14 3H4v18h16V11M11 13l1-4 8-8 3 3-8 8z"/>',
}


def icon(name: str, color: str) -> QIcon:
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" '
        f'fill="none" stroke="{color}" stroke-width="1.6" stroke-linecap="round" '
        f'stroke-linejoin="round">{PATHS[name]}</svg>'
    )
    renderer = QSvgRenderer(QByteArray(svg.encode()))
    result = QIcon()
    for size in (20, 40):
        pixmap = QPixmap(size, size)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        renderer.render(painter)
        painter.end()
        result.addPixmap(pixmap)
    return result
