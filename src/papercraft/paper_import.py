"""Import validated PDFs into a library folder without overwriting existing files."""

import hashlib
import ipaddress
import os
import re
import socket
import tempfile
import time
from pathlib import Path
from threading import Event
from urllib.parse import urljoin, urlsplit

import httpx

from papercraft.indexing import extract_paper
from papercraft.library import Paper
from papercraft.references import (
    DiscoveryError,
    ReferencePaper,
    ReferenceStore,
    check_cancel,
)

MAX_PDF_BYTES = 64 * 1024 * 1024


def public_pdf_url(url: str) -> str:
    parts = urlsplit(url)
    if (
        parts.scheme not in {"https", "http"}
        or not parts.hostname
        or parts.username
        or parts.password
        or parts.port not in {None, 80, 443}
    ):
        raise DiscoveryError("The PDF source is not a public HTTP(S) address. Choose a local PDF.")
    try:
        addresses = socket.getaddrinfo(parts.hostname, parts.port or 443, type=socket.SOCK_STREAM)
    except OSError as error:
        raise DiscoveryError(
            "The PDF host could not be reached. Choose a local PDF or retry."
        ) from error
    if not addresses or any(not ipaddress.ip_address(a[4][0]).is_global for a in addresses):
        raise DiscoveryError("The PDF source is not a public internet host. Choose a local PDF.")
    return url


def download_pdf(url, destination, cancel, client=None):
    owned = client is None
    client = client or httpx.Client(timeout=httpx.Timeout(20, connect=8), follow_redirects=False)
    started = time.monotonic()
    try:
        for _ in range(6):
            check_cancel(cancel)
            public_pdf_url(url)
            with client.stream("GET", url, follow_redirects=False) as response:
                if response.is_redirect:
                    location = response.headers.get("location")
                    if not location:
                        raise DiscoveryError("The PDF source returned an invalid redirect.")
                    url = urljoin(url, location)
                    continue
                response.raise_for_status()
                size = 0
                with destination.open("wb") as output:
                    for chunk in response.iter_bytes(65536):
                        check_cancel(cancel)
                        size += len(chunk)
                        if size > MAX_PDF_BYTES:
                            raise DiscoveryError("This PDF exceeds the 64 MB download limit.")
                        if time.monotonic() - started > 90:
                            raise DiscoveryError("The PDF download timed out. Choose a local copy.")
                        output.write(chunk)
                return
        raise DiscoveryError("The PDF source redirected too many times. Choose a local copy.")
    except httpx.HTTPError as error:
        raise DiscoveryError(
            "Could not download a public PDF from this source. Choose a local PDF instead."
        ) from error
    finally:
        if owned:
            client.close()


def copy_pdf(source, target, cancel):
    size = 0
    while chunk := source.read(65536):
        check_cancel(cancel)
        size += len(chunk)
        if size > MAX_PDF_BYTES:
            raise DiscoveryError("This PDF exceeds the 64 MB import limit.")
        target.write(chunk)


def pdf_names(work, folder):
    stem = re.sub(r"[^\w -]", "", work.title, flags=re.UNICODE).strip()[:70] or "Paper"
    digest = hashlib.sha256(work.id.encode()).hexdigest()[:10]
    for suffix in range(1000):
        yield folder / (f"{stem}-{digest}" + (f"-{suffix}" if suffix else "") + ".pdf")


def import_paper(
    work: ReferencePaper,
    folder: Path,
    store: ReferenceStore,
    cancel: Event,
    source: Path | None = None,
    client=None,
    seed: bool = False,
    target: Path | None = None,
):
    """Return an indexed local paper. A failed import leaves no partial PDF behind.

    Without a source, any PDF the preview can find is used. If none is found the paper
    is still added, as a "missing" entry at the path its PDF should later be saved to.
    """
    folder = folder.resolve(strict=True)
    if not folder.is_dir():
        raise DiscoveryError("The papers folder is unavailable.")
    for paper in store.library.papers(str(folder)):
        if work.doi and store.linked_doi(paper) == work.doi and Path(paper.path).is_file():
            store.library.set_seed(str(folder), paper.path, seed)
            return paper
    check_cancel(cancel)
    if source is None:
        from papercraft.preview_pdf import prepare_preview  # preview_pdf imports this module

        try:
            source = Path(
                prepare_preview(
                    work,
                    store,
                    cancel,
                    download=lambda url, path, cancel: download_pdf(url, path, cancel, client),
                )
            )
        except DiscoveryError:
            path = next(path for path in pdf_names(work, folder) if not path.exists())
            missing = Paper(
                str(path),
                work.title,
                work.authors,
                work.year,
                work.abstract,
                status="missing",
                detail="No PDF was found online. Find the PDF yourself, then choose it here.",
                doi=work.doi,
            )
            store.register_import(str(folder), missing, work.doi, seed)
            return store.library.get(missing.path)
    handle, temp_name = tempfile.mkstemp(prefix=".papercraft-", suffix=".part", dir=folder)
    os.close(handle)
    temporary = Path(temp_name)
    destination = None
    created = False
    registered = False
    try:
        # A user's local PDF may already be in the folder; do not duplicate it.
        source = source.resolve(strict=True)
        with source.open("rb") as incoming, temporary.open("wb") as outgoing:
            copy_pdf(incoming, outgoing, cancel)
        check_cancel(cancel)
        with temporary.open("rb") as incoming:
            if not incoming.read(1024).lstrip().startswith(b"%PDF-"):
                raise DiscoveryError("The source returned a web page or another file, not a PDF.")
        extracted = extract_paper(temporary)
        if extracted.status in {"error", "locked"} or not extracted.pages:
            raise DiscoveryError("This PDF could not be read. Choose a valid, unlocked copy.")
        check_cancel(cancel)
        if source.is_relative_to(folder) and source.suffix.casefold() == ".pdf":
            destination = source
        else:
            for destination in [target] if target else pdf_names(work, folder):
                try:
                    output = destination.open("xb")
                except FileExistsError:
                    continue
                created = True
                with output, temporary.open("rb") as incoming:
                    copy_pdf(incoming, output, cancel)
                break
            else:
                raise DiscoveryError("Could not choose an unused PDF filename.")
        check_cancel(cancel)
        paper = extract_paper(destination)
        if paper.status in {"error", "locked"} or not paper.pages:
            raise DiscoveryError("The imported PDF could not be indexed.")
        # Keep the PDF's real metadata; DOI identity is stored separately from reader state.
        store.register_import(str(folder), paper, work.doi, seed)
        registered = True
        return store.library.get(paper.path) or paper
    except Exception:
        if created and not registered and destination is not None:
            destination.unlink(missing_ok=True)
        raise
    finally:
        temporary.unlink(missing_ok=True)
