import { memo, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, useSyncExternalStore } from 'react';
import {
  ArrowUpRight,
  BookOpen,
  Check,
  ChevronDown,
  CircleAlert,
  CircleHelp,
  Copy,
  Compass,
  Download,
  ExternalLink,
  Eye,
  Globe,
  Keyboard,
  Layers3,
  Link2,
  List,
  ListFilter,
  Loader,
  Network,
  Pencil,
  Plus,
  Quote,
  RefreshCw,
  Search,
  Sprout,
  Trash2,
  Undo2,
  X,
} from 'lucide-react';
import { bridge, call, isCancelled, on, start, type Running } from './api';
import { fail, openPaper, toast } from './actions';
import { Recommendations } from './Recommendations';
import { store, useApp } from './store';
import type { Decision, Graph, Reference, ReviewEntry, ReviewState } from './types';
import { ask, authorList, Btn, flushPendingWrites, MenuItem, ModalHead, openMenu, prompt, shortAuthors, showModal, useDebounced } from './ui';

// ---- shared explore data ----

interface ExploreData {
  review: ReviewState | null;
  graph: Graph | null;
  mapStatus: string;
  mapJob: Running<Graph> | null;
  details: Record<string, { loading: boolean; message: string }>;
  root: string;
}

let data: ExploreData = { review: null, graph: null, mapStatus: '', mapJob: null, details: {}, root: '' };
const subs = new Set<() => void>();
const setData = (patch: Partial<ExploreData>) => {
  data = { ...data, ...patch };
  subs.forEach((s) => s());
};
const useExplore = <T,>(select: (d: ExploreData) => T) =>
  useSyncExternalStore(
    (s) => (subs.add(s), () => void subs.delete(s)),
    () => select(data),
  );

const loadReview = async () => setData({ review: await call<ReviewState>('review.state') });

on('library.changed', () => {
  if (data.review) loadReview().catch(() => {});
});

const DECISIONS: Decision[] = ['Included', 'Maybe', 'Excluded'];
const DECISION_KEYS: Record<string, Decision | 'Unreviewed'> = { i: 'Included', m: 'Maybe', e: 'Excluded', u: 'Unreviewed' };
const DECISION_ICON = { Included: Check, Maybe: CircleHelp, Excluded: X };
const LABEL: Record<Decision, string> = { Unreviewed: 'Unreviewed', Included: 'Include', Maybe: 'Maybe', Excluded: 'Exclude' };

function matchesQuery(paper: Reference, query: string) {
  const words = query.toLowerCase().split(/\s+/).filter(Boolean);
  if (!words.length) return true;
  const hay = `${paper.title} ${paper.authors} ${paper.year} ${paper.venue} ${paper.doi}`.toLowerCase();
  return words.every((w) => hay.includes(w));
}

const preview = (paper: Reference, previewLocal = false) => import('./Preview').then((m) => m.openPreview(paper, 1, previewLocal));

const localPath = (paper: Reference) => paper.local_paths.find((p) => store.get().byPath.has(p));

async function importReference(paper: Reference, seed: boolean) {
  try {
    toast(`Adding “${paper.title.slice(0, 60)}” and looking for its PDF…`);
    const running = await start<{ path: string; missing: boolean; seed: boolean }>('paper.import', { paper, seed });
    const result = await running.done;
    loadReview();
    toast(
      result.missing
        ? `Added as a ${seed ? 'Seed' : 'Survey'} paper. No PDF was found online — choose it from the paper’s overview.`
        : `Added to your folder as a ${seed ? 'Seed' : 'Survey'} paper.`,
      seed && store.get().exploreMode === 'Map' ? { label: 'Rebuild map', run: () => buildMap(true) } : { label: 'Open', run: () => openPaper(result.path) },
      7000,
    );
  } catch (error) {
    fail(error);
  }
}

async function removeFromReview(entries: ReviewEntry[]) {
  const review = data.review?.current;
  const sources = entries.map((e) => e.source);
  try {
    await flushPendingWrites(); // Undo must restore a note that was still being typed.
    const before = data.review?.entries.filter((e) => sources.includes(e.source)) ?? [];
    const state = await call<ReviewState>('review.remove', { sources, review });
    setData({ review: state });
    const left = new Set(state.entries.map((e) => e.source));
    const removed = before.filter((e) => !left.has(e.source));
    const kept = before.length - removed.length;
    if (!removed.length) return toast('Papers in this folder always stay in the Default review.');
    const undo = async () => {
      if (data.review?.current !== review) await call('review.select', { id: review });
      await call('review.add', { papers: removed.map((e) => e.paper), review });
      for (const { source, decision, note, cited } of removed)
        if (decision !== 'Unreviewed' || note || cited) await call('review.update', { sources: [source], decision, note, cited, review });
      await loadReview();
    };
    toast(
      `Removed ${removed.length === 1 ? `“${removed[0].paper.title.slice(0, 60)}”` : `${removed.length} papers`} from the review.${kept ? ` Kept ${kept} from this folder.` : ''}`,
      { label: 'Undo', run: () => undo().catch(fail) },
    );
  } catch (error) {
    fail(error);
  }
}

function addToLibraryMenu(anchor: Element, paper: Reference) {
  openMenu(anchor, () => (
    <>
      <div className="label">Add to your folder as</div>
      <MenuItem icon={<Sprout size={15} />} onClick={() => importReference(paper, true)}>
        Seed paper — map its references
      </MenuItem>
      <MenuItem icon={<Layers3 size={15} />} onClick={() => importReference(paper, false)}>
        Survey paper — keep for the review
      </MenuItem>
    </>
  ));
}

function externalLink(paper: Reference) {
  return paper.doi ? `https://doi.org/${paper.doi}` : paper.landing_url || paper.preview_url || '';
}

// ---- citations and bibliography ----

function CiteModal({ close, sources }: { close: () => void; sources: number[] }) {
  const [format, setFormat] = useState('BibTeX');
  const [text, setText] = useState('');
  useEffect(() => {
    call<string>('review.format', { sources, format }).then(setText, fail);
  }, [format, sources]);
  return (
    <>
      <ModalHead title={`Cite ${sources.length} paper${sources.length === 1 ? '' : 's'}`} close={close} />
      <div className="flex">
        <select className="select" value={format} onChange={(e) => setFormat(e.target.value)} aria-label="Format">
          {['BibTeX', 'LaTeX', 'Markdown', 'References', 'DOI'].map((f) => (
            <option key={f}>{f}</option>
          ))}
        </select>
        <div className="grow" />
        <Btn
          variant="outline"
          onClick={async () => {
            await call('review.update', { sources, cited: true });
            await loadReview();
            toast('Added to the bibliography');
          }}
        >
          <BookOpen size={15} />
          Add to bibliography
        </Btn>
        <Btn variant="primary" onClick={() => (navigator.clipboard.writeText(text), toast('Copied'))}>
          <Copy size={15} />
          Copy
        </Btn>
      </div>
      <pre>{text || 'Nothing to show in this format.'}</pre>
      <span className="tiny">Check the metadata before submitting. Unclassified records use @misc.</span>
    </>
  );
}

function BibliographyModal({ close }: { close: () => void }) {
  const review = useExplore((d) => d.review);
  const [format, setFormat] = useState('BibTeX');
  const [text, setText] = useState('');
  const entries = review?.entries.filter((e) => e.cited) ?? [];
  const sources = entries.map((e) => e.source);
  const key = sources.join(',') + entries.map((e) => e.key).join(',');
  useEffect(() => {
    call<string>('review.format', { sources, format }).then(setText, fail);
  }, [format, key]); // eslint-disable-line react-hooks/exhaustive-deps
  const included = review?.entries.filter((e) => e.decision === 'Included' && !e.cited) ?? [];
  return (
    <>
      <ModalHead title="Bibliography" close={close} />
      <div className="flex wrap">
        <Btn
          variant="outline"
          disabled={!included.length}
          onClick={async () => {
            await call('review.update', { sources: included.map((e) => e.source), cited: true });
            loadReview();
          }}
        >
          <Plus size={15} />
          Add all included ({included.length})
        </Btn>
        <div className="grow" />
        <select className="select" value={format} onChange={(e) => setFormat(e.target.value)} aria-label="Format">
          {['BibTeX', 'LaTeX', 'Markdown', 'References', 'DOI'].map((f) => (
            <option key={f}>{f}</option>
          ))}
        </select>
        <Btn variant="outline" disabled={!entries.length} onClick={() => (navigator.clipboard.writeText(text), toast('Copied'))}>
          <Copy size={15} />
          Copy
        </Btn>
        <Btn
          variant="primary"
          disabled={!entries.length}
          onClick={async () => {
            const target = await bridge.saveFile({
              title: 'Save bibliography',
              defaultPath: 'references.bib',
              extension: 'bib',
              name: 'BibTeX',
            });
            if (!target) return;
            await call('review.export', { sources, target }).then(() => toast('Bibliography saved'), fail);
          }}
        >
          <Download size={15} />
          Save .bib…
        </Btn>
      </div>
      {entries.length ? (
        <div style={{ maxHeight: 220, overflow: 'auto', borderTop: '1px solid var(--line)' }}>
          {entries.map((e) => (
            <div key={e.source} className="tag-row">
              <code className="tiny" style={{ minWidth: 150 }}>
                {e.key}
              </code>
              <span className="grow ellipsis">{e.paper.title}</span>
              <Btn
                variant="icon sm"
                tip="Edit citation key"
                onClick={async () => {
                  const value = await prompt({ title: 'Citation key', value: e.key, ok: 'Save' });
                  if (value) call('review.renameKey', { source: e.source, key: value }).then(loadReview, fail);
                }}
              >
                <Pencil size={13} />
              </Btn>
              <Btn variant="icon sm" tip="Remove from bibliography" onClick={() => call('review.update', { sources: [e.source], cited: false }).then(loadReview)}>
                <X size={14} />
              </Btn>
            </div>
          ))}
        </div>
      ) : (
        <div className="notice">Cite papers from the review, or add all included papers.</div>
      )}
      {entries.length > 0 && <pre>{text}</pre>}
    </>
  );
}

// ---- online search ----

function OnlineSearch({ onClose }: { onClose: () => void }) {
  const review = useExplore((d) => d.review);
  const [query, setQuery] = useState(String(review?.settings.online_query ?? ''));
  const [results, setResults] = useState<Reference[] | null>(null);
  const [checked, setChecked] = useState<Set<string>>(new Set());
  const [running, setRunning] = useState<Running<{ papers: Reference[]; notice: string }> | null>(null);
  const [message, setMessage] = useState('');
  const [notice, setNotice] = useState('');
  const known = useMemo(
    () => new Map(review?.entries.flatMap((e) => [e.paper.id, e.paper.doi].filter(Boolean).map((id) => [id, e] as const)) ?? []),
    [review],
  );
  const search = async () => {
    if (!query.trim()) return;
    running?.cancel();
    setMessage('Searching scholarly metadata…');
    setNotice('');
    try {
      const job = await start<{ papers: Reference[]; notice: string }>('review.search', { query });
      setRunning(job);
      const { papers: found, notice } = await job.done;
      setResults(found);
      setNotice(notice);
      setChecked(new Set());
      setMessage(found.length ? '' : 'No works found. Try other words, a DOI or an author.');
    } catch (error) {
      setMessage(isCancelled(error) ? 'Search cancelled.' : (error as Error).message);
    } finally {
      setRunning(null);
    }
  };
  const add = async (papers: Reference[]) => {
    await call('review.add', { papers });
    await loadReview();
    toast(`Added ${papers.length} paper${papers.length === 1 ? '' : 's'} to the review`);
  };
  return (
    <div className="screen">
      <div className="results-bar" style={{ gap: 10 }}>
        <form
          className="field grow"
          onSubmit={(e) => {
            e.preventDefault();
            search();
          }}
        >
          <Globe size={15} />
          <input autoFocus placeholder="Topic, title, author, DOI or OpenAlex ID" value={query} onChange={(e) => setQuery(e.target.value)} />
        </form>
        {running ? (
          <Btn variant="outline" onClick={() => running.cancel()}>
            Cancel
          </Btn>
        ) : (
          <Btn variant="primary" onClick={search} disabled={!query.trim()}>
            Search
          </Btn>
        )}
        <Btn variant="icon" tip="Close search" onClick={onClose}>
          <X size={17} />
        </Btn>
      </div>
      {checked.size > 0 && results && (
        <div className="results-bar">
          <small>{checked.size} selected</small>
          <Btn variant="primary" onClick={() => add(results.filter((r) => checked.has(r.id))).then(() => setChecked(new Set()))}>
            <Plus size={15} />
            Add to review
          </Btn>
        </div>
      )}
      {notice && (
        <div className="notice warn" style={{ margin: '10px 18px 0' }}>
          <CircleAlert size={16} />
          <span className="grow">{notice}</span>
          <Btn variant="icon sm" tip="Dismiss" onClick={() => setNotice('')}>
            <X size={13} />
          </Btn>
        </div>
      )}
      <div className="scroll">
        {message && <div className="empty">{running ? <Loader className="spin" size={20} /> : null}{message}</div>}
        {!results && !message && (
          <div className="empty">
            <Globe size={26} />
            <span>Search Crossref, OpenAlex, Semantic Scholar and more. Only your query is sent.</span>
          </div>
        )}
        {results?.map((r) => {
          const inReview = known.get(r.id) ?? (r.doi ? known.get(r.doi) : undefined);
          return (
            <div key={r.id} className="candidate" style={{ cursor: 'default' }}>
              <input
                type="checkbox"
                aria-label="Select"
                checked={checked.has(r.id)}
                onChange={() => setChecked((c) => (c.has(r.id) ? (c.delete(r.id), new Set(c)) : new Set(c.add(r.id))))}
              />
              <div className="grow col" style={{ gap: 4 }}>
                <b className="selectable">{r.title}</b>
                <div className="meta" style={{ margin: 0 }}>
                  <span className="ellipsis">{authorList(r.authors.replace(/;/g, ','), 3)}</span>
                  {r.year && <span>· {r.year}</span>}
                  {r.venue && <span className="ellipsis">· {r.venue}</span>}
                </div>
                {r.abstract && <p className="summary two selectable">{r.abstract}</p>}
                <div className="flex wrap">
                  {inReview ? (
                    <>
                      <span className="decision Included">In review</span>
                      <Btn variant="outline" onClick={() => removeFromReview([inReview])}>
                        <X size={14} />
                        Remove from review
                      </Btn>
                    </>
                  ) : (
                    <Btn variant="outline" onClick={() => add([r])}>
                      <Plus size={14} />
                      Add to review
                    </Btn>
                  )}
                  <Btn variant="outline" onClick={() => preview(r)}>
                    <Eye size={14} />
                    Preview
                  </Btn>
                  <Btn variant="outline" onClick={(e) => addToLibraryMenu(e.currentTarget, r)}>
                    <BookOpen size={14} />
                    Add to library
                  </Btn>
                  {externalLink(r) && (
                    <Btn onClick={() => bridge.openExternal(externalLink(r))}>
                      <ExternalLink size={14} />
                      Open page
                    </Btn>
                  )}
                </div>
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
}

// ---- review list ----

const Candidate = memo(function Candidate({
  entry,
  active,
  checked,
  onSelect,
  onCheck,
}: {
  entry: ReviewEntry;
  active: boolean;
  checked: boolean;
  onSelect: (source: number) => void;
  onCheck: (source: number) => void;
}) {
  return (
    <div
      className={`candidate ${active ? 'active' : ''}`}
      data-source={entry.source}
      onClick={() => onSelect(entry.source)}
      role="option"
      aria-selected={active}
    >
      <input
        type="checkbox"
        aria-label="Select paper"
        checked={checked}
        onClick={(e) => e.stopPropagation()}
        onChange={() => onCheck(entry.source)}
      />
      <div className="grow">
        <b className="two">{entry.paper.title}</b>
        <div className="meta" style={{ margin: '3px 0 0', fontSize: 12 }}>
          <span className="ellipsis">{shortAuthors(entry.paper.authors) || 'Unknown authors'}</span>
          {entry.paper.year && <span>· {entry.paper.year}</span>}
          {localPath(entry.paper) && <span>· In library</span>}
        </div>
      </div>
      <span className={`decision ${entry.decision}`}>{LABEL[entry.decision]}</span>
    </div>
  );
});

function ReviewDetails({ entry, review, onDecide }: { entry: ReviewEntry; review: number | null; onDecide: (d: Decision | 'Unreviewed') => void }) {
  const [note, setNote] = useState(entry.note);
  // The note belongs to the review it was typed in, even if another review is open when it saves.
  const save = useDebounced(
    (source: number, value: string) => call('review.update', { sources: [source], note: value, review }).then(loadReview),
    500,
  );
  const paper = entry.paper;
  const local = localPath(paper);
  return (
    <div className="details scroll">
      <div className="row">
        <span className="label">Screening</span>
        <Btn variant="outline" onClick={() => showModal((close) => <CiteModal close={close} sources={[entry.source]} />, { large: true })}>
          <Quote size={14} />
          Cite <kbd>C</kbd>
        </Btn>
      </div>
      <h2 className="selectable">{paper.title}</h2>
      {paper.authors && <div className="sub selectable">{paper.authors.split(';').join(', ')}</div>}
      <small>{[paper.venue, paper.year].filter(Boolean).join(' · ') || 'Venue unknown'}</small>
      <div className="decisions">
        {DECISIONS.map((d) => {
          const Icon = DECISION_ICON[d as keyof typeof DECISION_ICON];
          return (
            <Btn key={d} variant={`outline ${d} ${entry.decision === d ? 'chosen' : ''}`} onClick={() => onDecide(entry.decision === d ? 'Unreviewed' : d)}>
              <Icon size={15} />
              {LABEL[d]} <kbd>{d[0]}</kbd>
            </Btn>
          );
        })}
      </div>
      <h3 style={{ marginTop: 8 }}>Abstract</h3>
      <p className="sub selectable" style={{ fontSize: 14 }}>
        {paper.abstract || 'No abstract available.'}
      </p>
      <b style={{ fontSize: 13 }}>
        Review note <kbd>N</kbd>
      </b>
      <div className="field">
        <textarea
          id="review-note"
          rows={3}
          value={note}
          placeholder="Add a note about this decision…"
          onChange={(e) => {
            setNote(e.target.value);
            save(entry.source, e.target.value);
          }}
          onKeyDown={(e) => e.key === 'Escape' && (e.currentTarget.blur(), e.stopPropagation())}
        />
      </div>
      <div className="flex wrap">
        {local ? (
          <Btn variant="outline" onClick={() => preview(paper, true)}>
            <BookOpen size={14} />
            Open paper <kbd>Space</kbd>
          </Btn>
        ) : (
          <>
            <Btn variant="outline" onClick={() => preview(paper)}>
              <Eye size={14} />
              Preview <kbd>Space</kbd>
            </Btn>
            <Btn variant="outline" onClick={(e) => addToLibraryMenu(e.currentTarget, paper)}>
              <Plus size={14} />
              Add to library
            </Btn>
          </>
        )}
        {externalLink(paper) && (
          <Btn onClick={() => bridge.openExternal(externalLink(paper))}>
            <ExternalLink size={14} />
            {paper.doi ? 'DOI' : 'Paper page'}
          </Btn>
        )}
        <Btn onClick={() => removeFromReview([entry])}>
          <Trash2 size={14} />
          Remove from review
        </Btn>
        <span className="tiny">
          Key <code>{entry.key}</code>
        </span>
      </div>
    </div>
  );
}

function ReviewList() {
  const review = useExplore((d) => d.review);
  const query = useApp((s) => s.query);
  const [tab, setTab] = useState<'All' | Decision>('All');
  const [selected, setSelected] = useState<number | null>(null);
  const [checked, setChecked] = useState<Set<number>>(new Set());
  const [online, setOnline] = useState(false);
  const [history, setHistory] = useState<ReviewEntry[][]>([]);
  const list = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const open = () => {
      sessionStorage.removeItem('openOnline');
      setOnline(true);
    };
    if (sessionStorage.getItem('openOnline')) open();
    window.addEventListener('papercraft:online', open);
    return () => window.removeEventListener('papercraft:online', open);
  }, []);

  const entries = review?.entries ?? [];
  const counts = useMemo(() => {
    const c: Record<string, number> = { All: entries.length, Unreviewed: 0, Included: 0, Maybe: 0, Excluded: 0 };
    for (const e of entries) c[e.decision]++;
    return c;
  }, [entries]);
  const shown = useMemo(
    () => entries.filter((e) => (tab === 'All' || e.decision === tab) && matchesQuery(e.paper, query)),
    [entries, tab, query],
  );
  const current = shown.find((e) => e.source === selected) ?? shown[0];

  useEffect(() => {
    list.current?.querySelector('.candidate.active')?.scrollIntoView({ block: 'nearest' });
  }, [current?.source]);

  const decide = useCallback(
    async (sources: number[], decision: Decision | 'Unreviewed') => {
      const before = entries.filter((e) => sources.includes(e.source));
      if (!before.length) return;
      setHistory((h) => [...h.slice(-30), before]);
      await call('review.update', { sources, decision }).catch(fail);
      if (sources.length === 1 && decision !== 'Unreviewed') {
        const index = shown.findIndex((e) => e.source === sources[0]);
        const next = [...shown.slice(index + 1), ...shown.slice(0, index)].find((e) => e.decision === 'Unreviewed' && e.source !== sources[0]);
        if (next) setSelected(next.source);
      }
      await loadReview();
    },
    [entries, shown],
  );
  const undo = async () => {
    const last = history.at(-1);
    if (!last) return;
    setHistory((h) => h.slice(0, -1));
    const review = data.review?.current;
    const byDecision = new Map<Decision, number[]>();
    for (const e of last) byDecision.set(e.decision, [...(byDecision.get(e.decision) ?? []), e.source]);
    for (const [decision, sources] of byDecision) await call('review.update', { sources, decision, review }).catch(fail);
    await loadReview();
    setSelected(last[0].source);
  };
  useEffect(() => {
    setHistory([]);
    setChecked(new Set());
  }, [review?.current]);
  useEffect(() => {
    setChecked((c) => new Set(review?.entries.map((e) => e.source).filter((s) => c.has(s))));
  }, [review]);
  const toggleCheck = useCallback(
    (source: number) => setChecked((c) => (c.has(source) ? (c.delete(source), new Set(c)) : new Set(c.add(source)))),
    [],
  );

  useEffect(() => {
    const key = (e: KeyboardEvent) => {
      if ((e.target as HTMLElement).matches('input:not([type=checkbox]), textarea, select') || e.ctrlKey || e.metaKey || e.altKey || online) return;
      if (document.querySelector('.veil, .popover')) return;
      const k = e.key.toLowerCase();
      const index = shown.findIndex((x) => x.source === current?.source);
      if (k === 'j' || k === 'arrowdown') {
        e.preventDefault();
        if (shown[index + 1]) setSelected(shown[index + 1].source);
      } else if (k === 'k' || k === 'arrowup') {
        e.preventDefault();
        if (index > 0) setSelected(shown[index - 1].source);
      } else if (k in DECISION_KEYS && current) {
        e.preventDefault();
        decide(checked.size ? [...checked] : [current.source], DECISION_KEYS[k]);
      } else if (k === 'c' && current) {
        e.preventDefault();
        showModal((close) => <CiteModal close={close} sources={checked.size ? [...checked] : [current.source]} />, { large: true });
      } else if (k === 'n') {
        e.preventDefault();
        document.getElementById('review-note')?.focus();
      } else if (k === 'x' && current) {
        e.preventDefault();
        toggleCheck(current.source);
      } else if (k === ' ' && current) {
        e.preventDefault();
        preview(current.paper, true);
      } else if (k === 'z' && history.length) undo();
      else if (k === 'escape' && checked.size) setChecked(new Set());
    };
    window.addEventListener('keydown', key);
    return () => window.removeEventListener('keydown', key);
  });

  if (online) return <OnlineSearch onClose={() => setOnline(false)} />;
  const tabs: ('All' | Decision)[] = ['All', 'Unreviewed', 'Included', 'Maybe', 'Excluded'];
  return (
    <>
      <div className="tabs">
        {tabs.map((t) => (
          <Btn key={t} className={`tab ${tab === t ? 'active' : ''}`} onClick={() => setTab(t)}>
            {t === 'All' ? 'All' : t} <span>{counts[t]}</span>
          </Btn>
        ))}
        <div className="grow" />
        <Btn
          variant="outline"
          onClick={(e) =>
            openMenu(
              e.currentTarget,
              () => (
                <>
                  <MenuItem icon={<Globe size={15} />} onClick={() => setOnline(true)}>
                    Search online…
                  </MenuItem>
                  <MenuItem icon={<Sprout size={15} />} onClick={() => call('review.addLibrary', { scope: 'seed' }).then((r) => setData({ review: r }), fail)}>
                    All Seed papers
                  </MenuItem>
                  <MenuItem icon={<BookOpen size={15} />} onClick={() => call('review.addLibrary', { scope: 'all' }).then((r) => setData({ review: r }), fail)}>
                    Every paper in this folder
                  </MenuItem>
                  <MenuItem icon={<Network size={15} />} disabled={!data.graph?.nodes.length} onClick={() => call('review.addLibrary', { scope: 'map' }).then((r) => setData({ review: r }), fail)}>
                    Every paper on the citation map
                  </MenuItem>
                </>
              ),
              'end',
            )
          }
        >
          <Plus size={15} />
          Add papers
        </Btn>
        <Btn variant="outline" onClick={() => showModal((close) => <BibliographyModal close={close} />, { large: true })}>
          <BookOpen size={15} />
          Bibliography
        </Btn>
      </div>
      <div className="split">
        <div className="screen">
          <div className="results-bar">
            <small>{checked.size ? `${checked.size} selected` : `${shown.length} paper${shown.length === 1 ? '' : 's'}`}</small>
            <div className="flex" style={{ gap: 4 }}>
              {checked.size > 0 && (
                <>
                  {DECISIONS.map((d) => (
                    <Btn key={d} className={`decision ${d}`} onClick={() => decide([...checked], d)}>
                      {LABEL[d]}
                    </Btn>
                  ))}
                  {shown.some((x) => !checked.has(x.source)) && <Btn onClick={() => setChecked(new Set(shown.map((x) => x.source)))}>Select all</Btn>}
                  <Btn onClick={() => showModal((close) => <CiteModal close={close} sources={[...checked]} />, { large: true })}>
                    <Quote size={14} />
                    Cite
                  </Btn>
                  <Btn
                    variant="icon"
                    tip="Remove from review"
                    onClick={() => removeFromReview(entries.filter((x) => checked.has(x.source)))}
                  >
                    <Trash2 size={15} />
                  </Btn>
                  <Btn variant="icon" tip="Clear selection" onClick={() => setChecked(new Set())}>
                    <X size={15} />
                  </Btn>
                </>
              )}
              {history.length > 0 && (
                <Btn onClick={undo}>
                  <Undo2 size={14} />
                  Undo
                </Btn>
              )}
              <Btn
                variant="icon"
                tip="Keyboard shortcuts"
                onClick={(e) =>
                  openMenu(
                    e.currentTarget,
                    () => (
                      <div className="col" style={{ padding: 10, gap: 6, fontSize: 13 }}>
                        {[
                          ['J / K', 'Next / previous paper'],
                          ['I / M / E', 'Include, maybe, exclude'],
                          ['U', 'Clear decision'],
                          ['X', 'Check paper'],
                          ['C', 'Cite'],
                          ['N', 'Review note'],
                          ['Space', 'Open paper'],
                          ['Z', 'Undo decision'],
                          ['/', 'Search'],
                        ].map(([k, label]) => (
                          <div key={k} className="row" style={{ gap: 18 }}>
                            <kbd>{k}</kbd>
                            <span className="sub">{label}</span>
                          </div>
                        ))}
                      </div>
                    ),
                    'end',
                  )
                }
              >
                <Keyboard size={16} />
              </Btn>
            </div>
          </div>
          <div className="scroll" ref={list} role="listbox" aria-label="Review papers">
            {shown.map((entry) => (
              <Candidate
                key={entry.source}
                entry={entry}
                active={entry.source === current?.source}
                checked={checked.has(entry.source)}
                onSelect={setSelected}
                onCheck={toggleCheck}
              />
            ))}
            {!shown.length && (
              <div className="empty">
                {entries.length ? 'No papers match.' : 'This review is empty.'}
                <Btn variant="outline" onClick={() => setOnline(true)}>
                  <Globe size={15} />
                  Search online
                </Btn>
              </div>
            )}
          </div>
        </div>
        {current && (
          <ReviewDetails
            key={`${review?.current}:${current.source}`}
            entry={current}
            review={review?.current ?? null}
            onDecide={(d) => decide([current.source], d)}
          />
        )}
      </div>
    </>
  );
}

function ReviewPicker() {
  const review = useExplore((d) => d.review);
  const active = review?.reviews.find((r) => r.id === review.current);
  const create = async () => {
    let seeds = false;
    const name = await prompt({
      title: 'New review',
      label: 'Review name',
      placeholder: 'e.g. Efficient attention',
      ok: 'Create',
      extra: (
        <label className="check">
          <input type="checkbox" onChange={(e) => (seeds = e.target.checked)} />
          Start with this folder’s Seed papers
        </label>
      ),
    });
    if (name) call<ReviewState>('review.create', { name, seeds }).then((r) => setData({ review: r }), fail);
  };
  return (
    <div className="flex">
      <Btn
        className="review-title"
        onClick={(e) =>
          openMenu(e.currentTarget, () => (
            <>
              <div className="label">Reviews in this folder</div>
              {review?.reviews.map((r) => (
                <MenuItem key={r.id} checked={r.id === review.current} onClick={() => call<ReviewState>('review.select', { id: r.id }).then((s) => setData({ review: s }), fail)}>
                  <div>
                    {r.name}
                    <div className="tiny">
                      {r.reviewed} of {r.total} screened
                    </div>
                  </div>
                </MenuItem>
              ))}
              <div className="sep" />
              <MenuItem icon={<Plus size={15} />} onClick={create}>
                New review…
              </MenuItem>
              {active && (
                <MenuItem
                  icon={<Pencil size={15} />}
                  onClick={async () => {
                    const name = await prompt({ title: 'Rename review', value: active.name, ok: 'Rename' });
                    if (name) call<ReviewState>('review.rename', { id: active.id, name }).then((s) => setData({ review: s }), fail);
                  }}
                >
                  Rename review…
                </MenuItem>
              )}
              {active && review && review.reviews[0]?.id !== active.id && (
                <MenuItem
                  icon={<Trash2 size={15} />}
                  danger
                  onClick={async () => {
                    const answer = await ask({
                      title: `Delete “${active.name}”?`,
                      body: 'Its decisions, notes and bibliography are removed. Papers stay in your library.',
                      actions: [{ label: 'Delete review', value: 'delete', danger: true }],
                    });
                    if (answer) call<ReviewState>('review.delete', { id: active.id }).then((s) => setData({ review: s }), fail);
                  }}
                >
                  Delete review
                </MenuItem>
              )}
            </>
          ))
        }
      >
        {active?.name ?? 'Review'}
        <ChevronDown size={17} />
      </Btn>
      <Btn variant="outline icon" tip="New review" onClick={create}>
        <Plus size={16} />
      </Btn>
    </div>
  );
}

// ---- citation map ----

function levelLabel(level: number) {
  if (level === 0) return 'Seed papers';
  if (level < 0) return `Cited by · ${-level}`;
  return `Level ${level}`;
}

async function loadMap(depth?: number, parentDepth = 0, latest = false) {
  const graph = await call<Graph | null>('map.state', { depth, parentDepth, latest });
  setData({
    graph,
    mapStatus: graph?.saved
      ? `Saved map · ${new Date(graph.saved * 1000).toLocaleString(undefined, { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' })}${
          graph.changed ? ' · folder changed, rebuild to update' : ''
        }`
      : graph?.nodes.length
        ? 'Build the map to discover the references of your Seed papers.'
        : '',
  });
}

async function runMapJob(method: string, params: object, initial: string) {
  if (data.mapJob) return;
  setData({ mapStatus: initial });
  try {
    const job = await start<Graph>(method, params, (progress) => {
      if (progress.graph) setData({ graph: progress.graph });
      if (progress.status) setData({ mapStatus: progress.status });
    });
    setData({ mapJob: job });
    const graph = await job.done;
    setData({
      graph,
      mapStatus: graph.complete && !graph.warnings.length ? 'Map saved · reopen this folder to restore it instantly.' : 'Partial map · select a paper to inspect or expand it.',
    });
  } catch (error) {
    setData({ mapStatus: isCancelled(error) ? 'Stopped. Discovered references were kept.' : (error as Error).message });
  } finally {
    setData({ mapJob: null });
  }
}

function buildMap(refresh = false) {
  const graph = data.graph;
  runMapJob('map.build', { depth: graph?.depth ?? 1, parentDepth: graph?.parentDepth ?? 0, refresh }, 'Reading PDF bibliographies and checking online references…');
}

function NodeCard({ node, focus, dim, onClick, count }: { node: Reference; focus: boolean; dim: boolean; onClick: () => void; count: number }) {
  const byPath = store.get().byPath;
  const inLibrary = node.local_paths.some((p) => byPath.has(p));
  const seed = node.local_paths.some((p) => byPath.get(p)?.seed);
  return (
    <button
      type="button"
      id={'node-' + node.id}
      data-id={node.id}
      className={`node ${focus ? 'focus' : ''} ${dim ? 'dim' : ''} ${seed ? 'seed' : ''} ${inLibrary ? 'local' : ''}`}
      onClick={onClick}
    >
      <small className="ellipsis" style={{ maxWidth: '100%' }}>
        {[shortAuthors(node.authors), node.year].filter(Boolean).join(' · ') || 'Unknown'}
      </small>
      <b className="two" style={{ fontSize: 13, fontWeight: 600 }}>
        {node.title}
      </b>
      <div className="flags">
        {count > 0 && <span>Cited {count}×</span>}
        {inLibrary && !seed && <span>· In library</span>}
        {node.needs_doi && (
          <span className="warning" title="No unique match was found">
            <CircleAlert size={12} />
          </span>
        )}
        {(node.references_status === 'Checking references…' || node.lookup_status === 'Matching paper…') && <Loader size={11} className="spin" />}
      </div>
    </button>
  );
}

function MapDetails({ node, graph, onSelect }: { node: Reference; graph: Graph; onSelect: (id: string) => void }) {
  const detail = useExplore((d) => d.details[node.id]);
  const review = useExplore((d) => d.review);
  const running = useExplore((d) => !!d.mapJob);
  const byId = useMemo(() => new Map(graph.nodes.map((n) => [n.id, n])), [graph]);
  const parents = graph.edges.filter(([, b]) => b === node.id).map(([a]) => byId.get(a)).filter((n): n is Reference => !!n);
  const children = graph.edges.filter(([a]) => a === node.id).length;
  const level = graph.levels[node.id] ?? 0;
  const local = localPath(node);
  const inReview = review?.entries.find((e) => e.paper.id === node.id || (node.doi && e.paper.doi === node.doi) || e.paper.local_paths.some((p) => node.local_paths.includes(p)));
  useEffect(() => {
    if (node.abstract || data.details[node.id] || (!node.doi && !node.openalex_id && !node.citation && !node.title)) return;
    setData({ details: { ...data.details, [node.id]: { loading: true, message: 'Fetching abstract…' } } });
    start<{ paper: Reference; message: string }>('map.details', { identity: node.id })
      .then((job) => job.done)
      .then((result) => {
        const graph = data.graph;
        if (graph) setData({ graph: { ...graph, nodes: graph.nodes.map((n) => (n.id === node.id ? result.paper : n)) } });
        setData({ details: { ...data.details, [node.id]: { loading: false, message: result.message } } });
      })
      .catch((error) => setData({ details: { ...data.details, [node.id]: { loading: false, message: (error as Error).message } } }));
  }, [node.id, node.abstract]); // eslint-disable-line react-hooks/exhaustive-deps
  return (
    <div className="details scroll" style={{ flexBasis: 'min(34%, 440px)' }}>
      <span className="label">{levelLabel(level)}</span>
      <h2 className="selectable">{node.title}</h2>
      {node.authors && <div className="sub selectable">{node.authors.split(';').join(', ')}</div>}
      <small>{[node.venue, node.year].filter(Boolean).join(' · ') || 'Venue unknown'}</small>
      {(node.lookup_status || node.references_status) && <span className="tiny">{[node.lookup_status, node.references_status].filter(Boolean).join(' · ')}</span>}
      <div className="flex wrap">
        {level >= 0 && level < 4 && (
          <Btn variant="primary" disabled={running} onClick={() => runMapJob('map.expand', { identity: node.id }, 'Fetching references for the selected paper…')}>
            <Network size={15} />
            {children ? 'Refresh references' : 'Expand references'}
          </Btn>
        )}
        {local ? (
          <Btn variant="outline" onClick={() => openPaper(local)}>
            <BookOpen size={14} />
            Open paper
          </Btn>
        ) : (
          <>
            <Btn variant="outline" onClick={() => preview(node)}>
              <Eye size={14} />
              Preview
            </Btn>
            <Btn variant="outline" onClick={(e) => addToLibraryMenu(e.currentTarget, node)}>
              <Plus size={14} />
              Add to library
            </Btn>
          </>
        )}
        {inReview ? (
          <>
            <span className="decision Included">In review</span>
            <Btn variant="outline" onClick={() => removeFromReview([inReview])}>
              <X size={14} />
              Remove from review
            </Btn>
          </>
        ) : (
          <Btn variant="outline" onClick={() => call<ReviewState & { ids: number[] }>('review.add', { papers: [node] }).then((r) => (setData({ review: r }), toast('Added to the review')), fail)}>
            <List size={14} />
            Add to review
          </Btn>
        )}
        {externalLink(node) && (
          <Btn onClick={() => bridge.openExternal(externalLink(node))}>
            <ExternalLink size={14} />
            Open page
          </Btn>
        )}
        {node.needs_doi && (
          <Btn
            onClick={async () => {
              const doi = await prompt({ title: 'Link DOI', label: 'DOI for this paper', placeholder: '10.1234/example', ok: 'Link' });
              if (doi) call('map.linkDoi', { identity: node.id, doi }).then(() => toast('DOI linked. Rebuild the map to use it.'), fail);
            }}
          >
            <Link2 size={14} />
            Link DOI…
          </Btn>
        )}
      </div>
      <h3 style={{ marginTop: 6 }}>Abstract</h3>
      <p className="sub selectable" style={{ fontSize: 14 }}>
        {node.abstract || (detail?.loading ? 'Fetching abstract…' : detail?.message || 'No abstract available.')}
      </p>
      {node.citation && (
        <>
          <b style={{ fontSize: 13 }}>Original citation</b>
          <p className="tiny selectable">{node.citation}</p>
        </>
      )}
      <b style={{ fontSize: 13 }}>Cited by on this map · {parents.length}</b>
      <div className="col" style={{ gap: 2 }}>
        {parents.map((p) => (
          <Btn key={p.id} className="related" onClick={() => onSelect(p.id)}>
            <ArrowUpRight size={14} />
            <span className="ellipsis">
              {[shortAuthors(p.authors), p.year].filter(Boolean).join(' · ')} — {p.title}
            </span>
          </Btn>
        ))}
        {!parents.length && <small>No incoming links on this map.</small>}
      </div>
      <small>{children} references on this map</small>
    </div>
  );
}

interface ColumnOptions {
  sort: string;
  query: string;
  yearMin: string;
  yearMax: string;
  citedMin: string;
  citedMax: string;
  venue: string | null;
  availability: 'all' | 'local' | 'reference';
}

const DEFAULT_COLUMN: ColumnOptions = {
  sort: 'incoming_desc',
  query: '',
  yearMin: '',
  yearMax: '',
  citedMin: '',
  citedMax: '',
  venue: null,
  availability: 'all',
};

const SORTS: [string, string][] = [
  ['incoming_desc', 'Most cited on this map'],
  ['incoming_asc', 'Least cited on this map'],
  ['year_desc', 'Newest first'],
  ['year_asc', 'Oldest first'],
  ['title_asc', 'Title A–Z'],
  ['title_desc', 'Title Z–A'],
  ['authors_asc', 'Author A–Z'],
  ['venue_asc', 'Venue A–Z'],
];

// Column options outlive map updates and reset with the folder.
let columnOptions: Record<number, ColumnOptions> = {};
let columnRoot = '';

const filterCount = (o: ColumnOptions) =>
  [o.query.trim(), o.yearMin || o.yearMax, o.citedMin || o.citedMax, o.venue !== null, o.availability !== 'all'].filter(Boolean).length;

const publicationYear = (paper: Reference) => (/^\d+$/.test(paper.year) && Number(paper.year) > 0 ? Number(paper.year) : null);

function columnMatches(paper: Reference, count: number, o: ColumnOptions) {
  const q = o.query.trim().toLowerCase();
  if (q && !`${paper.title} ${paper.authors} ${paper.year} ${paper.venue} ${paper.doi} ${paper.openalex_id} ${paper.citation}`.toLowerCase().includes(q)) return false;
  const year = publicationYear(paper);
  if (o.yearMin || o.yearMax) {
    if (year === null) return false;
    if (o.yearMin && year < Number(o.yearMin)) return false;
    if (o.yearMax && year > Number(o.yearMax)) return false;
  }
  if (o.citedMin !== '' && count < Number(o.citedMin)) return false;
  if (o.citedMax !== '' && count > Number(o.citedMax)) return false;
  if (o.venue !== null && paper.venue.toLowerCase() !== o.venue.toLowerCase()) return false;
  if (o.availability === 'local' && !paper.local_paths.length) return false;
  if (o.availability === 'reference' && paper.local_paths.length) return false;
  return true;
}

function orderColumn(papers: Reference[], counts: Map<string, number>, sort: string) {
  const [field, direction] = sort.split('_');
  // Bibliography order breaks ties in the incoming count.
  const base = field === 'incoming' ? papers : [...papers].sort((a, b) => a.title.localeCompare(b.title) || a.id.localeCompare(b.id));
  const value = (p: Reference): number | string | null =>
    field === 'incoming' ? counts.get(p.id) ?? 0 : field === 'year' ? publicationYear(p) : (p[field as 'title'] || '').toLowerCase() || null;
  const known = base.filter((p) => value(p) !== null);
  const unknown = base.filter((p) => value(p) === null);
  const sign = direction === 'desc' ? -1 : 1;
  known.sort((a, b) => {
    const x = value(a)!;
    const y = value(b)!;
    return (x < y ? -1 : x > y ? 1 : 0) * sign;
  });
  return [...known, ...unknown];
}

function ColumnFilter({ level, nodes, counts, onChange }: { level: number; nodes: Reference[]; counts: Map<string, number>; onChange: () => void }) {
  const [o, setO] = useState<ColumnOptions>(columnOptions[level] ?? DEFAULT_COLUMN);
  const venues = useMemo(() => [...new Set(nodes.map((n) => n.venue).filter(Boolean))].sort((a, b) => a.localeCompare(b)), [nodes]);
  const set = (patch: Partial<ColumnOptions>) => {
    const next = { ...o, ...patch };
    setO(next);
    columnOptions = { ...columnOptions, [level]: next };
    onChange();
  };
  const visible = nodes.filter((n) => columnMatches(n, counts.get(n.id) ?? 0, o)).length;
  const field = (label: string, key: keyof ColumnOptions, placeholder: string) => (
    <label className="stack" style={{ fontWeight: 500, fontSize: 12 }}>
      {label}
      <div className="field">
        <input inputMode="numeric" placeholder={placeholder} value={o[key] as string} onChange={(e) => set({ [key]: e.target.value.replace(/\D/g, '') })} />
      </div>
    </label>
  );
  return (
    <div className="col" style={{ width: 300, padding: 8, gap: 10 }}>
      <div className="row">
        <b style={{ fontSize: 13 }}>{levelLabel(level)}</b>
        <small>
          {visible} of {nodes.length} shown
        </small>
      </div>
      <label className="stack" style={{ fontWeight: 500, fontSize: 12 }}>
        Sort
        <select className="select" value={o.sort} onChange={(e) => set({ sort: e.target.value })}>
          {SORTS.map(([value, label]) => (
            <option key={value} value={value}>
              {label}
            </option>
          ))}
        </select>
      </label>
      <label className="field">
        <Search size={14} />
        <input autoFocus placeholder="Title, author, year, venue, DOI…" value={o.query} onChange={(e) => set({ query: e.target.value })} />
      </label>
      <div className="form" style={{ gap: 8 }}>
        {field('Year from', 'yearMin', 'Any')}
        {field('Year to', 'yearMax', 'Any')}
        {field('Cited at least', 'citedMin', '0')}
        {field('Cited at most', 'citedMax', 'Any')}
      </div>
      <label className="stack" style={{ fontWeight: 500, fontSize: 12 }}>
        Conference or journal
        <select
          className="select"
          value={o.venue === null ? '\u0000all' : o.venue}
          onChange={(e) => set({ venue: e.target.value === '\u0000all' ? null : e.target.value })}
        >
          <option value={'\u0000all'}>All venues</option>
          <option value="">Unknown venue</option>
          {venues.map((v) => (
            <option key={v} value={v}>
              {v}
            </option>
          ))}
        </select>
      </label>
      <label className="stack" style={{ fontWeight: 500, fontSize: 12 }}>
        PDF
        <select className="select" value={o.availability} onChange={(e) => set({ availability: e.target.value as ColumnOptions['availability'] })}>
          <option value="all">All papers</option>
          <option value="local">In my folder</option>
          <option value="reference">Not in my folder</option>
        </select>
      </label>
      <div className="row">
        <span className="tiny">Counts use the whole map.</span>
        <Btn variant="link" disabled={!filterCount(o)} onClick={() => set({ ...DEFAULT_COLUMN, sort: o.sort })}>
          Clear filters
        </Btn>
      </div>
    </div>
  );
}

function CitationMap() {
  const graph = useExplore((d) => d.graph);
  const status = useExplore((d) => d.mapStatus);
  const job = useExplore((d) => d.mapJob);
  const papers = useApp((s) => s.papers);
  const query = useApp((s) => s.query);
  const indexing = useApp((s) => !!s.indexing);
  const [selected, setSelected] = useState('');
  const [optionsVersion, setOptionsVersion] = useState(0);
  const [dismissedWarning, setDismissedWarning] = useState('');
  if (job && dismissedWarning) setDismissedWarning('');
  const root = useApp((s) => s.root);
  if (columnRoot !== root) {
    columnRoot = root;
    columnOptions = {};
  }
  const columnsRef = useRef<HTMLDivElement>(null);
  const [paths, setPaths] = useState<string[]>([]);
  const seedKey = papers.filter((p) => p.seed).map((p) => p.path).sort().join('|');

  useEffect(() => {
    if (data.mapJob) return;
    if (!data.graph || data.root !== store.get().root) {
      setData({ root: store.get().root });
      loadMap(undefined, 0, true).catch(fail);
    } else loadMap(data.graph.depth, data.graph.parentDepth).catch(fail);
  }, [seedKey]);

  const counts = useMemo(() => {
    const c = new Map<string, number>();
    if (!graph) return c;
    for (const [a, b] of graph.edges) if (a !== b && (graph.levels[a] ?? 0) < (graph.levels[b] ?? 0)) c.set(b, (c.get(b) ?? 0) + 1);
    return c;
  }, [graph]);

  const columns = useMemo(() => {
    if (!graph) return [];
    const groups = new Map<number, Reference[]>();
    for (let level = -graph.parentDepth; level <= graph.depth; level++) groups.set(level, []);
    for (const node of graph.nodes) {
      const level = graph.levels[node.id];
      if (level !== undefined && groups.has(level)) groups.get(level)!.push(node);
    }
    return [...groups.entries()].map(([level, nodes]) => {
      const options = columnOptions[level] ?? DEFAULT_COLUMN;
      const shown = nodes.filter((n) => columnMatches(n, counts.get(n.id) ?? 0, options));
      return { level, all: nodes, nodes: orderColumn(shown, counts, options.sort), filters: filterCount(options) };
    });
  }, [graph, counts, root, optionsVersion]); // eslint-disable-line react-hooks/exhaustive-deps

  const node = graph?.nodes.find((n) => n.id === selected);

  useLayoutEffect(() => {
    const root = columnsRef.current;
    if (!root || !graph || !selected) return setPaths([]);
    const box = root.getBoundingClientRect();
    const target = root.querySelector(`[data-id="${CSS.escape(selected)}"]`)?.getBoundingClientRect();
    if (!target) return setPaths([]);
    const next: string[] = [];
    for (const [a, b] of graph.edges) {
      if (b !== selected || a === b) continue;
      const source = root.querySelector(`[data-id="${CSS.escape(a)}"]`)?.getBoundingClientRect();
      if (!source) continue;
      const back = source.left > target.left;
      const x1 = (back ? source.left : source.right) - box.left;
      const y1 = source.top + source.height / 2 - box.top;
      const x2 = (back ? target.right + 3 : target.left - 3) - box.left;
      const y2 = target.top + target.height / 2 - box.top;
      if (Math.abs(source.left - target.left) < 2) {
        const bend = x1 + 36;
        next.push(`M${source.right - box.left} ${y1} C${bend} ${y1} ${bend} ${y2} ${target.right - box.left + 3} ${y2}`);
      } else {
        const mid = (x1 + x2) / 2;
        next.push(`M${x1} ${y1} C${mid} ${y1} ${mid} ${y2} ${x2} ${y2}`);
      }
    }
    setPaths(next);
  }, [selected, graph, columns]);

  const select = (id: string) => {
    setSelected(id);
    requestAnimationFrame(() => document.getElementById('node-' + id)?.scrollIntoView({ block: 'nearest', inline: 'nearest', behavior: 'smooth' }));
  };
  const setDepth = (depth: number, parentDepth = graph?.parentDepth ?? 0) => loadMap(depth, parentDepth).catch(fail);
  const seeds = papers.filter((p) => p.seed).length;

  return (
    <>
      <div className="tabs" style={{ gap: 10 }}>
        <b className="flex" style={{ fontSize: 13 }}>
          <Network size={16} />
          Shared roots
        </b>
        <span className="tiny ellipsis grow" title={status}>
          {status}
        </span>
        <label className="flex tiny">
          Depth
          <select className="select" value={graph?.depth ?? 1} disabled={!!job} onChange={(e) => setDepth(Number(e.target.value))} aria-label="Reference depth">
            {[1, 2, 3, 4].map((n) => (
              <option key={n}>{n}</option>
            ))}
          </select>
        </label>
        <label className="flex tiny">
          Cited by
          <select
            className="select"
            value={graph?.parentDepth ?? 0}
            disabled={!!job}
            onChange={(e) => setDepth(graph?.depth ?? 1, Number(e.target.value))}
            aria-label="Citing levels"
          >
            <option value={0}>Off</option>
            <option value={1}>1 level</option>
            <option value={2}>2 levels</option>
          </select>
        </label>
        {job ? (
          <Btn variant="outline" onClick={() => job.cancel()}>
            <Loader size={14} className="spin" />
            Stop
          </Btn>
        ) : (
          <Btn variant="primary" disabled={!seeds || indexing} onClick={() => buildMap(Boolean(graph?.saved))}>
            <RefreshCw size={14} />
            {graph?.saved ? 'Rebuild map' : 'Build map'}
          </Btn>
        )}
      </div>
      {!seeds ? (
        <div className="empty grow">
          <Sprout size={28} />
          <h3>Pick Seed papers to start your map</h3>
          <span className="sub">Explore follows the references of your Seed papers. Move papers to Seed from the library.</span>
          <Btn variant="outline" onClick={() => store.set({ view: 'survey' })}>
            <Layers3 size={15} />
            Survey papers
          </Btn>
        </div>
      ) : (
        <div className="split">
          <div className="screen">
            {graph?.warnings.length && graph.warnings[0] !== dismissedWarning ? (
              <div className="notice warn" style={{ margin: '10px 18px 0' }}>
                <CircleAlert size={16} />
                <span className="grow">{graph.warnings[0]}</span>
                <Btn variant="icon sm" tip="Dismiss" onClick={() => setDismissedWarning(graph.warnings[0])}>
                  <X size={13} />
                </Btn>
              </div>
            ) : null}
            <div className="scroll map" onClick={(e) => e.target === e.currentTarget && setSelected('')}>
              <div className="columns" ref={columnsRef} onClick={(e) => (e.target as Element).classList.contains('column') && setSelected('')}>
                {columns.map(({ level, nodes, all, filters }) => (
                  <div key={level} className="column">
                    <div className="column-head">
                      <span className="label">
                        {levelLabel(level)} · {filters ? `${nodes.length} of ${all.length}` : all.length}
                      </span>
                      <div className="flex" style={{ gap: 2 }}>
                        {filters > 0 && (
                          <Btn
                            variant="icon sm"
                            tip="Clear filters"
                            onClick={() => {
                              columnOptions = { ...columnOptions, [level]: { ...DEFAULT_COLUMN, sort: columnOptions[level]?.sort ?? DEFAULT_COLUMN.sort } };
                              setOptionsVersion((v) => v + 1);
                            }}
                          >
                            <X size={13} />
                          </Btn>
                        )}
                        <Btn
                          className={`tiny column-sort ${filters ? "selected" : ""}`}
                          style={{ minHeight: 24, padding: '0 7px' }}
                          tip="Sort and filter this column"
                          onClick={(e) =>
                            openMenu(
                              e.currentTarget,
                              () => <ColumnFilter level={level} nodes={all} counts={counts} onChange={() => setOptionsVersion((v) => v + 1)} />,
                              'end',
                            )
                          }
                        >
                          <ListFilter size={13} />
                          {filters ? filters : 'Sort'}
                        </Btn>
                      </div>
                    </div>
                    {nodes.map((n) => (
                      <NodeCard
                        key={n.id}
                        node={n}
                        focus={n.id === selected}
                        dim={!!query && !matchesQuery(n, query)}
                        count={counts.get(n.id) ?? 0}
                        onClick={() => setSelected(n.id === selected ? '' : n.id)}
                      />
                    ))}
                    {!nodes.length && <small style={{ padding: '6px 2px' }}>{all.length ? 'No papers match these filters' : level === 0 ? 'No seeds' : job ? 'Discovering…' : 'No references yet'}</small>}
                  </div>
                ))}
                <svg className="edges" aria-hidden="true">
                  <defs>
                    <marker id="arrow" markerWidth="7" markerHeight="7" refX="6" refY="3.5" orient="auto">
                      <path d="M0 0L7 3.5 0 7" fill="var(--brand)" />
                    </marker>
                  </defs>
                  {paths.map((d, i) => (
                    <path key={i} d={d} markerEnd="url(#arrow)" />
                  ))}
                </svg>
              </div>
            </div>
            <div className="mapkey">
              <i className="k-seed" />
              Seed
              <i className="k-survey" />
              In library
              <i />
              Reference
              <span className="grow" />
              {graph && `${graph.nodes.length} papers · ${graph.edges.length} links`}
            </div>
          </div>
          {node && graph ? (
            <MapDetails node={node} graph={graph} onSelect={select} />
          ) : (
            <div className="details" style={{ flexBasis: 'min(34%, 440px)' }}>
              <span className="label">Paper details</span>
              <p className="sub">Select a paper to see its abstract, the papers citing it on this map, and to expand its references.</p>
              <Btn
                variant="outline"
                onClick={() => {
                  const found = graph?.nodes.find((n) => matchesQuery(n, query) && query);
                  if (found) select(found.id);
                  else (document.getElementById('search') as HTMLInputElement | null)?.focus();
                }}
              >
                <Search size={14} />
                Find a paper on the map
              </Btn>
            </div>
          )}
        </div>
      )}
    </>
  );
}

export function openOnlineSearch() {
  sessionStorage.setItem('openOnline', '1');
  store.set({ exploreMode: 'List', view: 'explore' });
  window.dispatchEvent(new CustomEvent('papercraft:online'));
}

export function Explore() {
  const mode = useApp((s) => s.exploreMode);
  const root = useApp((s) => s.root);
  const review = useExplore((d) => d.review);
  useEffect(() => {
    loadReview().catch(fail);
  }, [root]);
  return (
    <div className="screen">
      <div className="explorebar">
        {mode === 'Map' ? <h2>Citation map</h2> : <ReviewPicker />}
        <div className="group">
          <Btn className={mode === 'List' ? 'current' : ''} onClick={() => store.set({ exploreMode: 'List' })}>
            <List size={15} />
            Review
          </Btn>
          <Btn className={mode === 'Map' ? 'current' : ''} onClick={() => store.set({ exploreMode: 'Map' })}>
            <Network size={15} />
            Map
          </Btn>
          <Btn className={mode === 'Recommended' ? 'current' : ''} onClick={() => store.set({ exploreMode: 'Recommended', query: '' })}>
            <Compass size={15} />
            Recommended
          </Btn>
        </div>
      </div>
      {mode === 'Recommended' ? (
        review?.current && review.root === root && <Recommendations key={root + ':' + review.current} review={review}
          preview={preview} addToLibrary={addToLibraryMenu} removeFromReview={removeFromReview} reload={loadReview} />
      ) : mode === 'List' ? (
        review ? (
          <ReviewList />
        ) : (
          <div className="empty grow">
            <Loader className="spin" size={20} />
          </div>
        )
      ) : (
        <CitationMap />
      )}
    </div>
  );
}
