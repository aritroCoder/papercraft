"""Fetch validated PDF previews into an app cache without changing library membership."""

import hashlib
import os
import tempfile
from pathlib import Path
from threading import Event

from pypdf import PdfReader

from papercraft.paper_import import MAX_PDF_BYTES, download_pdf
from papercraft.references import DiscoveryError, MetadataResolver, check_cancel


def cached_pdf(paper, store):
    digest = hashlib.sha256(paper.id.encode()).hexdigest()
    return store.library.path.parent / "pdf-previews" / (digest + ".pdf")


def validate_pdf(path):
    try:
        if path.stat().st_size > MAX_PDF_BYTES:
            raise ValueError("oversized")
        with path.open("rb") as stream:
            if not stream.read(1024).lstrip().startswith(b"%PDF-"):
                raise ValueError("not a PDF")
            stream.seek(0)
            reader = PdfReader(stream, strict=False)
            if reader.is_encrypted and not reader.decrypt(""):
                raise ValueError("locked")
            if not len(reader.pages):
                raise ValueError("no pages")
    except Exception as error:
        raise DiscoveryError(
            "The source did not provide a readable PDF. Choose a local PDF or open the paper page."
        ) from error


def prepare_preview(
    paper,
    store,
    cancel: Event,
    progress=lambda _message: None,
    *,
    client_factory=MetadataResolver,
    download=download_pdf,
):
    target = cached_pdf(paper, store)
    check_cancel(cancel)
    if target.is_file():
        try:
            validate_pdf(target)
            return str(target)
        except DiscoveryError:
            target.unlink(missing_ok=True)
    target.parent.mkdir(parents=True, exist_ok=True)
    descriptor, name = tempfile.mkstemp(prefix="preview-", suffix=".part", dir=target.parent)
    os.close(descriptor)
    temporary = Path(name)
    tried = set()
    error = None

    def fetch(url):
        tried.add(url)
        progress("Downloading PDF…")
        download(url, temporary, cancel)
        check_cancel(cancel)
        validate_pdf(temporary)
        check_cancel(cancel)
        os.replace(temporary, target)
        return str(target)

    try:
        url = paper.preview_url or paper.pdf_url
        if url:
            try:
                return fetch(url)
            except DiscoveryError as failure:
                error = failure
        check_cancel(cancel)
        identity = paper.doi or paper.openalex_id
        if identity:
            progress("Finding an available PDF…")
            client = client_factory(store, cancel)
            try:
                for url in client.pdf_sources(identity):
                    if url not in tried:
                        try:
                            return fetch(url)
                        except DiscoveryError as failure:
                            error = failure
            finally:
                client.close()
        if error:
            raise error
        raise DiscoveryError(
            "No readable online PDF was found. Choose a local PDF or open the paper page."
        )
    finally:
        temporary.unlink(missing_ok=True)
