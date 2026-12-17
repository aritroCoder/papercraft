import { useEffect, useMemo, useRef, useState, useSyncExternalStore } from 'react';
import {
  Eraser,
  FileDown,
  FolderInput,
  Highlighter,
  Link2,
  Loader,
  Maximize2,
  NotebookPen,
  NotebookText,
  PenTool,
  Plus,
  Redo2,
  Search,
  Trash2,
  Type,
  Undo2,
  X,
} from 'lucide-react';
import { call } from './api';
import { fail, go, jumpTo, toast } from './actions';
import { store, useApp } from './store';
import type { Note } from './types';
import { ask, Btn, MenuItem, openMenu, prompt, relativeTime, useDebounced } from './ui';
import { linkLabel, pageLink, parsePageLink, renderMarkdown } from './markdown';
import { SidePanel } from './Chat';

let notes: Note[] = [];
let loadedRoot: string | null = null;
const subs = new Set<() => void>();
const setNotes = (value: Note[]) => {
  notes = value;
  subs.forEach((s) => s());
};
const useNotes = () =>
  useSyncExternalStore(
    (s) => (subs.add(s), () => void subs.delete(s)),
    () => notes,
  );

async function loadNotes() {
  const root = store.get().root;
  setNotes(await call<Note[]>('notes.list'));
  loadedRoot = root;
  const s = store.get();
  if (!notes.some((n) => n.id === s.note)) store.set({ note: notes[0]?.id ?? 0 });
}

async function createNote(body = '') {
  const note = await call<Note>('notes.create', { title: 'Untitled note', body });
  setNotes([note, ...notes]);
  store.set({ note: note.id });
  return note;
}

function preview(body: string) {
  for (const raw of body.split('\n')) {
    const line = raw
      .replace(/\[([^\]]*)\]\([^)]*\)/g, '$1')
      .replace(/^[\s>#*+-]*(\[[ xX]\]\s*)?/, '')
      .replace(/\*\*/g, '')
      .trim();
    if (line) return line;
  }
  return '';
}

function useNotesData() {
  const root = useApp((s) => s.root);
  const list = useNotes();
  useEffect(() => {
    if (loadedRoot !== root) loadNotes().catch(fail);
  }, [root]);
  return list;
}

function NoteIndex() {
  const list = useNotesData();
  const active = useApp((s) => s.note);
  const [query, setQuery] = useState('');
  const shown = useMemo(() => {
    const q = query.toLowerCase();
    return list
      .filter((n) => !q || `${n.title} ${n.body}`.toLowerCase().includes(q))
      .sort((a, b) => a.section.localeCompare(b.section) || b.updated - a.updated);
  }, [list, query]);
  let section = '';
  return (
    <div className="index">
      <div className="row" style={{ padding: '18px 14px 0' }}>
        <h2>Notebook</h2>
        <Btn variant="outline icon" tip="New note" onClick={() => createNote().catch(fail)}>
          <Plus size={16} />
        </Btn>
      </div>
      <div className="index-head">
        <label className="field">
          <Search size={14} />
          <input placeholder="Search notes…" value={query} onChange={(e) => setQuery(e.target.value)} />
        </label>
      </div>
      <div className="index-list">
        {shown.map((n) => {
          const head = n.section !== section ? ((section = n.section), <div key={'s' + n.section} className="label index-group">{n.section}</div>) : null;
          return [
            head,
            <button
              type="button"
              key={n.id}
              className={`index-item ${n.id === active ? 'active' : ''}`}
              onClick={() => store.set({ note: n.id })}
              onContextMenu={(e) => {
                e.preventDefault();
                noteMenu(new DOMRect(e.clientX, e.clientY, 0, 0), n);
              }}
            >
              <b className="ellipsis">{n.title || 'Untitled note'}</b>
              <small className="ellipsis">
                {relativeTime(n.updated)} · {preview(n.body) || (n.ink && n.ink !== '[]' ? 'Drawing' : 'Empty note')}
              </small>
            </button>,
          ];
        })}
        {!shown.length && <div className="tiny" style={{ padding: 12 }}>{query ? 'No matching notes.' : 'No notes in this folder yet.'}</div>}
      </div>
    </div>
  );
}

function noteMenu(anchor: Element | DOMRect, note: Note) {
  openMenu(anchor, () => (
    <>
      <MenuItem
        icon={<FolderInput size={15} />}
        onClick={async () => {
          const section = await prompt({ title: 'Move to section', label: 'Section name', value: note.section, ok: 'Move' });
          if (!section) return;
          const saved = await call<Note>('notes.save', { id: note.id, values: { section } });
          setNotes(notes.map((n) => (n.id === note.id ? saved : n)));
        }}
      >
        Move to section…
      </MenuItem>
      <MenuItem
        icon={<Trash2 size={15} />}
        danger
        onClick={async () => {
          const answer = await ask({
            title: `Delete “${note.title || 'Untitled note'}”?`,
            body: 'This note is removed permanently.',
            actions: [{ label: 'Delete', value: 'delete', danger: true }],
          });
          if (!answer) return;
          await call('notes.delete', { id: note.id });
          setNotes(notes.filter((n) => n.id !== note.id));
          if (store.get().note === note.id) store.set({ note: notes[0]?.id ?? 0 });
        }}
      >
        Delete note
      </MenuItem>
    </>
  ));
}

interface Stroke {
  c: string;
  w: number;
  p: [number, number][];
  hl?: boolean;
}

type InkTool = 'type' | 'pen' | 'highlight' | 'erase';

const PENS = [
  ['Blue pen', '#3569ce'],
  ['Red pen', '#bd5148'],
  ['Graphite pen', '#30392b'],
] as const;
const HIGHLIGHTER = '#f4d958';
const ERASER = 6;

function parseInk(ink: string): Stroke[] {
  try {
    const strokes = JSON.parse(ink || '[]');
    return Array.isArray(strokes) ? strokes.filter((s) => Array.isArray(s?.p) && s.p.length) : [];
  } catch {
    return [];
  }
}

function strokePath(points: [number, number][]) {
  const pts = points.length === 1 ? [points[0], [points[0][0] + 0.01, points[0][1]] as [number, number]] : points;
  return 'M' + pts.map(([x, y]) => `${x} ${y}`).join('L');
}

function touches(stroke: Stroke, x: number, y: number) {
  const reach = ERASER + stroke.w / 2;
  const pts = stroke.p.length > 1 ? stroke.p : [stroke.p[0], stroke.p[0]];
  for (let i = 0; i < pts.length - 1; i++) {
    const [x0, y0] = pts[i];
    const [x1, y1] = pts[i + 1];
    const dx = x1 - x0;
    const dy = y1 - y0;
    const length = dx * dx + dy * dy;
    const t = length ? Math.max(0, Math.min(1, ((x - x0) * dx + (y - y0) * dy) / length)) : 0;
    if (Math.hypot(x0 + t * dx - x, y0 + t * dy - y) <= reach) return true;
  }
  return false;
}

function InkStrokes({ strokes }: { strokes: Stroke[] }) {
  return (
    <>
      {strokes.map((s, i) => (
        <path
          key={i}
          d={strokePath(s.p)}
          fill="none"
          stroke={s.c}
          strokeWidth={s.w}
          strokeLinecap="round"
          strokeLinejoin="round"
          opacity={s.hl ? 0.55 : 1}
          style={s.hl ? { mixBlendMode: 'multiply' } : undefined}
        />
      ))}
    </>
  );
}

async function exportNote(title: string, html: string, strokes: Stroke[], page: HTMLElement | null, root: string) {
  const width = page?.offsetWidth ?? 720;
  const height = page?.offsetHeight ?? 0;
  const printable = 680;
  const scale = strokes.length ? Math.min(1, printable / width) : 1;
  const holder = document.createElement('div');
  holder.className = 'print-root';
  const heading = document.createElement('h1');
  heading.textContent = title || 'Untitled note';
  const sheet = document.createElement('div');
  sheet.className = 'note-page print-page';
  if (strokes.length) {
    sheet.style.width = `${width}px`;
    sheet.style.minHeight = `${height}px`;
    sheet.style.zoom = String(scale);
  }
  sheet.innerHTML = `<div class="md">${html}</div>`;
  if (strokes.length && page) {
    const ink = page.querySelector('svg.note-ink')?.cloneNode(true);
    if (ink) sheet.appendChild(ink);
  }
  holder.append(heading, sheet);
  document.body.appendChild(holder);
  try {
    const name = (title || 'Untitled note').replace(/[\\/:*?"<>|]+/g, ' ').trim() || 'Untitled note';
    const saved = await window.papercraft.printPdf({ title, defaultPath: `${root}/${name}.pdf` });
    if (saved) toast(`Exported ${saved.split(/[\\/]/).at(-1)}`);
  } catch (error) {
    fail(error);
  } finally {
    holder.remove();
  }
}

function Editor({ note, wide }: { note: Note; wide: boolean }) {
  const view = useApp((s) => s.view);
  const root = useApp((s) => s.root);
  const paper = useApp((s) => s.byPath.get(s.paper));
  const readerPage = useApp((s) => s.readerPage);
  const [title, setTitle] = useState(note.title);
  const [body, setBody] = useState(note.body);
  const [strokes, setStrokes] = useState<Stroke[]>(() => parseInk(note.ink));
  const [editing, setEditing] = useState(!note.body && !parseInk(note.ink).length);
  const [tool, setTool] = useState<InkTool>('type');
  const [pen, setPen] = useState<string>(PENS[0][1]);
  const [live, setLive] = useState<Stroke | null>(null);
  const history = useRef<{ undo: Stroke[][]; redo: Stroke[][] }>({ undo: [], redo: [] });
  const area = useRef<HTMLTextAreaElement>(null);
  const page = useRef<HTMLDivElement>(null);
  const [pageHeight, setPageHeight] = useState(0);
  const pending = useRef<Omit<Partial<Note>, 'ink'> & { ink?: Stroke[] }>({});
  const save = useDebounced((id: number) => {
    const values = pending.current;
    pending.current = {};
    return call<Note>('notes.save', { id, values })
      .then((saved) => setNotes(notes.map((n) => (n.id === saved.id ? saved : n))))
      .catch(fail);
  }, 400);
  useEffect(() => {
    setTitle(note.title);
    setBody(note.body);
    setStrokes(parseInk(note.ink));
    setEditing(!note.body && !parseInk(note.ink).length);
    history.current = { undo: [], redo: [] };
  }, [note.id]); // eslint-disable-line react-hooks/exhaustive-deps
  const html = useMemo(() => renderMarkdown(body, { tasks: true }), [body]);
  const update = (values: Omit<Partial<Note>, 'ink'> & { ink?: Stroke[] }) => {
    if (values.title !== undefined) setTitle(values.title);
    if (values.body !== undefined) setBody(values.body);
    pending.current = { ...pending.current, ...values };
    save(note.id);
  };
  const setInk = (next: Stroke[], record = true) => {
    if (record) {
      history.current.undo.push(strokes);
      history.current.redo = [];
    }
    setStrokes(next);
    update({ ink: next });
  };
  const undo = () => {
    const previous = history.current.undo.pop();
    if (!previous) return;
    history.current.redo.push(strokes);
    setInk(previous, false);
  };
  const redo = () => {
    const next = history.current.redo.pop();
    if (!next) return;
    history.current.undo.push(strokes);
    setInk(next, false);
  };
  useEffect(() => {
    const el = page.current;
    if (!el) return;
    const observer = new ResizeObserver(() => setPageHeight((el.firstElementChild as HTMLElement).offsetHeight + 44));
    observer.observe(el.firstElementChild as Element);
    return () => observer.disconnect();
  }, [editing]);
  const inkBottom = strokes.reduce((m, s) => Math.max(m, ...s.p.map((p) => p[1] + s.w)), 0);
  const height = Math.max(pageHeight, inkBottom + 240, 320);

  const point = (e: React.PointerEvent): [number, number] => {
    const rect = page.current!.getBoundingClientRect();
    return [Math.round((e.clientX - rect.left) * 10) / 10, Math.round((e.clientY - rect.top) * 10) / 10];
  };
  const erase = (e: React.PointerEvent) => {
    const [x, y] = point(e);
    const kept = strokes.filter((s) => !touches(s, x, y));
    if (kept.length !== strokes.length) setInk(kept, false);
  };
  const ink = {
    onPointerDown: (e: React.PointerEvent<SVGSVGElement>) => {
      if (tool === 'type' || e.button !== 0) return;
      e.currentTarget.setPointerCapture(e.pointerId);
      history.current.undo.push(strokes);
      history.current.redo = [];
      if (tool === 'erase') return erase(e);
      const highlight = tool === 'highlight';
      setLive({ c: highlight ? HIGHLIGHTER : pen, w: highlight ? 16 : 2.2, p: [point(e)], ...(highlight ? { hl: true } : {}) });
    },
    onPointerMove: (e: React.PointerEvent) => {
      if (tool === 'erase' && e.buttons === 1) return erase(e);
      if (!live) return;
      const events = (e.nativeEvent.getCoalescedEvents?.() ?? [e.nativeEvent]) as PointerEvent[];
      const rect = page.current!.getBoundingClientRect();
      const added = events.map((ev) => [Math.round((ev.clientX - rect.left) * 10) / 10, Math.round((ev.clientY - rect.top) * 10) / 10] as [number, number]);
      setLive({ ...live, p: [...live.p, ...added] });
    },
    onPointerUp: () => {
      if (!live) return;
      setLive(null);
      setInk([...strokes, live], false);
    },
  };

  const canLink = (view === 'reader' || view === 'alphaxiv') && Boolean(paper) && readerPage > 0;
  const linkPage = () => {
    if (!paper) return;
    const words = paper.title.split(/\s+/);
    const label = `${words.slice(0, 4).join(' ')}${words.length > 4 ? '…' : ''} · p.${readerPage}`;
    const link = `[${linkLabel(label)}](${pageLink(paper.path, readerPage)})`;
    const el = area.current;
    if (editing && el) {
      const next = body.slice(0, el.selectionStart) + link + body.slice(el.selectionEnd);
      update({ body: next });
    } else update({ body: body + (body && !body.endsWith('\n') ? '\n\n' : '') + link + '\n' });
  };
  const toggleTask = (index: number) => {
    let seen = -1;
    const next = body.replace(/^(\s*[-*+] )\[( |x|X)\]/gm, (m, lead, mark) => {
      seen++;
      return seen === index ? `${lead}[${mark.trim() ? ' ' : 'x'}]` : m;
    });
    update({ body: next });
  };
  const toolBtn = (name: InkTool, icon: React.ReactNode, label: string, extra?: () => void) => (
    <Btn
      variant={`icon sm ${tool === name ? 'selected' : ''}`}
      tip={label}
      aria-pressed={tool === name}
      onClick={() => {
        setTool(name);
        extra?.();
        if (name !== 'type' && editing && body.trim()) setEditing(false);
      }}
    >
      {icon}
    </Btn>
  );
  return (
    <div className="scroll">
      <div className="editor">
        <textarea
          className="title-input"
          rows={1}
          value={title}
          placeholder="Untitled note"
          aria-label="Note title"
          onChange={(e) => update({ title: e.target.value.replace(/\n/g, ' ') })}
          onKeyDown={(e) => {
            if (e.key === 'Enter') {
              e.preventDefault();
              setTool('type');
              setEditing(true);
              setTimeout(() => area.current?.focus(), 0);
            }
          }}
        />
        <div className="flex wrap tiny">
          <span>
            {note.section} · edited {relativeTime(note.updated)}
          </span>
          <div className="grow" />
          {canLink && (
            <Btn className="chip" onClick={linkPage} tip="Insert a link to the page you are reading">
              <Link2 size={13} />
              Link page {readerPage}
            </Btn>
          )}
          {!wide && (
            <Btn variant="link" onClick={() => go('notes')}>
              Open in Notes
            </Btn>
          )}
        </div>
        <div className="note-tools" role="toolbar" aria-label="Note tools">
          {toolBtn('type', <Type size={15} />, 'Type')}
          {PENS.map(([label, color]) => (
            <Btn
              key={color}
              variant={`icon sm ${tool === 'pen' && pen === color ? 'selected' : ''}`}
              tip={label}
              aria-pressed={tool === 'pen' && pen === color}
              onClick={() => {
                setPen(color);
                setTool('pen');
                if (editing && body.trim()) setEditing(false);
              }}
            >
              <PenTool size={15} color={color} />
            </Btn>
          ))}
          {toolBtn('highlight', <Highlighter size={15} color="#c9a400" />, 'Highlighter')}
          {toolBtn('erase', <Eraser size={15} />, 'Eraser — removes whole strokes')}
          <span className="divider" />
          <Btn variant="icon sm" tip="Undo ink" disabled={!history.current.undo.length} onClick={undo}>
            <Undo2 size={15} />
          </Btn>
          <Btn variant="icon sm" tip="Redo ink" disabled={!history.current.redo.length} onClick={redo}>
            <Redo2 size={15} />
          </Btn>
          <div className="grow" />
          <Btn className="tiny" onClick={() => exportNote(title, html, strokes, page.current, note.root || root)}>
            <FileDown size={14} />
            Export PDF
          </Btn>
        </div>
        <div className={`note-page ${tool !== 'type' ? 'inking' : ''}`} ref={page} style={{ minHeight: height }}>
          {editing ? (
            <textarea
              ref={area}
              className="body-input"
              autoFocus={!!note.body}
              value={body}
              placeholder={'Write in Markdown. Use - [ ] for a checklist and $…$ for math. Pick a pen to draw.'}
              aria-label="Note text"
              onChange={(e) => update({ body: e.target.value })}
              onBlur={() => (body.trim() || strokes.length) && setEditing(false)}
            />
          ) : (
            <div
              className="md selectable"
              role="textbox"
              tabIndex={0}
              onClick={(e) => {
                const target = e.target as HTMLElement;
                if (target instanceof HTMLInputElement && target.dataset.task) return toggleTask(Number(target.dataset.task));
                const anchor = target.closest('a');
                if (anchor) {
                  e.preventDefault();
                  const link = parsePageLink(anchor.getAttribute('href') ?? '');
                  if (link) jumpTo(link.path, link.page);
                  else if (/^https?:/.test(anchor.href)) window.papercraft.openExternal(anchor.href);
                  return;
                }
                if (!window.getSelection()?.toString()) {
                  setEditing(true);
                  setTimeout(() => area.current?.focus(), 0);
                }
              }}
              onKeyDown={(e) => e.key === 'Enter' && setEditing(true)}
              dangerouslySetInnerHTML={{ __html: html || '<p class="tiny">Click to write, or pick a pen to draw.</p>' }}
            />
          )}
          <svg
            className="note-ink"
            width="100%"
            height={height}
            style={{ cursor: tool === 'erase' ? 'cell' : tool === 'type' ? undefined : 'crosshair' }}
            {...ink}
          >
            <InkStrokes strokes={live ? [...strokes, live] : strokes} />
          </svg>
        </div>
      </div>
    </div>
  );
}

function ActiveEditor({ wide }: { wide: boolean }) {
  const list = useNotesData();
  const id = useApp((s) => s.note);
  const note = list.find((n) => n.id === id);
  if (!note)
    return (
      <div className="empty grow">
        <NotebookPen size={28} />
        <h3>No note selected</h3>
        <Btn variant="outline" onClick={() => createNote().catch(fail)}>
          <Plus size={15} />
          New note
        </Btn>
      </div>
    );
  return <Editor key={note.id} note={note} wide={wide} />;
}

export function NotesPanel() {
  const list = useNotesData();
  const id = useApp((s) => s.note);
  const current = list.find((n) => n.id === id);
  return (
    <SidePanel>
      <div className="panel-title">
        <b className="flex">
          <NotebookText size={17} />
          Notes
        </b>
        <div className="flex" style={{ gap: 2 }}>
          <Btn
            className="tiny"
            onClick={(e) =>
              openMenu(e.currentTarget, () => (
                <>
                  {list.slice(0, 30).map((n) => (
                    <MenuItem key={n.id} checked={n.id === id} onClick={() => store.set({ note: n.id })}>
                      {n.title || 'Untitled note'}
                    </MenuItem>
                  ))}
                  {!list.length && <div className="tiny" style={{ padding: 10 }}>No notes yet.</div>}
                </>
              ))
            }
          >
            <span className="ellipsis" style={{ maxWidth: 140 }}>{current?.title || 'Pages'}</span>
          </Btn>
          <Btn variant="icon" tip="New note" onClick={() => createNote().catch(fail)}>
            <Plus size={17} />
          </Btn>
          <Btn variant="icon" tip="Expand" onClick={() => go('notes')}>
            <Maximize2 size={15} />
          </Btn>
          <Btn variant="icon" tip="Close" onClick={() => store.set({ side: '' })}>
            <X size={17} />
          </Btn>
        </div>
      </div>
      {loadedRoot === null ? (
        <div className="empty grow">
          <Loader className="spin" size={20} />
        </div>
      ) : (
        <ActiveEditor wide={false} />
      )}
    </SidePanel>
  );
}

export function NotesView() {
  return (
    <>
      <NoteIndex />
      <section className="side wide">
        <ActiveEditor wide />
      </section>
    </>
  );
}
