import pdfjsLib from './pdfjs';
import { EventBus, LinkTarget, PDFFindController, PDFLinkService, PDFViewer } from 'pdfjs-dist/web/pdf_viewer.mjs';
import 'pdfjs-dist/web/pdf_viewer.css';
import { useCallback, useEffect, useRef, useState } from 'react';
import {
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  ChevronUp,
  Copy,
  Eraser,
  FileSearch,
  Highlighter,
  Loader,
  MessageSquarePlus,
  Minus,
  MousePointer2,
  PanelRightOpen,
  PenTool,
  Plus,
  Redo2,
  Save,
  Search,
  Undo2,
  X,
} from 'lucide-react';
import { bridge, call } from './api';
import { addToChat, fail, toast } from './actions';
import { askInSideChat } from './Chat';
import { store, useApp } from './store';
import type { Mark } from './types';
import { Btn, MenuItem, openMenu, prompt, useDebounced } from './ui';
import { findPdf } from './Overview';

type Tool = 'select' | 'pen' | 'highlight' | 'erase';
type Op = { add: Mark } | { remove: Mark; index: number };

const PEN_COLORS = ['#245ace', '#1d2026', '#d63b3b', '#16815d'];
const HIGHLIGHT_COLORS = ['#ffd32d', '#7ee0a1', '#ff9ec4', '#8ccaff'];
const ZOOMS = [0.5, 0.75, 1, 1.25, 1.5, 2, 3];
const SVG = 'http://www.w3.org/2000/svg';

interface Opened {
  view: string;
  marks: Mark[];
  readOnly: string;
  draft: Mark[] | null;
  draftError: string;
}

// The worker resolves relative URLs against its own script, so pass absolute ones.
const asset = (folder: string) => new URL(`pdfjs/${folder}`, document.baseURI).href;

// Leaving a PDF (draft, then close) and a recovery save finish before that PDF opens again.
const pathTasks = new Map<string, Promise<unknown>>();
function afterPath(path: string, task: () => Promise<unknown>) {
  const next = (pathTasks.get(path) ?? Promise.resolve()).then(task, task);
  pathTasks.set(path, next.catch(() => {}));
  return next;
}

const newId = () => 'papercraft-' + crypto.randomUUID().replace(/-/g, '');

function pageSize(pageView: any) {
  const vp = pageView.viewport;
  return { w: vp.width / vp.scale, h: vp.height / vp.scale };
}

function markElement(mark: Mark) {
  if (mark.kind === 'ink') {
    const el = document.createElementNS(SVG, 'path');
    el.setAttribute(
      'd',
      mark.paths
        .map((path) => {
          const pts = path.length === 1 ? [path[0], [path[0][0] + 0.01, path[0][1]]] : path;
          return 'M' + pts.map(([x, y]) => `${x.toFixed(2)} ${y.toFixed(2)}`).join('L');
        })
        .join(''),
    );
    el.setAttribute('fill', 'none');
    el.setAttribute('stroke', mark.color);
    el.setAttribute('stroke-width', String(mark.width));
    el.setAttribute('stroke-linecap', 'round');
    el.setAttribute('stroke-linejoin', 'round');
    el.setAttribute('opacity', String(mark.opacity));
    if (mark.opacity < 1) el.setAttribute('class', 'hl');
    el.dataset.id = mark.id;
    return el;
  }
  const el = document.createElementNS(SVG, 'path');
  el.setAttribute('d', mark.quads.map((q) => 'M' + q.map(([x, y]) => `${x.toFixed(2)} ${y.toFixed(2)}`).join('L') + 'Z').join(''));
  el.setAttribute('fill', mark.color);
  el.setAttribute('opacity', String(mark.opacity));
  el.setAttribute('class', 'hl');
  el.dataset.id = mark.id;
  return el;
}

export default function Reader() {
  const path = useApp((s) => s.paper);
  const paper = useApp((s) => s.byPath.get(s.paper));
  const jump = useApp((s) => s.jump);
  const container = useRef<HTMLDivElement>(null);
  const viewerRef = useRef<any>(null);
  const busRef = useRef<any>(null);
  const docRef = useRef<any>(null);
  const marksRef = useRef<Mark[]>([]);
  const undoRef = useRef<Op[]>([]);
  const redoRef = useRef<Op[]>([]);
  const [, setVersion] = useState(0);
  const [opened, setOpened] = useState<Opened | null>(null);
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(true);
  const [page, setPage] = useState(1);
  const [pages, setPages] = useState(0);
  const [scale, setScale] = useState(1);
  const [tool, setTool] = useState<Tool>('select');
  const [penColor, setPenColor] = useState(PEN_COLORS[0]);
  const [penWidth, setPenWidth] = useState(1.6);
  const [hlColor, setHlColor] = useState(HIGHLIGHT_COLORS[0]);
  const [hlFree, setHlFree] = useState(false);
  const [dirty, setDirty] = useState(false);
  const [saving, setSaving] = useState(false);
  const [finding, setFinding] = useState(false);
  const [findText, setFindText] = useState('');
  const [matches, setMatches] = useState({ current: 0, total: 0 });
  const [selection, setSelection] = useState<{ x: number; y: number; text: string; page: number } | null>(null);
  const [draft, setDraft] = useState<Mark[] | null>(null);
  const toolRef = useRef(tool);
  toolRef.current = tool;
  const dirtyRef = useRef(dirty);
  dirtyRef.current = dirty;
  const savingRef = useRef(false);
  const styleRef = useRef({ penColor, penWidth, hlColor, hlFree });
  styleRef.current = { penColor, penWidth, hlColor, hlFree };
  const pendingJump = useRef<{ path: string; page: number } | null>(null);
  // The path whose document is in the viewer; the previous PDF stays loaded while the next opens.
  const loadedPath = useRef('');
  const loadingPath = useRef('');
  const [loaded, setLoaded] = useState('');
  const passwordRef = useRef('');

  const bump = () => setVersion((v) => v + 1);

  const paint = useCallback((pageNumber?: number) => {
    const viewer = viewerRef.current;
    if (!viewer?.pdfDocument) return;
    const targets = pageNumber ? [pageNumber] : Array.from({ length: viewer.pagesCount }, (_, i) => i + 1);
    for (const number of targets) {
      const pageView = viewer.getPageView(number - 1);
      if (!pageView?.div) continue;
      let layer = pageView.div.querySelector(':scope > svg.ink-layer') as SVGSVGElement | null;
      if (!layer) {
        layer = document.createElementNS(SVG, 'svg') as SVGSVGElement;
        layer.classList.add('ink-layer');
        layer.dataset.page = String(number - 1);
        pageView.div.appendChild(layer);
      }
      const { w, h } = pageSize(pageView);
      layer.setAttribute('viewBox', `0 0 ${w} ${h}`);
      layer.setAttribute('preserveAspectRatio', 'none');
      layer.replaceChildren(...marksRef.current.filter((m) => m.page === number - 1).map(markElement));
    }
  }, []);

  const pathRef = useRef(path);
  pathRef.current = path;
  const saveDraft = useDebounced(
    (target: string, marks: Mark[]) =>
      call('pdf.draft', { path: target, marks }).then(
        () => true,
        () => false,
      ),
    800,
  );

  const apply = useCallback(
    (op: Op, record = true) => {
      if (savingRef.current) return;
      const marks = marksRef.current;
      if ('add' in op) marksRef.current = [...marks, op.add];
      else marksRef.current = marks.filter((m) => m.id !== op.remove.id);
      if (record) {
        undoRef.current.push(op);
        redoRef.current = [];
      }
      const pageIndex = 'add' in op ? op.add.page : op.remove.page;
      paint(pageIndex + 1);
      setDirty(true);
      saveDraft(pathRef.current, marksRef.current);
      bump();
    },
    [paint, saveDraft],
  );

  const undo = useCallback(() => {
    if (savingRef.current) return;
    const op = undoRef.current.pop();
    if (!op) return;
    if ('add' in op) {
      marksRef.current = marksRef.current.filter((m) => m.id !== op.add.id);
      paint(op.add.page + 1);
    } else {
      const next = [...marksRef.current];
      next.splice(Math.min(op.index, next.length), 0, op.remove);
      marksRef.current = next;
      paint(op.remove.page + 1);
    }
    redoRef.current.push(op);
    setDirty(true);
    saveDraft(pathRef.current, marksRef.current);
    bump();
  }, [paint, saveDraft]);

  const redo = useCallback(() => {
    if (savingRef.current) return;
    const op = redoRef.current.pop();
    if (!op) return;
    apply(op, false);
    undoRef.current.push(op);
  }, [apply]);

  // ---- viewer lifecycle ----
  useEffect(() => {
    const el = container.current!;
    const eventBus = new EventBus();
    const linkService = new PDFLinkService({ eventBus, externalLinkTarget: LinkTarget.BLANK });
    const findController = new PDFFindController({ eventBus, linkService });
    const viewer = new PDFViewer({
      container: el,
      eventBus,
      linkService,
      findController,
      removePageBorders: true,
      textLayerMode: 1,
      enableHWA: true,
    } as any);
    linkService.setViewer(viewer);
    viewerRef.current = viewer;
    busRef.current = eventBus;
    eventBus.on('pagesinit', () => {
      viewer.currentScaleValue = localStorage.getItem('readerZoom') || 'page-width';
      const target = pendingJump.current;
      if (target?.path === loadingPath.current) {
        pendingJump.current = null;
        if (target.page > 1) viewer.currentPageNumber = Math.min(target.page, viewer.pagesCount);
      }
      setPage(viewer.currentPageNumber);
      store.set({ readerPage: viewer.currentPageNumber });
      loadedPath.current = loadingPath.current;
      setLoaded(loadingPath.current);
    });
    eventBus.on('pagerendered', ({ pageNumber }: { pageNumber: number }) => paint(pageNumber));
    eventBus.on('pagechanging', ({ pageNumber }: { pageNumber: number }) => {
      setPage(pageNumber);
      store.set({ readerPage: pageNumber });
    });
    eventBus.on('scalechanging', ({ scale: value }: { scale: number }) => setScale(value));
    eventBus.on('updatefindmatchescount', ({ matchesCount }: any) => setMatches(matchesCount));
    eventBus.on('updatefindcontrolstate', ({ matchesCount }: any) => matchesCount && setMatches(matchesCount));
    const wheel = (e: WheelEvent) => {
      if (!e.ctrlKey && !e.metaKey) return;
      e.preventDefault();
      viewer.updateScale({ steps: e.deltaY < 0 ? 1 : -1, origin: [e.clientX, e.clientY] });
      localStorage.setItem('readerZoom', String(viewer.currentScale));
    };
    el.addEventListener('wheel', wheel, { passive: false });
    let frame = 0;
    let width = el.clientWidth;
    const refit = new ResizeObserver(() => {
      if (Math.abs(el.clientWidth - width) < 2) return;
      width = el.clientWidth;
      cancelAnimationFrame(frame);
      frame = requestAnimationFrame(() => {
        const preset = viewer.currentScaleValue;
        if (viewer.pdfDocument && ['page-width', 'page-fit', 'auto'].includes(preset)) viewer.currentScaleValue = preset;
      });
    });
    refit.observe(el);
    return () => {
      refit.disconnect();
      cancelAnimationFrame(frame);
      el.removeEventListener('wheel', wheel);
      viewer.setDocument(null);
      docRef.current?.loadingTask.destroy();
      viewerRef.current = null;
    };
  }, [paint]);

  const load = useCallback(
    async (target: string, keepPosition = false) => {
      const viewer = viewerRef.current;
      setLoading(true);
      setError('');
      const position = keepPosition ? viewer.currentPageNumber : null;
      try {
        let info: Opened;
        try {
          await pathTasks.get(target);
          info = await call<Opened>('pdf.open', { path: target, password: passwordRef.current });
        } catch (err) {
          if (!/password/i.test(String((err as Error).message))) throw err;
          const value = await prompt({
            title: 'This PDF is password protected',
            label: 'Password',
            ok: 'Unlock',
            validate: (v) => (v ? '' : 'Enter the password.'),
          });
          if (!value) throw new Error('This PDF is locked.');
          passwordRef.current = value;
          info = await call<Opened>('pdf.open', { path: target, password: value });
        }
        const data = await bridge.readPdf(info.view);
        const doc = await pdfjsLib.getDocument({
          data,
          password: passwordRef.current || undefined,
          cMapUrl: asset('cmaps/'),
          cMapPacked: true,
          standardFontDataUrl: asset('standard_fonts/'),
          wasmUrl: asset('wasm/'),
          iccUrl: asset('iccs/'),
          isEvalSupported: false,
        } as any).promise;
        if (store.get().paper !== target || !viewerRef.current) return doc.loadingTask.destroy();
        const previous = docRef.current;
        docRef.current = doc;
        marksRef.current = info.marks;
        undoRef.current = [];
        redoRef.current = [];
        setDirty(false);
        setOpened(info);
        setDraft(info.draft && JSON.stringify(info.draft) !== JSON.stringify(info.marks) ? info.draft : null);
        setPages(doc.numPages);
        const remembered = store.get().byPath.get(target)?.page ?? 0;
        const jumped = store.get().jump?.path === target ? store.get().jump!.page : 0;
        if (jumped) store.set({ jump: null });
        const wanted = jumped || remembered + 1;
        pendingJump.current = position
          ? { path: target, page: position }
          : pendingJump.current?.path === target
            ? pendingJump.current
            : { path: target, page: wanted };
        loadedPath.current = '';
        loadingPath.current = target;
        viewer.setDocument(doc);
        viewer.linkService.setDocument(doc);
        previous?.loadingTask.destroy();
      } catch (err) {
        setError(err instanceof Error ? err.message : String(err));
      } finally {
        setLoading(false);
      }
    },
    [],
  );

  useEffect(() => {
    passwordRef.current = '';
    pendingJump.current = null;
    setFinding(false);
    setSelection(null);
    if (paper?.status === 'missing') {
      setLoading(false);
      setError('This paper has no PDF yet.');
      return;
    }
    load(path);
    const current = path;
    return () => {
      const dirty = dirtyRef.current;
      const drafted = saveDraft.flush();
      afterPath(current, async () => {
        const kept = await drafted;
        await call('pdf.close', { path: current }).catch(() => {});
        if (!dirty) return;
        if (kept === false) return toast('Unsaved annotations could not be kept. Reopen the PDF to redo and save them.');
        toast('Unsaved annotations were kept as a recovery draft.', {
          label: 'Save now',
          run: () => {
            const s = store.get();
            // The reopened reader holds its own copy; it offers to restore the draft and saves itself.
            if (s.view === 'reader' && s.paper === current) return toast('This PDF is open. Restore the draft and use Save in the reader.');
            afterPath(current, () => call('pdf.saveDraft', { path: current })).then(() => toast('Annotations saved'), fail);
          },
        });
      });
    };
  }, [path]); // eslint-disable-line react-hooks/exhaustive-deps

  // Remember the reading position.
  const remember = useDebounced(
    (target: string, number: number) => call('library.setPage', { path: target, page: number - 1 }).catch(() => {}),
    600,
  );
  useEffect(() => {
    if (loaded !== path) return;
    remember(path, page);
    store.set((s) => ({
      papers: s.papers.map((p) => (p.path === path && p.page !== page - 1 ? { ...p, page: page - 1 } : p)),
      recent: s.recent[0] === path ? s.recent : [path, ...s.recent.filter((p) => p !== path)],
    }));
  }, [page, loaded, path, remember]);

  useEffect(() => {
    if (!jump || jump.path !== path) return;
    const viewer = viewerRef.current;
    if (viewer?.pdfDocument && loadedPath.current === path) viewer.currentPageNumber = Math.max(1, Math.min(jump.page, viewer.pagesCount));
    else pendingJump.current = { path, page: jump.page };
    store.set({ jump: null });
  }, [jump, path]);

  // ---- drawing ----
  useEffect(() => {
    const el = container.current!;
    let live: { mark: Mark; node: SVGPathElement; layer: SVGSVGElement; rect: DOMRect; w: number; h: number } | null = null;
    const pointIn = (e: PointerEvent, rect: DOMRect, w: number, h: number): [number, number] => [
      ((e.clientX - rect.left) / rect.width) * w,
      ((e.clientY - rect.top) / rect.height) * h,
    ];
    const eraseAt = (x: number, y: number) => {
      const hit = document.elementFromPoint(x, y) as SVGElement | null;
      const id = hit?.dataset?.id;
      if (!id) return;
      const index = marksRef.current.findIndex((m) => m.id === id);
      if (index >= 0) apply({ remove: marksRef.current[index], index });
    };
    const down = (e: PointerEvent) => {
      const layer = (e.target as Element).closest?.('svg.ink-layer') as SVGSVGElement | null;
      const current = toolRef.current;
      if (!layer || e.button !== 0 || savingRef.current || current === 'select' || (current === 'highlight' && !styleRef.current.hlFree)) return;
      e.preventDefault();
      if (current === 'erase') {
        eraseAt(e.clientX, e.clientY);
        layer.setPointerCapture(e.pointerId);
        return;
      }
      const viewBox = layer.viewBox.baseVal;
      const rect = layer.getBoundingClientRect();
      const { penColor: pc, penWidth: pw, hlColor: hc } = styleRef.current;
      const highlight = current === 'highlight';
      const mark: Mark = {
        id: newId(),
        page: Number(layer.dataset.page),
        kind: 'ink',
        color: highlight ? hc : pc,
        width: highlight ? 12 : pw,
        opacity: highlight ? 0.45 : 1,
        paths: [[pointIn(e, rect, viewBox.width, viewBox.height)]],
        quads: [],
      };
      const node = markElement(mark) as SVGPathElement;
      layer.appendChild(node);
      layer.setPointerCapture(e.pointerId);
      live = { mark, node, layer, rect, w: viewBox.width, h: viewBox.height };
    };
    const move = (e: PointerEvent) => {
      if (toolRef.current === 'erase' && e.buttons === 1) return eraseAt(e.clientX, e.clientY);
      if (!live) return;
      const events = e.getCoalescedEvents?.() ?? [e];
      const path = live.mark.paths[0];
      for (const ev of events) path.push(pointIn(ev, live.rect, live.w, live.h));
      live.node.setAttribute('d', 'M' + path.map(([x, y]) => `${x.toFixed(2)} ${y.toFixed(2)}`).join('L'));
    };
    const up = () => {
      if (!live) return;
      const { mark, node } = live;
      live = null;
      node.remove();
      mark.paths = [mark.paths[0].filter((p, i, all) => i === 0 || Math.hypot(p[0] - all[i - 1][0], p[1] - all[i - 1][1]) > 0.25)];
      apply({ add: mark });
    };
    el.addEventListener('pointerdown', down);
    el.addEventListener('pointermove', move);
    el.addEventListener('pointerup', up);
    el.addEventListener('pointercancel', up);
    return () => {
      el.removeEventListener('pointerdown', down);
      el.removeEventListener('pointermove', move);
      el.removeEventListener('pointerup', up);
      el.removeEventListener('pointercancel', up);
    };
  }, [apply]);

  // ---- selection, text highlights ----
  const highlightSelection = useCallback(() => {
    const viewer = viewerRef.current;
    const sel = window.getSelection();
    if (!viewer || !sel || sel.isCollapsed) return false;
    const range = sel.getRangeAt(0);
    const rects = [...range.getClientRects()].filter((r) => r.width > 1 && r.height > 1);
    const byPage = new Map<number, [number, number][][]>();
    for (let i = 0; i < viewer.pagesCount; i++) {
      const pageView = viewer.getPageView(i);
      const box = pageView?.div?.getBoundingClientRect();
      if (!box || box.bottom < 0 || box.top > window.innerHeight) continue;
      const { w, h } = pageSize(pageView);
      for (const r of rects) {
        const cx = r.left + r.width / 2;
        const cy = r.top + r.height / 2;
        if (cx < box.left || cx > box.right || cy < box.top || cy > box.bottom) continue;
        const x1 = ((r.left - box.left) / box.width) * w;
        const x2 = ((r.right - box.left) / box.width) * w;
        const y1 = ((r.top - box.top) / box.height) * h;
        const y2 = ((r.bottom - box.top) / box.height) * h;
        if (!byPage.has(i)) byPage.set(i, []);
        byPage.get(i)!.push([
          [x1, y1],
          [x2, y1],
          [x2, y2],
          [x1, y2],
        ]);
      }
    }
    if (!byPage.size) return false;
    for (const [pageIndex, quads] of byPage) {
      apply({
        add: {
          id: newId(),
          page: pageIndex,
          kind: 'highlight',
          color: styleRef.current.hlColor,
          width: 1,
          opacity: 0.45,
          paths: [],
          quads,
        },
      });
    }
    sel.removeAllRanges();
    return true;
  }, [apply]);

  useEffect(() => {
    const el = container.current!;
    const up = (e: MouseEvent) => {
      setTimeout(() => {
        const sel = window.getSelection();
        const text = sel?.toString().trim() ?? '';
        if (!sel || !text || !el.contains(sel.anchorNode)) return setSelection(null);
        if (toolRef.current === 'highlight' && !styleRef.current.hlFree) {
          highlightSelection();
          return setSelection(null);
        }
        const pageEl = (sel.anchorNode?.parentElement as HTMLElement | null)?.closest('.page') as HTMLElement | null;
        const rect = sel.getRangeAt(0).getBoundingClientRect();
        setSelection({
          x: Math.min(window.innerWidth - 300, Math.max(8, e.clientX - 120)),
          y: rect.bottom + 8 > window.innerHeight - 60 ? rect.top - 48 : rect.bottom + 8,
          text,
          page: Number(pageEl?.dataset.pageNumber ?? 1),
        });
      }, 0);
    };
    const down = (e: MouseEvent) => {
      if (!(e.target as Element).closest('.selection-pop')) setSelection(null);
    };
    el.addEventListener('mouseup', up);
    document.addEventListener('mousedown', down);
    return () => {
      el.removeEventListener('mouseup', up);
      document.removeEventListener('mousedown', down);
    };
  }, [highlightSelection]);

  // ---- saving ----
  const save = useCallback(
    async (target?: string) => {
      if (!opened || savingRef.current) return;
      savingRef.current = true;
      setSaving(true);
      try {
        const result = await call<Opened & { copy?: string }>('pdf.save', { path, marks: marksRef.current, target });
        if (result.copy) toast('Saved a copy with your annotations');
        else {
          undoRef.current = [];
          redoRef.current = [];
          setDirty(false);
          toast('Annotations saved into the PDF');
          await load(path, true);
        }
      } catch (err) {
        fail(err);
      } finally {
        savingRef.current = false;
        setSaving(false);
      }
    },
    [opened, path, load],
  );

  const saveCopy = async () => {
    const target = await bridge.saveFile({
      title: 'Save a copy with annotations',
      defaultPath: path.replace(/\.pdf$/i, ' (annotated).pdf'),
      extension: 'pdf',
      name: 'PDF document',
    });
    if (target) save(target);
  };

  // ---- find ----
  const find = (type: '' | 'again', previous = false, query = findText) => {
    busRef.current?.dispatch('find', {
      source: null,
      type,
      query,
      caseSensitive: false,
      entireWord: false,
      highlightAll: true,
      findPrevious: previous,
      matchDiacritics: false,
    });
  };
  const closeFind = () => {
    setFinding(false);
    setFindText('');
    busRef.current?.dispatch('findbarclose', { source: null });
  };

  // ---- keyboard ----
  useEffect(() => {
    const key = (e: KeyboardEvent) => {
      const mod = e.ctrlKey || e.metaKey;
      const k = e.key.toLowerCase();
      const typing = (e.target as HTMLElement).matches('input, textarea, select');
      const viewer = viewerRef.current;
      if (mod && k === 'f') {
        e.preventDefault();
        setFinding(true);
        setTimeout(() => (document.getElementById('find-input') as HTMLInputElement | null)?.select(), 0);
      } else if (mod && k === 's') {
        e.preventDefault();
        if (e.shiftKey) saveCopy();
        else save();
      } else if (typing) return;
      else if (mod && k === 'z') {
        e.preventDefault();
        if (e.shiftKey) redo();
        else undo();
      } else if (mod && k === 'y') {
        e.preventDefault();
        redo();
      } else if (!mod && !e.altKey && opened && !opened.readOnly && ['p', 'h', 'e', 'v'].includes(k)) {
        setTool(({ p: 'pen', h: 'highlight', e: 'erase', v: 'select' } as const)[k as 'p']);
      } else if (k === 'escape' && toolRef.current !== 'select') {
        e.preventDefault();
        setTool('select');
      } else if (!mod && viewer && (k === 'arrowright' || k === 'arrowleft') && document.activeElement === document.body) {
        viewer.currentPageNumber = Math.max(1, Math.min(viewer.pagesCount, viewer.currentPageNumber + (k === 'arrowright' ? 1 : -1)));
      } else if (k === 'escape' && finding) closeFind();
    };
    window.addEventListener('keydown', key);
    return () => window.removeEventListener('keydown', key);
  });

  const viewer = viewerRef.current;
  const readOnly = opened?.readOnly;
  const setZoom = (value: number | string) => {
    if (!viewer) return;
    viewer.currentScaleValue = String(value);
    localStorage.setItem('readerZoom', String(value));
  };
  const toolBtn = (name: Tool, Icon: typeof PenTool, label: string, shortcut: string) => (
    <Btn
      variant={`icon ${tool === name ? 'selected' : ''}`}
      tip={readOnly && name !== 'select' ? readOnly : `${label} (${shortcut})`}
      disabled={!!readOnly && name !== 'select'}
      aria-pressed={tool === name}
      onClick={() => setTool(tool === name && name !== 'select' ? 'select' : name)}
    >
      <Icon size={16} />
    </Btn>
  );
  const styleMenu = (anchor: Element, kind: 'pen' | 'highlight') =>
    openMenu(anchor, () => (
      <>
        <div className="label">{kind === 'pen' ? 'Pen color' : 'Highlight color'}</div>
        <div className="color-dots" style={{ padding: '4px 10px 8px' }}>
          {(kind === 'pen' ? PEN_COLORS : HIGHLIGHT_COLORS).map((c) => (
            <button
              type="button"
              key={c}
              aria-label={c}
              className={(kind === 'pen' ? penColor : hlColor) === c ? 'on' : ''}
              style={{ background: c }}
              onClick={() => (kind === 'pen' ? setPenColor(c) : setHlColor(c))}
            />
          ))}
        </div>
        {kind === 'pen' ? (
          <>
            <div className="label">Thickness</div>
            {[
              ['Fine', 0.9],
              ['Medium', 1.6],
              ['Bold', 3],
            ].map(([label, value]) => (
              <MenuItem key={label} checked={penWidth === value} onClick={() => (setPenWidth(value as number), setTool('pen'))}>
                {label}
              </MenuItem>
            ))}
          </>
        ) : (
          <>
            <MenuItem checked={!hlFree} onClick={() => (setHlFree(false), setTool('highlight'))}>
              Text — drag across words
            </MenuItem>
            <MenuItem checked={hlFree} onClick={() => (setHlFree(true), setTool('highlight'))}>
              Freehand — for scans and figures
            </MenuItem>
          </>
        )}
      </>
    ));

  const drawing = tool === 'pen' || (tool === 'highlight' && hlFree);
  return (
    <div className="reader">
      <div className="reader-tools">
        <Btn variant="icon" tip="Previous page" disabled={page <= 1} onClick={() => viewer && (viewer.currentPageNumber = page - 1)}>
          <ChevronLeft size={17} />
        </Btn>
        <input
          className="page-input"
          aria-label="Page"
          value={page}
          onChange={(e) => {
            const n = Number(e.target.value);
            if (n >= 1 && n <= pages && viewer) viewer.currentPageNumber = n;
          }}
          onFocus={(e) => e.target.select()}
        />
        <span>/ {pages || '–'}</span>
        <Btn variant="icon" tip="Next page" disabled={page >= pages} onClick={() => viewer && (viewer.currentPageNumber = page + 1)}>
          <ChevronRight size={17} />
        </Btn>
        <span className="divider" />
        <Btn variant="icon" tip="Zoom out" onClick={() => viewer && (viewer.decreaseScale(), localStorage.setItem('readerZoom', String(viewer.currentScale)))}>
          <Minus size={15} />
        </Btn>
        <Btn
          tip="Zoom options"
          style={{ minWidth: 54 }}
          onClick={(e) =>
            openMenu(e.currentTarget, () => (
              <>
                <MenuItem onClick={() => setZoom('page-width')}>Fit width</MenuItem>
                <MenuItem onClick={() => setZoom('page-fit')}>Fit page</MenuItem>
                <div className="sep" />
                {ZOOMS.map((z) => (
                  <MenuItem key={z} checked={Math.abs(scale - z) < 0.01} onClick={() => setZoom(z)}>
                    {Math.round(z * 100)}%
                  </MenuItem>
                ))}
              </>
            ))
          }
        >
          {Math.round(scale * 100)}%
        </Btn>
        <Btn variant="icon" tip="Zoom in" onClick={() => viewer && (viewer.increaseScale(), localStorage.setItem('readerZoom', String(viewer.currentScale)))}>
          <Plus size={15} />
        </Btn>
        <span className="divider" />
        {toolBtn('select', MousePointer2, 'Select', 'V')}
        <div className="flex" style={{ gap: 0 }}>
          {toolBtn('pen', PenTool, 'Pen', 'P')}
          <Btn variant="icon sm" tip="Pen options" disabled={!!readOnly} onClick={(e) => styleMenu(e.currentTarget, 'pen')}>
            <span className="swatch" style={{ background: penColor, width: 10, height: 10 }} />
          </Btn>
        </div>
        <div className="flex" style={{ gap: 0 }}>
          {toolBtn('highlight', Highlighter, hlFree ? 'Freehand highlighter' : 'Text highlighter', 'H')}
          <Btn variant="icon sm" tip="Highlighter options" disabled={!!readOnly} onClick={(e) => styleMenu(e.currentTarget, 'highlight')}>
            <span className="swatch" style={{ background: hlColor, width: 10, height: 10 }} />
          </Btn>
        </div>
        {toolBtn('erase', Eraser, 'Eraser', 'E')}
        <Btn variant="icon" tip="Undo (Ctrl+Z)" disabled={!undoRef.current.length} onClick={undo}>
          <Undo2 size={16} />
        </Btn>
        <Btn variant="icon" tip="Redo (Ctrl+Shift+Z)" disabled={!redoRef.current.length} onClick={redo}>
          <Redo2 size={16} />
        </Btn>
        <div className="grow" />
        <Btn variant="icon" tip="Find in document (Ctrl+F)" onClick={() => (finding ? closeFind() : setFinding(true))}>
          <Search size={16} />
        </Btn>
        <div className="flex" style={{ gap: 0 }}>
          <Btn variant="outline" tip={readOnly || 'Save annotations into the PDF (Ctrl+S)'} disabled={!dirty || saving || !!readOnly} onClick={() => save()}>
            {saving ? <Loader size={14} className="spin" /> : <Save size={14} />}
            {dirty ? 'Save •' : 'Save'}
          </Btn>
          <Btn
            variant="icon sm"
            tip="More save options"
            disabled={!!readOnly || !marksRef.current.length}
            onClick={(e) =>
              openMenu(
                e.currentTarget,
                () => (
                  <>
                    <MenuItem onClick={saveCopy}>Save a copy…</MenuItem>
                    <MenuItem
                      disabled={!dirty}
                      onClick={async () => {
                        await call('pdf.discardDraft', { path });
                        await load(path, true);
                        toast('Unsaved annotations discarded');
                      }}
                    >
                      Discard unsaved changes
                    </MenuItem>
                  </>
                ),
                'end',
              )
            }
          >
            <ChevronDown size={14} />
          </Btn>
        </div>
      </div>
      {finding && (
        <div className="findbar">
          <label className="field grow">
            <Search size={14} />
            <input
              id="find-input"
              autoFocus
              placeholder="Find in document"
              value={findText}
              onChange={(e) => {
                setFindText(e.target.value);
                find('', false, e.target.value);
              }}
              onKeyDown={(e) => {
                if (e.key === 'Enter') find('again', e.shiftKey);
                if (e.key === 'Escape') {
                  e.stopPropagation();
                  closeFind();
                }
              }}
            />
          </label>
          <span className="tiny" style={{ minWidth: 70 }}>
            {findText ? (matches.total ? `${matches.current} of ${matches.total}` : 'No matches') : ''}
          </span>
          <Btn variant="icon" tip="Previous match" onClick={() => find('again', true)}>
            <ChevronUp size={16} />
          </Btn>
          <Btn variant="icon" tip="Next match" onClick={() => find('again')}>
            <ChevronDown size={16} />
          </Btn>
          <Btn variant="icon" tip="Close find" onClick={closeFind}>
            <X size={16} />
          </Btn>
        </div>
      )}
      {draft && (
        <div className="banner">
          <span className="grow">Unsaved annotations from your last session are available for this PDF.</span>
          <Btn
            variant="outline"
            onClick={() => {
              marksRef.current = draft;
              undoRef.current = [];
              setDirty(true);
              setDraft(null);
              paint();
              bump();
            }}
          >
            Restore
          </Btn>
          <Btn onClick={() => (call('pdf.discardDraft', { path }), setDraft(null))}>Discard</Btn>
        </div>
      )}
      {readOnly && <div className="banner">{readOnly}</div>}
      <div className={`viewer-wrap ${drawing ? 'drawing' : ''} ${tool === 'erase' ? 'erasing' : ''}`}>
        <div ref={container} className="viewer" tabIndex={-1}>
          <div className="pdfViewer" />
        </div>
        {(loading || error) && (
          <div className="empty" style={{ position: 'absolute', inset: 0, background: 'var(--paperbg)' }}>
            {loading ? (
              <Loader className="spin" size={22} />
            ) : (
              <>
                <b>{error}</b>
                {paper && (
                  <Btn variant="outline" onClick={() => findPdf(paper)}>
                    <FileSearch size={15} />
                    Find PDF…
                  </Btn>
                )}
              </>
            )}
          </div>
        )}
      </div>
      {selection && (
        <div className="selection-pop" style={{ left: selection.x, top: selection.y }}>
          <Btn
            className="ghost-accent"
            onClick={() => {
              addToChat({ text: selection.text, page: selection.page, title: paper?.title, path });
              setSelection(null);
            }}
          >
            <MessageSquarePlus size={15} />
            Add to chat
          </Btn>
          <Btn
            tip="Ask about this passage in a temporary side chat"
            onClick={() => {
              askInSideChat({ text: selection.text, page: selection.page, title: paper?.title, path });
              setSelection(null);
            }}
          >
            <PanelRightOpen size={15} />
            Side chat
          </Btn>
          {!readOnly && (
            <Btn
              onClick={() => {
                highlightSelection();
                setSelection(null);
              }}
            >
              <Highlighter size={15} />
              Highlight
            </Btn>
          )}
          <Btn
            variant="icon"
            tip="Copy"
            onClick={() => {
              navigator.clipboard.writeText(selection.text);
              setSelection(null);
              toast('Copied');
            }}
          >
            <Copy size={15} />
          </Btn>
        </div>
      )}
    </div>
  );
}
