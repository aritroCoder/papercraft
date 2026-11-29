"""Small vector icons rendered by Qt, independent of installed icon themes."""

from PySide6.QtCore import QByteArray, Qt
from PySide6.QtGui import QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

PATHS = {
    "warning": '<circle cx="12" cy="12" r="10" fill="#f4c542" stroke="#b58109"/>'
    '<path d="M12 6v7" stroke="#543900" stroke-width="2"/>'
    '<circle cx="12" cy="17" r="1" fill="#543900" stroke="none"/>',
    "tree": '<rect x="2" y="9" width="5" height="6" rx="1"/>'
    '<rect x="17" y="2" width="5" height="6" rx="1"/>'
    '<rect x="17" y="16" width="5" height="6" rx="1"/>'
    '<path d="M7 12h5V5h5M12 12v7h5"/>',
    "select": '<path d="m5 3 14 9-7 1-3 7z"/>',
    "pen": '<path d="m4 20 4-1L21 6l-3-3L5 16zM15 6l3 3"/>',
    "highlight": '<path d="m4 14 6 6 11-11-6-6zM3 21h8M5 15l-2 5 5-2"/>',
    "erase": '<path d="m3 14 10-11 8 8-9 10H9zM8 9l8 8M12 21h9"/>',
    "lasso": '<ellipse cx="12" cy="10" rx="8.5" ry="6" stroke-dasharray="3 2.6"/>'
    '<path d="M6.5 14.5c-1.5 1.8-.8 4.6 2.5 6"/>',
    "undo": '<path d="M9 5 3 11l6 6M3 11h10a7 7 0 0 1 7 7v2"/>',
    "redo": '<path d="m15 5 6 6-6 6M21 11h-10a7 7 0 0 0-7 7v2"/>',
    "color": '<circle cx="12" cy="12" r="8" fill="currentColor"/>',
    "chevron_up": '<path d="m6 15 6-6 6 6"/>',
    "chevron_down": '<path d="m6 9 6 6 6-6"/>',
    "lock": '<rect x="5" y="10" width="14" height="11" rx="2"/><path d="M8 10V7a4 4 0 0 1 8 0v3"/>',
    "file": '<path d="M14 3H5v18h14V8zM14 3v5h5"/>',
    "send_up": '<path d="M12 19V5m-6 6 6-6 6 6"/>',
    "minimize": '<path d="M5 12h14"/>',
    "maximize": '<rect x="5" y="5" width="14" height="14" rx="1"/>',
    "restore": '<path d="M9 5V3h12v12h-2"/><rect x="3" y="9" width="12" height="12" rx="1"/>',
    "close": '<path d="m6 6 12 12M18 6 6 18"/>',
    "settings": '<path d="M4 7h16M4 17h16"/><circle cx="8" cy="7" r="2"/>'
    '<circle cx="16" cy="17" r="2"/>',
    "chat": '<path d="M21 11a8 8 0 0 1-8 8H7l-5 3 2-6a8 8 0 1 1 17-5z"/>',
    "search": '<circle cx="10.5" cy="10.5" r="6.5"/><path d="m16 16 4.5 4.5"/>',
    "plus": '<path d="M12 5v14M5 12h14"/>',
    "copy": '<rect x="8" y="8" width="13" height="13" rx="2"/>'
    '<path d="M16 8V5a2 2 0 0 0-2-2H5a2 2 0 0 0-2 2v9a2 2 0 0 0 2 2h3"/>',
    "arrow": '<path d="M4 12h16m-6-6 6 6-6 6"/>',
    "book": '<path d="M3 4h5a4 4 0 0 1 4 4v13a5 5 0 0 0-5-3H3z"/>'
    '<path d="M21 4h-5a4 4 0 0 0-4 4v13a5 5 0 0 1 5-3h4z"/>',
    "folder": '<path d="M3 7V4h6l3 3h9v13H3z"/>',
    "panel": '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M9 4v16"/>',
    "bookmark": '<path d="M6 3h12v19l-6-4-6 4z"/>',
    "filter": '<path d="M4 6h16M7 12h10M10 18h4"/>',
    "tag": '<path d="M3 3h8l10 10-8 8L3 11z"/><circle cx="7.5" cy="7.5" r="1"/>',
    "left": '<path d="m14 6-6 6 6 6"/>',
    "right": '<path d="m10 6 6 6-6 6"/>',
    "refresh": '<path d="M20 8a8 8 0 1 0 0 8M20 3v5h-5"/>',
    "note": '<path d="M14 3H4v18h16V11M11 13l1-4 8-8 3 3-8 8z"/>',
    "expand": '<path d="M14 4h6v6M10 20H4v-6M20 4l-6 6M4 20l6-6"/>',
    "export": '<path d="M12 15V3M7 8l5-5 5 5M5 14v6h14v-6"/>',
    "shrink": '<path d="M20 10h-6V4M4 14h6v6M14 10l6-6M10 14l-6 6"/>',
    "type": '<path d="M5 7V5h14v2M12 5v14M9 19h6"/>',
    "bold": '<path d="M7 5h6a3.5 3.5 0 0 1 0 7H7zM7 12h7a3.5 3.5 0 0 1 0 7H7z"/>',
    "list": '<path d="M9 6h11M9 12h11M9 18h11M4.5 6h.01M4.5 12h.01M4.5 18h.01"/>',
    "checklist": '<path d="M4 5h6v6H4zM5.8 8l1.2 1.2L9.5 6.5M13 8h7M4 14h6v6H4zM13 17h7"/>',
    "link": '<path d="M10 14a4 4 0 0 0 5.7 0l3-3a4 4 0 0 0-5.7-5.7l-1 1'
    'M14 10a4 4 0 0 0-5.7 0l-3 3a4 4 0 0 0 5.7 5.7l1-1"/>',
    "math": '<path d="M18 6V4H6l7 8-7 8h12v-2"/>',
}


def icon(name: str, color: str) -> QIcon:
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" '
        f'fill="none" color="{color}" stroke="{color}" stroke-width="1.6" stroke-linecap="round" '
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
