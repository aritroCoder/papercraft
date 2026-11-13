"""Application entry point, platform data paths, and packaged smoke test."""

import argparse
import logging
import sys
import tempfile
from pathlib import Path

from PySide6.QtCore import QSettings, QSize, QStandardPaths
from PySide6.QtPdf import QPdfDocument
from PySide6.QtWidgets import QApplication, QMessageBox

from papercraft import __version__
from papercraft.library import Library
from papercraft.window import MainWindow


def smoke_test(app: QApplication) -> int:
    """Exercise the frozen app's database, Qt plugins, and actual PDF rendering."""
    from PySide6.QtGui import QPageSize, QPainter, QPdfWriter

    from papercraft.ai import Connection, request_body
    from papercraft.indexing import index_folder
    from papercraft.settings import ConnectionSettings
    from papercraft.themes import THEMES

    with tempfile.TemporaryDirectory(prefix="papercraft-smoke-") as temporary:
        root = Path(temporary)
        pdf = root / "test.pdf"
        writer = QPdfWriter(str(pdf))
        writer.setTitle("Papercraft packaging test")
        writer.setPageSize(QPageSize(QPageSize.PageSizeId.A4))
        painter = QPainter(writer)
        painter.drawText(100, 300, "Abstract")
        painter.drawText(100, 600, "A native PDF rendering and packaging smoke test.")
        painter.end()
        del writer
        library = Library(root / "library.sqlite3")
        result = index_folder(library, root)
        assert result.total == 1 and result.errors == 0
        settings = QSettings(str(root / "settings.ini"), QSettings.Format.IniFormat)
        settings.setValue("folder", str(root))
        window = MainWindow(library, settings, auto_index=False)
        window.show()
        app.processEvents()
        for name in THEMES:
            window.set_theme(name)
            app.processEvents()
        window.read_paper()
        app.processEvents()
        assert window.reader.document.status() == QPdfDocument.Status.Ready
        image = window.reader.document.render(0, QSize(400, 550))
        assert not image.isNull(), "Qt PDF could not render the bundled test document"
        from papercraft.rich_text import ChatText

        rich = ChatText(window)
        rich.setText(r"**Native math**: $\alpha$ and $$\frac{1}{2}$$")
        rich.show()
        app.processEvents()
        assert len(rich.equations) == 2 and not rich.math_errors
        assert not rich.grab().isNull(), "Bundled math engine could not render"
        rich.close()
        # Exercise chat/selection and dynamic SDK/backend assets in the frozen build.
        import boto3
        import keyring.backend
        from PySide6.QtGui import QKeyEvent, QKeySequence

        select_all = QKeySequence(QKeySequence.StandardKey.SelectAll)[0]
        window.reader.view.keyPressEvent(
            QKeyEvent(QKeyEvent.Type.KeyPress, select_all.key(), select_all.keyboardModifiers())
        )
        window.reader.view.attach_selection()
        assert window.chat.quote and window.chat.quote["text"]
        connection = Connection(model="packaging.test", name="Packaging smoke connection")
        window.chat_store.save_connection(connection)
        window.chat.refresh_connections()
        dialog = ConnectionSettings(window.chat_store, window)
        dialog.show()
        app.processEvents()
        assert dialog.model.currentText() == connection.model
        dialog.close()
        body = request_body(connection, "Test", [], window.chat.quote, [])
        assert body["messages"]
        client = boto3.Session(
            aws_access_key_id="smoke-test",
            aws_secret_access_key="smoke-test",
            region_name="us-east-1",
        ).client("bedrock-runtime")
        assert client.meta.service_model.operation_model("Converse")
        client.close()
        # Discovery may return only the fail backend on a headless machine, but
        # all installed native plugins must be importable without metadata errors.
        keyring.backend.get_all_keyring()
        window.close()
        app.processEvents()
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Papercraft — a native research library")
    parser.add_argument("folder", nargs="?", type=Path, help="PDF library folder")
    parser.add_argument("--version", action="version", version=__version__)
    parser.add_argument("--smoke-test", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument(
        "--data-dir", type=Path, help="Use a separate library and settings directory"
    )
    args = parser.parse_args(argv)
    QApplication.setApplicationName("Papercraft")
    QApplication.setOrganizationName("Papercraft")
    QApplication.setOrganizationDomain("papercraft.local")
    QApplication.setApplicationVersion(__version__)
    app = QApplication(sys.argv[:1])
    if args.smoke_test:
        return smoke_test(app)
    data_dir = args.data_dir or Path(
        QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppLocalDataLocation)
    )
    try:
        data_dir.mkdir(parents=True, exist_ok=True)
        logging.basicConfig(
            filename=data_dir / "papercraft.log",
            level=logging.WARNING,
            format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        )
        library = Library(data_dir / "library.sqlite3")
        settings = QSettings(str(data_dir / "settings.ini"), QSettings.Format.IniFormat)
        window = MainWindow(library, settings, auto_index=not bool(args.folder))
    except Exception as error:
        QMessageBox.critical(None, "Papercraft could not start", str(error))
        return 1
    window.show()
    if args.folder:
        window.set_folder(args.folder)
    return app.exec()
