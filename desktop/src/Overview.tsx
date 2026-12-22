import { useEffect, useMemo, useRef, useState } from 'react';
import {
  ArrowRight,
  BookOpen,
  Copy,
  Compass,
  FileSearch,
  FileText,
  FolderOpen,
  Layers3,
  Link2,
  Loader,
  Maximize2,
  MessageSquarePlus,
  Plus,
  Quote,
  Sparkles,
  Sprout,
  Tag as TagIcon,
  Trash2,
  X,
} from 'lucide-react';
import { bridge, call, job } from './api';
import { addToChat, fail, openPaper, read, setShelf, toast } from './actions';
import { openRecommendations, store, useApp } from './store';
import type { Paper, Reference } from './types';
import { ask, Btn, ModalHead, MenuItem, openMenu, prompt, showModal, TagBadge, Thumb } from './ui';
import { createTag } from './App';
import { SidePanel } from './Chat';

export async function findPdf(paper: Paper) {
  const [file] = await bridge.choosePdfs({ multiple: false, title: `Choose the PDF for “${paper.title}”` });
  if (!file) return;
  try {
    const path = await call<string>('library.findPdf', { path: paper.path, source: file });
    store.set({ paper: path });
    toast('PDF added to your library');
  } catch (error) {
    fail(error);
  }
}

export function askAbout(paper: Paper) {
  window.dispatchEvent(new CustomEvent('papercraft:ask', { detail: paper.path }));
  store.set({ side: store.get().view === 'chats' ? '' : 'chat' });
}

export async function citePaper(path: string) {
  try {
    const text = await call<string>('review.citePaper', { path });
    showModal((close) => <CiteBody close={close} path={path} initial={text} />, { large: true });
  } catch (error) {
    fail(error);
  }
}

function CiteBody({ close, path, initial }: { close: () => void; path: string; initial: string }) {
  const [format, setFormat] = useState('BibTeX');
  const [text, setText] = useState(initial);
  useEffect(() => {
    call<string>('review.citePaper', { path, format }).then(setText, fail);
  }, [format, path]);
  return (
    <>
      <ModalHead title="Cite paper" close={close} />
      <div className="flex">
        <select className="select" value={format} onChange={(e) => setFormat(e.target.value)} aria-label="Citation format">
          {['BibTeX', 'LaTeX', 'Markdown', 'References', 'DOI'].map((f) => (
            <option key={f}>{f}</option>
          ))}
        </select>
        <div className="grow" />
        <Btn
          variant="primary"
          onClick={() => {
            navigator.clipboard.writeText(text);
            toast('Copied');
          }}
        >
          <Copy size={15} />
          Copy
        </Btn>
      </div>
      <pre>{text || 'No DOI is available for this paper.'}</pre>
      <span className="tiny">Check the metadata before submitting. Edit citation keys in Explore → Bibliography.</span>
    </>
  );
}

export function paperMenu(anchor: Element | DOMRect, paper: Paper) {
  const missing = paper.status === 'missing';
  openMenu(anchor, () => (
    <>
      <MenuItem icon={<FileText size={16} />} onClick={() => openPaper(paper.path)}>
        Overview
      </MenuItem>
      {!missing && (
        <MenuItem icon={<BookOpen size={16} />} onClick={() => read(paper.path)}>
          Read PDF
        </MenuItem>
      )}
      <MenuItem icon={<Sparkles size={16} />} onClick={() => askAbout(paper)}>
        Ask about this paper
      </MenuItem>
      <MenuItem icon={<Compass size={16} />} onClick={() => openRecommendations([paper.path])}>
        Find related papers
      </MenuItem>
      <MenuItem
        icon={<TagIcon size={16} />}
        onClick={() => setTimeout(() => tagPicker(anchor instanceof Element && anchor.isConnected ? anchor : new DOMRect(innerWidth / 2 - 120, 120, 240, 0), paper), 0)}
      >
        Edit tags…
      </MenuItem>
      <MenuItem icon={<Quote size={16} />} onClick={() => citePaper(paper.path)}>
        Cite…
      </MenuItem>
      <MenuItem
        icon={<Link2 size={16} />}
        onClick={async () => {
          const doi = await prompt({
            title: paper.doi ? 'Change DOI' : 'Link DOI',
            label: 'Explore and citations use this identifier for the paper.',
            value: paper.doi,
            placeholder: '10.1234/example',
            ok: 'Save',
          });
          if (doi) call('map.linkDoi', { identity: 'local:' + paper.path, doi }).then(() => toast('DOI saved'), fail);
        }}
      >
        {paper.doi ? 'Change DOI…' : 'Link DOI…'}
      </MenuItem>
      <MenuItem icon={paper.seed ? <Layers3 size={16} /> : <Sprout size={16} />} onClick={() => setShelf([paper.path], !paper.seed)}>
        Move to {paper.seed ? 'Survey' : 'Seed'} papers
      </MenuItem>
      <div className="sep" />
      {missing ? (
        <>
          <MenuItem icon={<FileSearch size={16} />} onClick={() => findPdf(paper)}>
            Find PDF…
          </MenuItem>
          <MenuItem
            icon={<Trash2 size={16} />}
            danger
            onClick={async () => {
              const answer = await ask({
                title: 'Remove this paper?',
                body: 'It has no PDF yet. Its notes and reviews are kept.',
                actions: [{ label: 'Remove', value: 'remove', danger: true }],
              });
              if (answer) call('library.removeMissing', { path: paper.path }).catch(fail);
            }}
          >
            Remove from library
          </MenuItem>
        </>
      ) : (
        <MenuItem icon={<FolderOpen size={16} />} onClick={() => bridge.showItem(paper.path)}>
          Show in folder
        </MenuItem>
      )}
      <MenuItem
        icon={<Copy size={16} />}
        onClick={() => {
          navigator.clipboard.writeText(paper.title);
          toast('Title copied');
        }}
      >
        Copy title
      </MenuItem>
    </>
  ));
}

export function tagPicker(anchor: Element | DOMRect, paper: Paper) {
  openMenu(anchor, () => <TagPicker path={paper.path} />, 'end');
}

type Suggestion = { name: string; id: number | null; color: string | null };

function TagPicker({ path }: { path: string }) {
  const tags = useApp((s) => s.tags);
  const paper = useApp((s) => s.byPath.get(path));
  const [text, setText] = useState('');
  const [suggested, setSuggested] = useState<Suggestion[] | null>(null);
  const [keep, setKeep] = useState(new Set<string>());
  const [busy, setBusy] = useState(false);
  if (!paper) return null;
  const chosen = new Set(paper.tags.map((t) => t.id));
  const shown = tags.filter((t) => t.name.toLowerCase().includes(text.trim().toLowerCase()));
  const exact = tags.some((t) => t.name.toLowerCase() === text.trim().toLowerCase());
  const assign = (ids: number[]) => call('tags.assign', { path, ids }).catch(fail);
  const create = async () => {
    const tag = await createTag(text.trim());
    if (tag) {
      assign([...chosen, tag.id]);
      setText('');
    }
  };
  const suggest = async () => {
    setBusy(true);
    try {
      const found = await job<Suggestion[]>('tags.suggest', { path });
      if (!found.length) toast('No new tags to suggest');
      setSuggested(found.length ? found : null);
      setKeep(new Set(found.map((s) => s.name)));
    } catch (error) {
      fail(error);
    } finally {
      setBusy(false);
    }
  };
  const toggle = (name: string) =>
    setKeep((k) => {
      const next = new Set(k);
      if (!next.delete(name)) next.add(name);
      return next;
    });
  const accept = async () => {
    setBusy(true);
    const ids = [...chosen];
    for (const s of suggested!.filter((s) => keep.has(s.name))) {
      const id = s.id ?? (await createTag(s.name))?.id;
      if (id) ids.push(id);
    }
    await assign(ids);
    setSuggested(null);
    setBusy(false);
  };
  return (
    <>
      <div className="label">Tags for this paper</div>
      <label className="field">
        <input
          autoFocus
          placeholder="Search or create a tag…"
          value={text}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && text.trim()) {
              e.preventDefault();
              if (shown.length === 1) {
                const id = shown[0].id;
                assign(chosen.has(id) ? [...chosen].filter((x) => x !== id) : [...chosen, id]);
                setText('');
              } else if (!exact) create();
            }
          }}
        />
      </label>
      {suggested ? (
        <>
          <div className="label">Suggested tags</div>
          {suggested.map((s) => (
            <label key={s.name} className="btn" style={{ justifyContent: 'flex-start', gap: 10 }}>
              <input type="checkbox" checked={keep.has(s.name)} onChange={() => toggle(s.name)} />
              <span className="dot" style={{ background: s.color ?? 'var(--line)' }} />
              <span className="grow">{s.name}</span>
              {s.id === null && <span className="tiny">new</span>}
            </label>
          ))}
          <div className="flex">
            <Btn variant="primary" disabled={busy || !keep.size} onClick={accept}>
              Add {keep.size} tag{keep.size === 1 ? '' : 's'}
            </Btn>
            <Btn onClick={() => setSuggested(null)}>Discard</Btn>
          </div>
        </>
      ) : (
        <Btn disabled={busy} onClick={suggest}>
          {busy ? <Loader size={15} className="spin" /> : <Sparkles size={15} className="spark" />}
          {busy ? 'Suggesting…' : 'Suggest tags'}
        </Btn>
      )}
      <div className="sep" />
      {shown.map((t) => (
        <label key={t.id} className="btn" style={{ justifyContent: 'flex-start', gap: 10 }}>
          <input
            type="checkbox"
            checked={chosen.has(t.id)}
            onChange={() => assign(chosen.has(t.id) ? [...chosen].filter((x) => x !== t.id) : [...chosen, t.id])}
          />
          <span className="dot" style={{ background: t.color }} />
          <span className="grow">{t.name}</span>
        </label>
      ))}
      {text.trim() && !exact && (
        <Btn onClick={create}>
          <Plus size={15} />
          Create tag “{text.trim()}”
        </Btn>
      )}
      {!tags.length && !text && <div className="tiny" style={{ padding: '2px 10px 8px' }}>Type a name to create your first tag.</div>}
    </>
  );
}

export function OverviewPanel() {
  const path = useApp((s) => s.paper);
  return (
    <SidePanel>
      <div className="panel-title">
        <b className="flex">
          <FileText size={17} />
          Overview
        </b>
        <div className="flex" style={{ gap: 2 }}>
          <Btn variant="icon" tip="Open full page" onClick={() => openPaper(path)}>
            <Maximize2 size={15} />
          </Btn>
          <Btn variant="icon" tip="Close" onClick={() => store.set({ side: '' })}>
            <X size={17} />
          </Btn>
        </div>
      </div>
      <Overview key={path} panel />
    </SidePanel>
  );
}

export function Overview({ panel = false }: { panel?: boolean }) {
  const path = useApp((s) => s.paper);
  const paper = useApp((s) => s.byPath.get(s.paper));
  const papers = useApp((s) => s.papers);
  const enriching = useApp((s) => s.enriching === s.paper);
  const related = useMemo(() => {
    if (!paper?.tags.length) return [];
    const ids = new Set(paper.tags.map((t) => t.id));
    return papers.filter((p) => p.path !== path && p.tags.some((t) => ids.has(t.id))).slice(0, 4);
  }, [papers, paper, path]);
  const abstract = useRef<HTMLParagraphElement>(null);
  const [selection, setSelection] = useState('');
  useEffect(() => {
    const check = () => {
      const s = window.getSelection();
      const inside = s && abstract.current?.contains(s.anchorNode) && abstract.current.contains(s.focusNode);
      setSelection(inside ? s.toString().trim() : '');
    };
    document.addEventListener('selectionchange', check);
    return () => document.removeEventListener('selectionchange', check);
  }, []);
  if (!paper) return null;
  const missing = paper.status === 'missing';
  const open = () => {
    if (!panel) return read(paper.path);
    const { title, authors, year, abstract, doi } = paper;
    const ref = { title, authors, year, abstract, doi, local_paths: [paper.path] } as Reference;
    import('./Preview').then((m) => m.openPreview(ref, paper.page + 1, true));
  };
  return (
    <div className="scroll">
      <div className="content overview col">
        <div className="meta" style={{ margin: 0 }}>
          <FileText size={15} />
          {[paper.year, paper.pages ? `${paper.pages} pages` : '', `${paper.seed ? 'Seed' : 'Survey'} paper`]
            .filter(Boolean)
            .join('  ·  ')}
        </div>
        <h1 className="selectable">{paper.title}</h1>
        {paper.authors && <p className="sub selectable">{paper.authors.split(';').join(', ')}</p>}
        <div className="flex wrap">
          {paper.tags.map((t) => (
            <TagBadge key={t.id} tag={t} />
          ))}
          <Btn className="tiny" onClick={(e) => tagPicker(e.currentTarget, paper)}>
            <Plus size={14} />
            {paper.tags.length ? 'Edit tags' : 'Add tags'}
          </Btn>
        </div>
        <div className="flex wrap">
          {missing ? (
            <Btn variant="primary" onClick={() => findPdf(paper)}>
              <FileSearch size={16} />
              Find PDF…
            </Btn>
          ) : (
            <Btn variant="primary" onClick={open}>
              <BookOpen size={16} />
              {paper.page > 0 ? `Resume on page ${paper.page + 1}` : 'Read paper'}
            </Btn>
          )}
          <Btn variant="outline" onClick={() => askAbout(paper)}>
            <Sparkles size={15} className="spark" />
            Ask about this paper
          </Btn>
          <Btn variant="outline" onClick={() => citePaper(paper.path)}>
            <Quote size={15} />
            Cite
          </Btn>
          <Btn variant="outline" onClick={() => setShelf([paper.path], !paper.seed)}>
            {paper.seed ? <Layers3 size={15} /> : <Sprout size={15} />}
            Move to {paper.seed ? 'Survey' : 'Seed'}
          </Btn>
        </div>
        <div className="rule" />
        <div className="row" style={{ minHeight: 32 }}>
          <h2>Abstract</h2>
          {selection && (
            <Btn
              variant="ghost-accent"
              onMouseDown={(e) => e.preventDefault()}
              onClick={() => addToChat({ text: selection, title: paper.title, path: paper.path, page: 0 })}
            >
              <MessageSquarePlus size={15} />
              Add selection to chat
            </Btn>
          )}
        </div>
        {paper.abstract ? (
          <p ref={abstract} className="abstract selectable">{paper.abstract}</p>
        ) : (
          <p className="sub">{enriching ? 'Recovering the abstract with local OCR and scholarly lookups…' : 'No abstract found.'}</p>
        )}
        {paper.detail && <span className="tiny">{paper.detail}</span>}
        {!missing && (
          <>
            <div className="rule" />
            <h2>Inside the paper</h2>
            <button type="button" className="preview-sheet" onClick={open}>
              <Thumb paper={paper} />
              <div className="grow col" style={{ gap: 3 }}>
                <b>{paper.page > 0 ? `Continue on page ${paper.page + 1}` : 'Open first page'}</b>
                <small>
                  {paper.name} · {paper.pages} pages · {(paper.size / 1048576).toFixed(1)} MB
                </small>
              </div>
              <ArrowRight size={18} />
            </button>
          </>
        )}
        {related.length > 0 && (
          <>
            <div className="rule" />
            <h2>Related in your library</h2>
            <div className="col" style={{ gap: 2 }}>
              {related.map((p) => (
                <Btn key={p.path} className="related" onClick={() => (panel ? store.set({ paper: p.path }) : openPaper(p.path))}>
                  <FileText size={15} />
                  {p.title}
                </Btn>
              ))}
            </div>
          </>
        )}
      </div>
    </div>
  );
}
