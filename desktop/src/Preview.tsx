import pdfjsLib from './pdfjs';
import { EventBus, LinkTarget, PDFFindController, PDFLinkService, PDFViewer } from 'pdfjs-dist/web/pdf_viewer.mjs';
import 'pdfjs-dist/web/pdf_viewer.css';
import { useEffect, useRef, useState } from 'react';
import { BookOpen, ChevronDown, ChevronLeft, ChevronRight, ChevronUp, ExternalLink, FileUp, Layers3, Loader, Minus, Plus, Search, Sprout, X } from 'lucide-react';
import { bridge, isCancelled, start, type Running } from './api';
import { fail, openPaper, toast } from './actions';
import { store } from './store';
import type { Reference } from './types';
import { ask, Btn, MenuItem, openMenu, showModal } from './ui';

const asset = (folder: string) => new URL(`pdfjs/${folder}`, document.baseURI).href;

function PdfView({ path, startPage }: { path: string; startPage: number }) {
  const container = useRef<HTMLDivElement>(null);
  const viewerRef = useRef<any>(null);
  const busRef = useRef<any>(null);
  const [page, setPage] = useState(1);
  const [pages, setPages] = useState(0);
  const [scale, setScale] = useState(1);
  const [finding, setFinding] = useState(false);
  const [query, setQuery] = useState('');
  const [matches, setMatches] = useState({ current: 0, total: 0 });
  const [error, setError] = useState('');

  useEffect(() => {
    const el = container.current!;
    const eventBus = new EventBus();
    const linkService = new PDFLinkService({ eventBus, externalLinkTarget: LinkTarget.BLANK });
    const findController = new PDFFindController({ eventBus, linkService });
    const viewer = new PDFViewer({ container: el, eventBus, linkService, findController, removePageBorders: true } as any);
    linkService.setViewer(viewer);
    viewerRef.current = viewer;
    busRef.current = eventBus;
    eventBus.on('pagesinit', () => {
      viewer.currentScaleValue = 'page-width';
      if (startPage > 1 && startPage <= viewer.pagesCount) viewer.currentPageNumber = startPage;
    });
    eventBus.on('pagechanging', ({ pageNumber }: { pageNumber: number }) => setPage(pageNumber));
    eventBus.on('scalechanging', ({ scale: value }: { scale: number }) => setScale(value));
    eventBus.on('updatefindmatchescount', ({ matchesCount }: any) => setMatches(matchesCount));
    eventBus.on('updatefindcontrolstate', ({ matchesCount }: any) => matchesCount && setMatches(matchesCount));
    let doc: any = null;
    let cancelled = false;
    bridge
      .readPdf(path)
      .then((data) =>
        pdfjsLib.getDocument({
          data,
          cMapUrl: asset('cmaps/'),
          cMapPacked: true,
          standardFontDataUrl: asset('standard_fonts/'),
          wasmUrl: asset('wasm/'),
          iccUrl: asset('iccs/'),
          isEvalSupported: false,
        } as any).promise,
      )
      .then((loaded) => {
        if (cancelled) return loaded.loadingTask.destroy();
        doc = loaded;
        setPages(loaded.numPages);
        viewer.setDocument(loaded);
        linkService.setDocument(loaded);
      })
      .catch((err) => setError(err instanceof Error ? err.message : String(err)));
    const refit = new ResizeObserver(() => {
      if (viewer.pdfDocument && ['page-width', 'page-fit'].includes(viewer.currentScaleValue)) viewer.currentScaleValue = viewer.currentScaleValue;
    });
    refit.observe(el);
    return () => {
      cancelled = true;
      refit.disconnect();
      viewer.setDocument(null);
      doc?.loadingTask.destroy();
    };
  }, [path, startPage]);

  const find = (type: '' | 'again', previous = false, text = query) =>
    busRef.current?.dispatch('find', {
      source: null,
      type,
      query: text,
      caseSensitive: false,
      entireWord: false,
      highlightAll: true,
      findPrevious: previous,
      matchDiacritics: false,
    });
  const viewer = viewerRef.current;
  return (
    <div className="reader" style={{ minHeight: 0 }}>
      <div className="reader-tools">
        <Btn variant="icon" tip="Previous page" disabled={page <= 1} onClick={() => viewer && (viewer.currentPageNumber = page - 1)}>
          <ChevronLeft size={17} />
        </Btn>
        <span>
          {page} / {pages || '–'}
        </span>
        <Btn variant="icon" tip="Next page" disabled={page >= pages} onClick={() => viewer && (viewer.currentPageNumber = page + 1)}>
          <ChevronRight size={17} />
        </Btn>
        <span className="divider" />
        <Btn variant="icon" tip="Zoom out" onClick={() => viewer?.decreaseScale()}>
          <Minus size={15} />
        </Btn>
        <Btn tip="Fit width" onClick={() => viewer && (viewer.currentScaleValue = 'page-width')}>
          {Math.round(scale * 100)}%
        </Btn>
        <Btn variant="icon" tip="Zoom in" onClick={() => viewer?.increaseScale()}>
          <Plus size={15} />
        </Btn>
        <div className="grow" />
        {finding ? (
          <>
            <label className="field" style={{ width: 220 }}>
              <Search size={14} />
              <input
                autoFocus
                placeholder="Find in PDF"
                value={query}
                onChange={(e) => {
                  setQuery(e.target.value);
                  find('', false, e.target.value);
                }}
                onKeyDown={(e) => {
                  if (e.key === 'Enter') find('again', e.shiftKey);
                  if (e.key === 'Escape') {
                    e.stopPropagation();
                    setFinding(false);
                  }
                }}
              />
            </label>
            <span className="tiny">{query ? (matches.total ? `${matches.current} of ${matches.total}` : 'No matches') : ''}</span>
            <Btn variant="icon" tip="Previous match" onClick={() => find('again', true)}>
              <ChevronUp size={16} />
            </Btn>
            <Btn variant="icon" tip="Next match" onClick={() => find('again')}>
              <ChevronDown size={16} />
            </Btn>
          </>
        ) : (
          <Btn variant="icon" tip="Find in PDF" onClick={() => setFinding(true)}>
            <Search size={16} />
          </Btn>
        )}
      </div>
      <div className="viewer-wrap">
        <div ref={container} className="viewer">
          <div className="pdfViewer" />
        </div>
        {error && (
          <div className="empty" style={{ position: 'absolute', inset: 0 }}>
            {error}
          </div>
        )}
      </div>
    </div>
  );
}

function Details({ paper }: { paper: Reference }) {
  return (
    <div className="scroll">
      <div className="content col" style={{ maxWidth: 760, gap: 12 }}>
        <h2 className="selectable">{paper.title}</h2>
        {paper.authors && <div className="sub selectable">{paper.authors.split(';').join(', ')}</div>}
        <small>{[paper.venue, paper.year, paper.publisher].filter(Boolean).join(' · ') || 'Venue unknown'}</small>
        {paper.doi && (
          <small className="selectable">
            DOI <code>{paper.doi}</code>
          </small>
        )}
        <h3>Abstract</h3>
        <p className="selectable" style={{ fontSize: 15, lineHeight: 1.7 }}>
          {paper.abstract || 'No abstract available.'}
        </p>
        {paper.citation && (
          <>
            <b style={{ fontSize: 13 }}>Original citation</b>
            <p className="tiny selectable">{paper.citation}</p>
          </>
        )}
        {paper.source && <span className="tiny">Metadata from {paper.source}.</span>}
      </div>
    </div>
  );
}

const pageUrl = (paper: Reference) => (paper.doi ? `https://doi.org/${paper.doi}` : paper.landing_url || paper.preview_url || '');

async function add(paper: Reference, seed: boolean, source?: string) {
  try {
    toast(`Adding “${paper.title.slice(0, 60)}” as a ${seed ? 'Seed' : 'Survey'} paper…`);
    const running = await start<{ path: string; missing: boolean }>('paper.import', { paper, seed, source });
    const result = await running.done;
    toast(
      result.missing
        ? 'Added without a PDF. Choose it from the paper’s overview.'
        : `Added to your folder as a ${seed ? 'Seed' : 'Survey'} paper.`,
      { label: 'Open', run: () => openPaper(result.path) },
      7000,
    );
    return true;
  } catch (error) {
    fail(error);
    return false;
  }
}

function PreviewBody({ paper, local, close, startPage }: { paper: Reference; local?: string; close: () => void; startPage: number }) {
  const [tab, setTab] = useState<'pdf' | 'details'>('pdf');
  const [path, setPath] = useState('');
  const [status, setStatus] = useState('Finding an available PDF…');
  const [failed, setFailed] = useState('');
  const job = useRef<Running<string> | null>(null);

  useEffect(() => {
    if (local) {
      if (store.get().byPath.get(local)?.status !== 'missing') return setPath(local);
      setFailed('This paper has no PDF yet. Open it in your library to find one.');
      return setTab('details');
    }
    let active = true;
    start<string>('paper.preview', { paper }, (progress) => progress.message && setStatus(progress.message))
      .then((running) => {
        job.current = running;
        return running.done;
      })
      .then((found) => active && setPath(found))
      .catch((error) => {
        if (!active) return;
        setFailed(isCancelled(error) ? 'Download cancelled.' : (error as Error).message);
        setTab('details');
      });
    return () => {
      active = false;
      job.current?.cancel();
    };
  }, [paper, local]);

  const chooseLocal = async () => {
    const [file] = await bridge.choosePdfs({ multiple: false, title: `Choose the PDF for “${paper.title}”` });
    if (!file) return;
    const shelf = await ask({
      title: 'Add this PDF to your folder',
      body: 'Seed papers are mapped in Explore. Survey papers are kept for your review.',
      actions: [
        { label: 'Survey paper', value: 'survey' },
        { label: 'Seed paper', value: 'seed', primary: true },
      ],
    });
    if (shelf && (await add(paper, shelf === 'seed', file))) close();
  };

  return (
    <div className="preview">
      <div className="panel-title" style={{ paddingLeft: 20 }}>
        <div className="col" style={{ gap: 0, minWidth: 0 }}>
          <b className="ellipsis">{paper.title}</b>
          <span className="tiny">Preview · {local ? 'in' : 'not in'} your library</span>
        </div>
        <div className="flex">
          <div className="group">
            <Btn className={tab === 'pdf' ? 'current' : ''} disabled={!path} onClick={() => setTab('pdf')}>
              PDF
            </Btn>
            <Btn className={tab === 'details' ? 'current' : ''} onClick={() => setTab('details')}>
              Abstract and details
            </Btn>
          </div>
          <Btn variant="icon" tip="Close preview" onClick={close}>
            <X size={18} />
          </Btn>
        </div>
      </div>
      {!path && !failed && (
        <div className="banner">
          <Loader size={14} className="spin" />
          <span className="grow">{status}</span>
          <Btn onClick={() => job.current?.cancel()}>Cancel</Btn>
        </div>
      )}
      {failed && <div className="banner">{failed}</div>}
      <div className="split" style={{ minHeight: 0 }}>
        {tab === 'pdf' && path ? <PdfView path={path} startPage={startPage} /> : <Details paper={paper} />}
      </div>
      <div className="row" style={{ padding: '10px 16px', borderTop: '1px solid var(--line)' }}>
        <div className="flex">
          {pageUrl(paper) && (
            <Btn onClick={() => bridge.openExternal(pageUrl(paper))}>
              <ExternalLink size={14} />
              Open paper page
            </Btn>
          )}
          {!local && (
            <Btn onClick={chooseLocal}>
              <FileUp size={14} />
              Choose local PDF…
            </Btn>
          )}
        </div>
        {local ? (
          <Btn
            variant="primary"
            onClick={() => {
              close();
              openPaper(local);
            }}
          >
            <BookOpen size={15} />
            Open in library
          </Btn>
        ) : (
          <Btn
            variant="primary"
            onClick={(e) =>
              openMenu(
                e.currentTarget,
                () => (
                  <>
                    <div className="label">Add to your folder as</div>
                    <MenuItem icon={<Sprout size={15} />} onClick={() => add(paper, true, path || undefined).then((ok) => ok && close())}>
                      Seed paper — map its references
                    </MenuItem>
                    <MenuItem icon={<Layers3 size={15} />} onClick={() => add(paper, false, path || undefined).then((ok) => ok && close())}>
                      Survey paper — keep for the review
                    </MenuItem>
                  </>
                ),
                'end',
              )
            }
          >
            <Plus size={15} />
            Add to library
          </Btn>
        )}
      </div>
    </div>
  );
}

export function openPreview(paper: Reference, startPage = 1, previewLocal = false) {
  const { byPath } = store.get();
  const linked = paper.local_paths.filter((p) => byPath.has(p));
  const local = linked.find((p) => byPath.get(p)!.status !== 'missing') ?? linked[0];
  if (local && !previewLocal) return openPaper(local, 'reader');
  showModal((close) => <PreviewBody paper={paper} local={local} startPage={startPage} close={() => close()} />, { size: 'full' });
}

export default openPreview;
