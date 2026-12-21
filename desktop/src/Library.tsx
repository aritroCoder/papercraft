import { memo, useCallback, useDeferredValue, useMemo, useState } from 'react';
import {
  ArrowDownWideNarrow,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  Compass,
  Ellipsis,
  FileWarning,
  Layers3,
  LayoutGrid,
  List,
  ListFilter,
  Sprout,
  X,
} from 'lucide-react';
import { peekPaper, read, savePref } from './actions';
import { openRecommendations, store, useApp, type State } from './store';
import type { Paper } from './types';
import { authorList, Btn, MenuItem, openMenu, shortAuthors, TagBadge, Thumb, usePaperThumb } from './ui';
import { paperMenu } from './Overview';

const SORTS: State['sort'][] = ['Recently added', 'Last read', 'Title', 'Year'];

function ResumeCard({ paper }: { paper: Paper }) {
  const { ref, name } = usePaperThumb(paper);
  const pct = paper.pages ? Math.min(100, (100 * (paper.page + 1)) / paper.pages) : 0;
  return (
    <button type="button" className="resume" onClick={() => read(paper.path)}>
      <div className="cover" ref={ref}>
        {name && <img alt="" src={`pcthumb://t/${name}`} decoding="async" />}
      </div>
      <div className="info">
        <h3 className="two">{paper.title}</h3>
        <small className="ellipsis">
          {[shortAuthors(paper.authors), paper.year].filter(Boolean).join(' · ') || paper.name}
        </small>
        <div className="progress">
          <div>
            <i style={{ width: `${pct}%` }} />
          </div>
          Page {paper.page + 1} of {paper.pages || '?'}
        </div>
      </div>
    </button>
  );
}

const Entry = memo(function Entry({ paper, checked, toggle }: {
  paper: Paper;
  checked?: boolean;
  toggle: (path: string) => void;
}) {
  const selecting = checked !== undefined;
  const missing = paper.status === 'missing';
  return (
    <article
      tabIndex={0}
      className="entry"
      onClick={() => selecting ? toggle(paper.path) : peekPaper(paper.path)}
      onKeyDown={(e) => {
        if (e.key !== 'Enter' || e.target !== e.currentTarget) return;
        if (selecting) toggle(paper.path);
        else peekPaper(paper.path);
      }}
      onContextMenu={(e) => {
        e.preventDefault();
        paperMenu(new DOMRect(e.clientX, e.clientY, 0, 0), paper);
      }}
    >
      {selecting && (
        <input type="checkbox" aria-label={`Select ${paper.title}`} checked={checked}
          onClick={(e) => e.stopPropagation()} onChange={() => toggle(paper.path)} />
      )}
      <Thumb paper={paper} />
      <div className="grow">
        <h3>{paper.title}</h3>
        <div className="meta">
          {paper.authors && <span className="ellipsis">{authorList(paper.authors)}</span>}
          {paper.authors && paper.year && <span>·</span>}
          {paper.year && <span>{paper.year}</span>}
          {!paper.authors && !paper.year && <span className="ellipsis">{paper.name}</span>}
          {paper.pages > 0 && (
            <>
              <span>·</span>
              <span>{paper.pages} pages</span>
            </>
          )}
        </div>
        {paper.abstract ? (
          <p className="summary two">{paper.abstract}</p>
        ) : (
          <p className="summary tiny">{missing ? 'PDF needed. Open to find the file.' : paper.detail || 'No abstract found.'}</p>
        )}
        <div className="tags">
          {paper.tags.map((t) => (
            <TagBadge key={t.id} tag={t} />
          ))}
          <span className="shelf">
            {paper.seed ? <Sprout size={13} /> : <Layers3 size={13} />}
            {paper.seed ? 'Seed' : 'Survey'}
          </span>
          {missing && (
            <span className="shelf warning">
              <FileWarning size={13} />
              PDF needed
            </span>
          )}
        </div>
      </div>
      <div className="actions">
        <Btn
          variant="icon"
          tip="Paper options"
          onClick={(e) => {
            e.stopPropagation();
            paperMenu(e.currentTarget, paper);
          }}
        >
          <Ellipsis size={18} />
        </Btn>
      </div>
    </article>
  );
});

function filterMenu(anchor: Element) {
  openMenu(anchor, () => <FilterMenu />, 'end');
}

function FilterMenu() {
  const tags = useApp((s) => s.tags);
  const chosen = useApp((s) => s.filterTags);
  const [text, setText] = useState('');
  const shown = tags.filter((t) => t.name.toLowerCase().includes(text.toLowerCase()));
  return (
    <>
      <div className="label">Show papers tagged with any of</div>
      {tags.length > 6 && (
        <label className="field">
          <input autoFocus placeholder="Search tags…" value={text} onChange={(e) => setText(e.target.value)} />
        </label>
      )}
      {shown.map((t) => (
        <label key={t.id} className="btn" style={{ justifyContent: 'flex-start', gap: 10 }}>
          <input
            type="checkbox"
            checked={chosen.includes(t.id)}
            onChange={() =>
              store.set((s) => ({
                filterTags: s.filterTags.includes(t.id) ? s.filterTags.filter((x) => x !== t.id) : [...s.filterTags, t.id],
              }))
            }
          />
          <span className="dot" style={{ background: t.color }} />
          <span className="grow">{t.name}</span>
          <small>{t.count}</small>
        </label>
      ))}
      {!tags.length && <div className="tiny" style={{ padding: '4px 10px 8px' }}>Create tags in the sidebar or a paper’s overview.</div>}
      {chosen.length > 0 && (
        <>
          <div className="sep" />
          <Btn onClick={() => store.set({ filterTags: [] })}>Clear filters</Btn>
        </>
      )}
    </>
  );
}

function sortPapers(list: Paper[], sort: State['sort'], recent: string[]) {
  const sorted = [...list];
  if (sort === 'Title') sorted.sort((a, b) => a.title.localeCompare(b.title));
  else if (sort === 'Year') sorted.sort((a, b) => (b.year || '0').localeCompare(a.year || '0') || a.title.localeCompare(b.title));
  else if (sort === 'Last read') {
    const rank = new Map(recent.map((p, i) => [p, i]));
    sorted.sort((a, b) => (rank.get(a.path) ?? 1e9) - (rank.get(b.path) ?? 1e9) || b.mtime - a.mtime);
  } else sorted.sort((a, b) => b.mtime - a.mtime);
  return sorted;
}

export function Library() {
  const view = useApp((s) => s.view);
  const papers = useApp((s) => s.papers);
  const byPath = useApp((s) => s.byPath);
  const query = useApp((s) => s.query);
  const filterTags = useApp((s) => s.filterTags);
  const sort = useApp((s) => s.sort);
  const grid = useApp((s) => s.grid);
  const recent = useApp((s) => s.recent);
  const tags = useApp((s) => s.tags);
  const indexing = useApp((s) => s.indexing);
  const [selection, select] = useState<string[] | null>(null);
  const selected = selection?.filter((path) => byPath.has(path));
  const toggle = useCallback((path: string) => select((paths) =>
    !paths ? null : paths.includes(path) ? paths.filter((p) => p !== path) : [...paths, path],
  ), []);
  const [offset, setOffset] = useState(0);
  const search = useDeferredValue(query);

  const list = useMemo(() => {
    const words = search.toLowerCase().split(/\s+/).filter(Boolean);
    const filtered = papers.filter(
      (p) =>
        (view === 'seed' ? p.seed : view === 'survey' ? !p.seed : true) &&
        (!filterTags.length || p.tags.some((t) => filterTags.includes(t.id))) &&
        (!words.length ||
          words.every((w) => `${p.title} ${p.authors} ${p.year} ${p.abstract} ${p.name}`.toLowerCase().includes(w))),
    );
    return sortPapers(filtered, sort, recent);
  }, [papers, view, filterTags, search, sort, recent]);

  const resume = useMemo(
    () => recent.map((p) => byPath.get(p)).filter((p): p is Paper => !!p && p.status !== 'missing'),
    [recent, byPath],
  );
  const featured = !selection && view === 'library' && !query && !filterTags.length && resume.length > 0;
  const shown = resume.length ? [0, 1, 2].map((i) => resume[(offset + i) % resume.length]).slice(0, Math.min(3, resume.length)) : [];
  const heading = query ? 'Search results' : { library: 'All papers', seed: 'Seed papers', survey: 'Survey papers' }[view as 'library'];

  return (
    <div className="scroll">
      <div className="content">
        {featured && (
          <>
            <div className="row">
              <h2>Continue reading</h2>
              {resume.length > 3 && (
                <div className="flex">
                  <Btn variant="outline icon sm" tip="Previous" onClick={() => setOffset((o) => (o - 1 + resume.length) % resume.length)}>
                    <ChevronLeft size={16} />
                  </Btn>
                  <Btn variant="outline icon sm" tip="Next" onClick={() => setOffset((o) => (o + 1) % resume.length)}>
                    <ChevronRight size={16} />
                  </Btn>
                </div>
              )}
            </div>
            <div className="recent">
              {shown.map((p) => (
                <ResumeCard key={p.path} paper={p} />
              ))}
            </div>
          </>
        )}
        <div className="row wrap" style={{ gap: 12 }}>
          <h2>
            {heading} <span className="count">{list.length}</span>
          </h2>
          <div className="controls wrap">
            {selected ? (
              <>
                <Btn variant="primary" disabled={!selected.length} onClick={() => openRecommendations(selected)}>
                  Find related ({selected.length})
                </Btn>
                {list.length > 0 && list.every((p) => selected.includes(p.path))
                  ? <Btn onClick={() => select(selected.filter((path) => !list.some((p) => p.path === path)))}>Deselect all</Btn>
                  : <Btn disabled={!list.length} onClick={() => select([...new Set([...selected, ...list.map((p) => p.path)])])}>Select all</Btn>}
                <Btn onClick={() => select(null)}>Cancel</Btn>
              </>
            ) : papers.length > 0 && (
              <Btn variant="outline" onClick={() => select([])} tip="Select papers to find related work">
                <Compass size={16} /> Find related
              </Btn>
            )}
            <Btn
              onClick={(e) =>
                openMenu(
                  e.currentTarget,
                  () =>
                    SORTS.map((s) => (
                      <MenuItem
                        key={s}
                        checked={s === sort}
                        onClick={() => {
                          store.set({ sort: s });
                          savePref({ librarySort: s });
                        }}
                      >
                        {s}
                      </MenuItem>
                    )),
                  'end',
                )
              }
            >
              <ArrowDownWideNarrow size={16} />
              {sort}
              <ChevronDown size={14} />
            </Btn>
            <Btn variant={filterTags.length ? 'selected' : 'outline'} onClick={(e) => filterMenu(e.currentTarget)}>
              <ListFilter size={16} />
              Filter{filterTags.length ? ` (${filterTags.length})` : ''}
            </Btn>
            <div className="group">
              <Btn variant="icon" className={grid ? '' : 'current'} tip="List view" onClick={() => (store.set({ grid: false }), savePref({ libraryGrid: false }))}>
                <List size={16} />
              </Btn>
              <Btn variant="icon" className={grid ? 'current' : ''} tip="Grid view" onClick={() => (store.set({ grid: true }), savePref({ libraryGrid: true }))}>
                <LayoutGrid size={15} />
              </Btn>
            </div>
          </div>
        </div>
        {filterTags.length > 0 && (
          <div className="tags">
            {filterTags.map((id) => {
              const tag = tags.find((t) => t.id === id);
              return tag ? <TagBadge key={id} tag={tag} onClick={() => store.set((s) => ({ filterTags: s.filterTags.filter((x) => x !== id) }))} /> : null;
            })}
            <Btn onClick={() => store.set({ filterTags: [] })}>
              <X size={14} />
              Clear filters
            </Btn>
          </div>
        )}
        {(view === 'seed' || view === 'survey') && (
          <p className="sub" style={{ marginTop: 6 }}>
            {view === 'seed'
              ? 'Explore builds your citation map from these papers.'
              : 'Kept for your literature survey. Explore doesn’t expand these papers.'}
          </p>
        )}
        {list.length ? (
          <div className={grid ? 'tiles' : 'paperlist'}>
            {list.map((p) => (
              <Entry key={p.path} paper={p} checked={selected?.includes(p.path)} toggle={toggle} />
            ))}
          </div>
        ) : (
          <div className="empty">
            {papers.length
              ? 'No matching papers.'
              : indexing
                ? 'Looking for PDFs in your folder…'
                : 'No PDFs in this folder yet. Add papers or drop PDFs here.'}
            {(query || filterTags.length > 0) && (
              <Btn variant="outline" onClick={() => store.set({ query: '', filterTags: [] })}>
                Clear search and filters
              </Btn>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
