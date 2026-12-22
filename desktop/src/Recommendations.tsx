import { useEffect, useMemo, useRef, useState } from 'react';
import { BookOpen, Compass, Copy, ExternalLink, Eye, Loader, Plus, Search, Trash2, X } from 'lucide-react';
import { bridge, call, on, start } from './api';
import { fail, openPaper, toast } from './actions';
import { RelevantPages } from './RelevantPages';
import { store, useApp } from './store';
import type { Paper, Reference, ReviewEntry, ReviewState } from './types';
import { ask, authorList, Btn, ModalHead, showModal } from './ui';

type Source = { title: string; path?: string };
type SearchSpec = {
  sources: Source[];
  question: string;
  keywords: string;
  priority: keyof typeof priorities;
  effort: number;
  from: string;
  to: string;
};
type Discovery = {
  id: number;
  created: number;
  search: SearchSpec & { terms: string[] };
  results: Reference[];
};
type Connection = { connected: boolean; persistent: boolean };
const signingIn = 'Waiting for alphaXiv…';
const priorities = { default: 'Relevance', historical: 'Foundational', recency: 'Newest', popular: 'Most voted' };
const initial: SearchSpec = { sources: [], question: '', keywords: '', priority: 'default', effort: 8, from: '', to: '' };
const source = ({ title, path }: Paper): Source => ({ title, path });
const titleKey = (title: string) => title.toLowerCase().replace(/[^\p{L}\p{N}]/gu, '');
const describe = (s: SearchSpec) => s.question || s.sources.map((p) => p.title).join(' · ');
const date = (run: Discovery) => new Date(run.created * 1000).toLocaleString(undefined, { dateStyle: 'short', timeStyle: 'short' });

// Keep the user's spelling. Prefer recurring terms, then interleave titles so one long title can't dominate.
function suggest(s: SearchSpec) {
  const stop = new Set('and are for from with how what which why that this into over the using via towards based can new study survey review approach analysis paper papers methods'.split(' '));
  const rows = [s.question, ...s.sources.map((p) => p.title)].map((line) =>
    (line.match(/[\p{L}\d][\p{L}\d+.-]*/gu) || []).filter((w) => w.length > 2 && !stop.has(w.toLowerCase())),
  );
  const words = new Map<string, { term: string; count: number }>();
  for (let i = 0; rows.some((r) => r.length > i); i++) {
    for (const row of rows) {
      if (!row[i]) continue;
      const word = row[i].replace(/\.$/, '');
      const key = word.toLowerCase();
      const item = words.get(key) ?? { term: word, count: 0 };
      words.set(key, { ...item, count: item.count + 1 });
    }
  }
  return [...words.values()].sort((a, b) => b.count - a.count).slice(0, 10).map((v) => v.term).join(', ');
}

function Picker({ sources, close }: { sources: Source[]; close: (value?: Source[]) => void }) {
  const papers = useApp((s) => s.papers);
  const [selected, setSelected] = useState(sources);
  const [query, setQuery] = useState('');
  const shown = papers.filter((p) => [p.title, p.authors, p.year, ...p.tags.map((t) => t.name)].join(' ').toLowerCase().includes(query.toLowerCase()));
  const seeds = papers.filter((p) => p.seed);
  return (
    <>
      <ModalHead title="Choose starting papers" close={() => close()} />
      <label className="field">
        <Search size={15} />
        <input autoFocus placeholder="Title, author, year or tag" value={query} onChange={(e) => setQuery(e.target.value)} />
      </label>
      <div className="scroll" style={{ maxHeight: '45vh', flex: 'auto' }}>
        {shown.map((p) => {
          const checked = selected.some((s) => s.path === p.path);
          return (
            <label className="candidate" key={p.path}>
              <input type="checkbox" checked={checked} onChange={() => setSelected(checked
                ? selected.filter((s) => s.path !== p.path) : [...selected, source(p)])} />
              <span><b>{p.title}</b><br /><small>{[p.seed ? 'Seed' : 'Survey', authorList(p.authors), p.year].filter(Boolean).join(' · ')}</small></span>
            </label>
          );
        })}
        {!shown.length && <div className="empty">No matching papers</div>}
      </div>
      <div className="flex wrap">
        <Btn disabled={!shown.length} onClick={() => setSelected([...selected, ...shown.filter((p) => !selected.some((s) => s.path === p.path)).map(source)])}>
          Select all ({shown.length})
        </Btn>
        <Btn disabled={!seeds.length} onClick={() => setSelected(seeds.map(source))}>Use all seeds ({seeds.length})</Btn>
        <Btn onClick={() => setSelected([])}>Clear</Btn>
        <div className="grow" />
        <Btn variant="primary" onClick={() => close(selected)}>Use selection ({selected.length})</Btn>
      </div>
    </>
  );
}

async function copyLog(runs: Discovery[]) {
  const text = runs.map(({ created, search, results }) => [
    `alphaXiv · discover_papers · ${new Date(created * 1000).toISOString()}`,
    search.question.trim() || 'Find related work',
    ...search.sources.map((s) => '• ' + s.title),
    `Keywords · ${search.terms.join(', ')}`,
    `Priority · ${priorities[search.priority]} · Effort ${search.effort}/10`,
    `Published · ${search.from || 'Any'} through ${search.to || 'Any'}`,
    `${results.length} arXiv results before local filters`,
    ...results.map((p, i) => `${i + 1}. ${p.title} — ${p.landing_url}`),
  ].join('\n')).join('\n\n');
  await navigator.clipboard.writeText(text);
  toast('Copied search settings and ranked results');
}

function combine(runs: Discovery[]) {
  const items = new Map<string, { paper: Reference; matches: string[] }>();
  for (const run of runs) {
    run.results.forEach((paper, i) => {
      const item = items.get(paper.id) ?? { paper, matches: [] as string[] };
      item.matches.push(`#${i + 1} · ${date(run)} · ${priorities[run.search.priority]} · ${describe(run.search)}`);
      if (!item.paper.authors && paper.authors) item.paper = paper;
      items.set(paper.id, item);
    });
  }
  return [...items.values()].sort((a, b) => b.matches.length - a.matches.length);
}

export function Recommendations({ review, preview, addToLibrary, removeFromReview, reload }: {
  review: ReviewState;
  preview: (paper: Reference) => void;
  addToLibrary: (anchor: Element, paper: Reference) => void;
  removeFromReview: (entries: ReviewEntry[]) => void;
  reload: () => Promise<void>;
}) {
  const root = useApp((s) => s.root);
  const papers = useApp((s) => s.papers);
  const query = useApp((s) => s.query);
  const [connection, setConnection] = useState<Connection>();
  const [authStage, setAuthStage] = useState('');
  const pending = useApp((s) => s.discovery);
  const busy = authStage || (pending && pending.review !== review.current ? 'Searching another review…' : pending?.stage);
  const [error, setError] = useState('');
  const [search, setSearch] = useState(initial);
  const [runs, setRuns] = useState<Discovery[]>([]);
  const [active, setActive] = useState<number | 'all'>();
  const [hideKnown, setHideKnown] = useState(true);
  const [selected, setSelected] = useState<string[]>([]);
  const connecting = useRef(false);
  const current = review.current;
  const run = runs.find((r) => r.id === active);
  const update = (patch: Partial<SearchSpec>) => setSearch((s) => ({ ...s, ...patch }));
  const keywords = useMemo(() => suggest(search), [search]);
  const titles = search.sources.map((s) => s.title).join(' · ');
  const invalidDates = !!search.from && !!search.to && search.from > search.to;
  const tooLong = titles.length > 3000;
  const status = () => call<Connection>('alphaxiv.status').then(setConnection, fail);
  function show(list: Discovery[], id = list[0]?.id) {
    setRuns(list);
    setActive(id);
    setSelected([]);
    const found = list.find((r) => r.id === id);
    if (found) setSearch(found.search);
  }

  useEffect(() => {
    let mounted = true;
    const { recommendFrom, byPath, papers } = store.get();
    const chosen = recommendFrom.map((path) => byPath.get(path)).filter((p): p is Paper => !!p);
    store.set({ recommendFrom: [] });
    const defaults = chosen.length ? chosen : papers.filter((p) => p.seed);
    setSearch({ ...initial, sources: defaults.map(source) });
    call<Discovery[]>('review.discoveries', { review: current }).then((list) => {
      if (!mounted) return;
      if (chosen.length) setRuns(list);
      else show(list);
    }, fail);
    return () => {
      mounted = false;
      if (connecting.current) void call('alphaxiv.cancel');
    };
  }, [current, root]);

  useEffect(() => {
    if (!pending) status();
    const finished = (event: Event) => {
      if ((event as CustomEvent<number>).detail !== current) return;
      store.set({ query: '' });
      call<Discovery[]>('review.discoveries', { review: current }).then((list) => show(list), fail);
    };
    window.addEventListener('papercraft:discovery', finished);
    return () => window.removeEventListener('papercraft:discovery', finished);
  }, [current, pending]);

  useEffect(() => on('alphaxiv.connected', status), []);

  async function connect(action: 'connect' | 'disconnect') {
    connecting.current = true;
    setAuthStage(action === 'connect' ? signingIn : 'Disconnecting…');
    setError('');

    try {
      setConnection(await call<Connection>('alphaxiv.' + action));
    } catch (e) {
      if ((e as Error).message !== 'Cancelled') setError((e as Error).message);
    } finally {
      connecting.current = false;
      setAuthStage('');
    }
  }

  async function find() {
    const terms = (search.keywords.trim() || keywords).split(',').map((s) => s.trim()).filter(Boolean);
    if (!terms.length) return setError('Enter at least one keyword or phrase.');
    if (!current || store.get().discovery) return;
    setError('');
    let cancelled = false;
    const cancel = () => { cancelled = true; void call('alphaxiv.cancel'); };
    store.set({ discovery: { review: current, stage: 'Searching alphaXiv…', cancel } });
    try {
      const text = await call<string>('alphaxiv.discover', {
        keywords: terms, question: [search.question.trim() || 'Find related work', titles].join('\n'),
        prioritize: search.priority, difficulty: search.effort,
        ...(search.from && { published_after: search.from }),
        ...(search.to && { published_before: search.to }),
      });
      if (cancelled) return;
      const job = await start('review.recommendations', { root, review: current, search: { ...search, terms }, text });
      if (cancelled) job.cancel();
      store.set({ discovery: { review: current, stage: 'Looking up arXiv records…', cancel: job.cancel } });
      await job.done;
      window.dispatchEvent(new CustomEvent('papercraft:discovery', { detail: current }));
      if (store.get().view !== 'explore' || store.get().exploreMode !== 'Recommended') {
        toast('Recommendations saved to your review.');
      }
    } catch (e) {
      fail(e);
      if ((e as Error).message !== 'Cancelled') setError((e as Error).message);
    } finally {
      store.set({ discovery: null });
    }
  }

  const results = useMemo(() => {
    const local = new Map(papers.filter((p) => p.doi).map((p) => [p.doi.toLowerCase(), p.path]));
    const sameTitle = new Set(papers.map((p) => titleKey(p.title)));
    const starting = new Set(run?.search.sources.map((p) => titleKey(p.title)));
    const entries = new Map(review.entries.filter((e) => e.paper.doi).map((e) => [e.paper.doi.toLowerCase(), e]));
    return combine(active === 'all' ? runs : run ? [run] : []).map(({ paper, matches }) => {
      const id = paper.doi.replace(/^10\.48550\/arxiv\./, '');
      const path = local.get(paper.doi) || review.arxiv?.[id];
      const entry = entries.get(paper.doi);
      const key = titleKey(paper.title);
      const titleMatch = !path && (sameTitle.has(key) ? 'Title matches library' : starting.has(key) ? 'Starting paper' : '');
      return { paper, matches, id, path, entry, decision: entry?.decision, titleMatch };
    });
  }, [active, runs, run, papers, review]);
  const visible = results.filter(({ paper: p, path, decision, titleMatch }) =>
    !(hideKnown && (path || decision || titleMatch)) && query.toLowerCase().split(/\s+/).every((word) =>
      [p.title, p.authors, p.abstract, p.doi, p.year].join(' ').toLowerCase().includes(word)));
  const checked = visible.filter(({ paper, decision }) => !decision && selected.includes(paper.id));
  async function add(items: Reference[]) {
    try {
      await call('review.add', { papers: items, review: current });
      await reload();
      setSelected([]);
      toast(`Added ${items.length} to the review`, { label: 'Screen papers', run: () => store.set({ exploreMode: 'List', query: '' }) });
    } catch (e) {
      fail(e);
    }
  }
  async function remove() {
    if (!run || !await ask({ title: 'Delete this search?', body: 'Papers saved to the library or review will stay there.',
      actions: [{ label: 'Delete search', value: 'delete', danger: true }] })) return;
    call<Discovery[]>('review.discoveries', { review: current, remove: run.id }).then((list) => show(list), fail);
  }
  return (
    <div className="split discovery">
      <div className="scroll discovery-form">
        <div className="row wrap">
          <h3>Starting papers</h3>
          <Btn variant="outline" disabled={!!busy} onClick={async () => {
            const sources = await showModal<Source[]>((close) => <Picker sources={search.sources} close={close} />, { large: true });
            if (sources) update({ sources });
          }}><Plus size={14} /> Choose</Btn>
        </div>
        <div className="starting-papers">
          {search.sources.map((s, i) => (
            <div className="flex" key={i}>
              <span className="grow two" title={s.title}>{s.title}</span>
              <Btn variant="icon sm" disabled={!!busy} tip={'Remove ' + s.title}
                onClick={() => update({ sources: search.sources.filter((_, idx) => i !== idx) })}><X size={13} /></Btn>
            </div>
          ))}
          {!search.sources.length && <small>Choose one or more library papers to start.</small>}
        </div>
        {tooLong && <small>Choose fewer papers to keep titles under 3,000 characters.</small>}
        <fieldset className="col" disabled={!!busy}>
          <label className="stack">Research question
            <div className="field"><textarea rows={3} maxLength={1000} placeholder="Which methods challenge these findings, and on what benchmarks?"
              value={search.question} onChange={(e) => update({ question: e.target.value })} /></div>
          </label>
          <label className="stack">Keywords
            <div className="field"><textarea rows={2} placeholder={keywords || 'Separate phrases with commas'} value={search.keywords}
              onChange={(e) => update({ keywords: e.target.value })} /></div>
            <small>Leave blank to use the suggested terms.</small>
          </label>
          <div className="flex wrap">
            <label className="stack grow">Prioritize
              <select className="select" value={search.priority} onChange={(e) => update({ priority: e.target.value as SearchSpec['priority'] })}>
                {Object.entries(priorities).map(([id, name]) => <option key={id} value={id}>{name}</option>)}
              </select>
            </label>
            <label className="stack grow">Search depth
              <select className="select" value={search.effort} onChange={(e) => update({ effort: Number(e.target.value) })}>
                <option value={4}>Standard</option><option value={8}>Deep</option><option value={10}>Maximum</option>
              </select>
            </label>
          </div>
          <details open={search.from || search.to ? true : undefined}>
            <summary>Publication dates</summary>
            <div className="flex wrap">
              <label className="stack grow">From<input type="date" className="field" value={search.from} onChange={(e) => update({ from: e.target.value })} /></label>
              <label className="stack grow">Through<input type="date" className="field" value={search.to} onChange={(e) => update({ to: e.target.value })} /></label>
            </div>
            {invalidDates && <small>Start date must be on or before the end date.</small>}
          </details>
        </fieldset>
        <small>Search sends titles, question, keywords and filters to alphaXiv and uses assistant quota. Only result IDs go to arXiv.</small>
        {busy ? (
          <>
            <div className="row" role="status"><Loader size={15} className="spin" />{busy}<Btn variant="outline" onClick={() => pending ? pending.cancel() : void call('alphaxiv.cancel')}>Cancel</Btn></div>
            {busy === signingIn && <small>Sign in with your email in the alphaXiv window, then choose “Continue to Papercraft”.</small>}
          </>
        ) : connection?.connected ? (
          <>
            <Btn variant="primary" disabled={!titles || invalidDates || tooLong} onClick={find}><Compass size={16} /> Find papers</Btn>
            <div className="row wrap">
              <small>alphaXiv · {connection.persistent ? 'Connected' : 'This session only'}</small>
              <Btn variant="link" onClick={() => connect('disconnect')}>Disconnect</Btn>
            </div>
          </>
        ) : (
          <Btn variant="primary" onClick={() => connect('connect')}>Connect alphaXiv</Btn>
        )}
        {error && <div className="notice warn" role="alert">{error}</div>}
      </div>
      <div className="screen">
        {runs.length > 0 && (
          <div className="results-bar">
            <select className="select grow" aria-label="Search history" value={active ?? ''} disabled={!!busy}
              onChange={(e) => {
                if (e.target.value === 'all') { setActive('all'); setSelected([]); }
                else show(runs, Number(e.target.value));
              }}>
              {!active && <option value="" disabled>Previous searches ({runs.length})</option>}
              {runs.length > 1 && <option value="all">All searches · most appearances first</option>}
              {runs.map((r) => <option key={r.id} value={r.id}>{date(r)} · {priorities[r.search.priority]} · {describe(r.search)}</option>)}
            </select>
            {active && <Btn variant="icon" tip="Copy search log" onClick={() => copyLog(run ? [run] : runs).catch(fail)}><Copy size={15} /></Btn>}
            {run && <Btn variant="icon" disabled={!!busy} tip="Delete search" onClick={remove}><Trash2 size={15} /></Btn>}
          </div>
        )}
        {active ? (
          <>
            <div className="results-bar wrap">
              <small>{visible.length} of {results.length} {results.length === 1 ? 'paper' : 'papers'}</small>
              <label className="check"><input type="checkbox" checked={hideKnown} onChange={(e) => setHideKnown(e.target.checked)} />Hide known papers</label>
              {!!checked.length && <Btn variant="primary" onClick={() => add(checked.map((r) => r.paper))}>Add {checked.length} to review</Btn>}
            </div>
            <div className="scroll" key={active}>
              {!visible.length && <div className="empty">{results.length
                ? 'No papers visible. Clear the filter or show known papers.'
                : 'No matches. Try broader keywords or a wider date range.'}</div>}
              {visible.map(({ paper, matches, id, path, entry, decision, titleMatch }) => (
                <div className="candidate" key={paper.id}>
                  {!decision && <input type="checkbox" aria-label={'Select ' + paper.title} checked={selected.includes(paper.id)}
                    onChange={() => setSelected((s) => s.includes(paper.id) ? s.filter((x) => x !== paper.id) : [...s, paper.id])} />}
                  <div className="col grow">
                    <h3 className="selectable">{paper.title}</h3>
                    <small className="selectable">{[authorList(paper.authors), paper.year, 'arXiv:' + id, titleMatch,
                      decision && 'In review · ' + decision].filter(Boolean).join(' · ')}</small>
                    {paper.abstract && <details className="discovery-abstract">
                      <summary>{paper.authors ? 'Abstract' : 'Abstract preview'}</summary>
                      <p className="selectable">{paper.abstract}</p>
                    </details>}
                    {paper.abstract && <p className="three selectable">{paper.abstract}</p>}
                    {active === 'all' && <details><summary>Found in {matches.length} {matches.length === 1 ? 'search' : 'searches'}</summary>
                      {matches.map((m, i) => <p key={i}>{m}</p>)}</details>}
                    <div className="flex wrap">
                      {entry ? <Btn variant="outline" onClick={() => removeFromReview([entry])}><X size={14} /> Remove from review</Btn>
                        : <Btn variant="outline" onClick={() => add([paper])}><Plus size={14} /> Add to review</Btn>}
                      <Btn variant="outline" onClick={() => preview(paper)}><Eye size={14} /> Preview</Btn>
                      {connection?.connected && <Btn disabled={!!busy} onClick={() =>
                        showModal((close) => <RelevantPages paper={paper} question={search.question} close={close} />, { large: true }).then(status)}>
                        Find relevant pages
                      </Btn>}
                      {path ? <Btn onClick={() => openPaper(path)}>Open in library</Btn> :
                        <Btn onClick={(e) => addToLibrary(e.currentTarget, paper)}><BookOpen size={14} /> Add to library</Btn>}
                      <Btn disabled={!!busy || search.sources.some((s) => s.title === paper.title)}
                        onClick={() => update({ sources: [...search.sources, { title: paper.title }] })}>Use as starting paper</Btn>
                      <Btn onClick={() => bridge.openExternal('https://www.alphaxiv.org/abs/' + id)}><ExternalLink size={14} /> alphaXiv</Btn>
                    </div>
                  </div>
                </div>
              ))}
            </div>
          </>
        ) : (
          <div className="scroll">
            <div className="empty">
              <Compass size={30} />
              <h2>Find related work</h2>
              <p>Start with library papers and a question. Deep searches let alphaXiv follow up on its first results.</p>
              <p>Compare foundational and recent work across searches. The last 12 searches stay in this review.</p>
              {!connection?.connected && <p>Connect with your alphaXiv account. Connecting sends no papers.</p>}
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
