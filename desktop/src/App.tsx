import { lazy, Suspense, useEffect, useState } from 'react';
import {
  ArrowLeft,
  ArrowUpCircle,
  ChevronDown,
  ChevronsUpDown,
  ChevronUp,
  Compass,
  Ellipsis,
  Folder,
  Globe,
  Layers3,
  LibraryBig,
  Loader,
  MessagesSquare,
  NotebookText,
  PanelLeft,
  Plus,
  RefreshCw,
  Search,
  Settings as SettingsIcon,
  Sparkles,
  Sprout,
  Tag as TagIcon,
  X,
} from 'lucide-react';
import { bridge, call } from './api';
import {
  back,
  cancelIndex,
  chooseFolder,
  addPdfs,
  fail,
  go,
  importFiles,
  openFolder,
  refresh,
  savePref,
  toggleSide,
  openPaper,
} from './actions';
import { PAPER_VIEWS, store, useApp, type View } from './store';
import { Btn, Logo, MenuItem, ModalHost, openMenu, PopoverHost, prompt, Toasts } from './ui';
import { Library } from './Library';
import { Overview, OverviewPanel, paperMenu, tagPicker } from './Overview';
import { ChatPanel, ChatsView } from './Chat';
import { NotesPanel, NotesView } from './Notes';
import { Explore, openOnlineSearch } from './Explore';
import { Settings } from './Settings';
import { TAG_COLORS } from './themes';

const Reader = lazy(() => import('./Reader'));
const Alphaxiv = lazy(() => import('./Alphaxiv'));

const mac = bridge.platform === 'darwin';
const TAG_PREVIEW = 5;

export async function createTag(name?: string) {
  const value = name ?? (await prompt({ title: 'Create tag', label: 'Tag name', placeholder: 'e.g. Transformers', ok: 'Create' }));
  if (!value) return null;
  try {
    const used = new Set(store.get().tags.map((t) => t.color));
    const color = TAG_COLORS.find((c) => !used.has(c)) ?? TAG_COLORS[store.get().tags.length % TAG_COLORS.length];
    return await call<{ id: number }>('tags.save', { name: value, color });
  } catch (error) {
    fail(error);
    return null;
  }
}

function Rail() {
  const view = useApp((s) => s.view);
  const root = useApp((s) => s.root);
  const papers = useApp((s) => s.papers);
  const tags = useApp((s) => s.tags);
  const filterTags = useApp((s) => s.filterTags);
  const indexing = useApp((s) => s.indexing);
  const enriching = useApp((s) => s.enriching);
  const update = useApp((s) => s.update);
  const [allTags, setAllTags] = useState(false);
  const usedTags = tags
    .filter((t) => t.count || filterTags.includes(t.id))
    .sort((a, b) => a.name.localeCompare(b.name, undefined, { sensitivity: 'base' }));
  const seeds = papers.filter((p) => p.seed).length;
  const libraryLike = view === 'library' || PAPER_VIEWS.includes(view);
  const nav = (key: View, Icon: typeof LibraryBig, label: string, count?: number, active = view === key) => (
    <Btn className={`nav ${active ? 'active' : ''}`} onClick={() => go(key)} aria-current={active ? 'page' : undefined}>
      <Icon size={17} />
      <span className="ellipsis">{label}</span>
      {count !== undefined && <span className="count">{count}</span>}
    </Btn>
  );
  const folderName = root.split(/[\\/]/).filter(Boolean).at(-1) || 'Choose a folder';
  return (
    <aside className="rail">
      <div className="brand drag">
        <Logo />
        Papercraft
      </div>
      <Btn variant="outline" className="folder" tip={root || 'Choose your papers folder'} onClick={chooseFolder} disabled={!!indexing}>
        <Folder size={16} />
        <span className="grow ellipsis">{folderName}</span>
        <ChevronsUpDown size={14} />
      </Btn>
      {nav('library', LibraryBig, 'Library', undefined, libraryLike)}
      {nav('explore', Compass, 'Explore')}
      {nav('notes', NotebookText, 'Notes')}
      {nav('chats', MessagesSquare, 'Chats')}
      <div className="label">Shelves</div>
      {nav('seed', Sprout, 'Seed papers', seeds)}
      {nav('survey', Layers3, 'Survey papers', papers.length - seeds)}
      <div className="label">
        Tags
        <Btn variant="icon sm" tip="Create a tag" onClick={() => createTag()}>
          <Plus size={15} />
        </Btn>
      </div>
      {(allTags ? usedTags : usedTags.slice(0, TAG_PREVIEW)).map((tag) => {
        const active = filterTags.includes(tag.id);
        return (
          <Btn
            key={tag.id}
            className={`nav ${active ? 'active' : ''}`}
            aria-pressed={active}
            onClick={() =>
              store.set((s) => ({
                filterTags: active ? s.filterTags.filter((id) => id !== tag.id) : [...s.filterTags, tag.id],
                view: ['library', 'seed', 'survey'].includes(s.view) ? s.view : 'library',
              }))
            }
          >
            <span className="dot" style={{ background: tag.color, margin: '0 4px' }} />
            <span className="ellipsis">{tag.name}</span>
            <span className="count">{tag.count}</span>
          </Btn>
        );
      })}
      {usedTags.length > TAG_PREVIEW && (
        <Btn className="nav more" aria-expanded={allTags} onClick={() => setAllTags((v) => !v)}>
          {allTags ? <ChevronUp size={16} /> : <ChevronDown size={16} />}
          <span className="ellipsis">{allTags ? 'Show less' : `Show ${usedTags.length - TAG_PREVIEW} more`}</span>
        </Btn>
      )}
      {!usedTags.length && (
        <div className="tiny" style={{ padding: '2px 12px' }}>
          {tags.length ? 'Tag papers to see them here.' : 'Create tags to group papers.'}
        </div>
      )}
      <div className="bottom" />
      {update && (
        <Btn
          className="nav update-chip"
          onClick={() => {
            store.set({ settingsTab: 'About' });
            go('settings');
          }}
        >
          <ArrowUpCircle size={17} />
          <span className="ellipsis">Update available</span>
        </Btn>
      )}
      {nav('settings', SettingsIcon, 'Settings')}
      <div className="status">
        <i className={`light ${indexing || enriching ? 'busy' : ''}`} />
        <div className="grow tiny">
          {indexing ? (
            <>
              <div className="ellipsis">
                {indexing.total ? `Indexing ${indexing.done} of ${indexing.total}` : 'Looking for PDFs…'}
              </div>
              <div className="meter">
                <i style={{ width: indexing.total ? `${(100 * indexing.done) / indexing.total}%` : '8%' }} />
              </div>
            </>
          ) : enriching ? (
            <div className="ellipsis">Recovering paper details…</div>
          ) : (
            <div className="ellipsis">{root ? `${papers.length} papers · up to date` : 'No folder selected'}</div>
          )}
        </div>
        {indexing ? (
          <Btn variant="icon sm" tip="Stop indexing" onClick={cancelIndex}>
            <X size={15} />
          </Btn>
        ) : (
          <Btn variant="icon sm" tip="Refresh library (Ctrl+R)" onClick={() => refresh()} disabled={!root}>
            <RefreshCw size={14} />
          </Btn>
        )}
      </div>
    </aside>
  );
}

function addMenu(anchor: Element) {
  openMenu(
    anchor,
    () => (
      <>
        <div className="label">Add PDFs from your computer</div>
        <MenuItem icon={<Sprout size={16} />} onClick={() => addPdfs(true)}>
          As Seed papers
        </MenuItem>
        <MenuItem icon={<Layers3 size={16} />} onClick={() => addPdfs(false)}>
          As Survey papers
        </MenuItem>
        <div className="sep" />
        <MenuItem icon={<Globe size={16} />} onClick={openOnlineSearch}>
          Search scholarly databases…
        </MenuItem>
      </>
    ),
    'end',
  );
}

function Toolbar() {
  const view = useApp((s) => s.view);
  const query = useApp((s) => s.query);
  const side = useApp((s) => s.side);
  const sidebar = useApp((s) => s.sidebar);
  const root = useApp((s) => s.root);
  const exploreMode = useApp((s) => s.exploreMode);
  const paper = useApp((s) => s.byPath.get(s.paper));
  const home = ['library', 'seed', 'survey'].includes(view);
  const book = PAPER_VIEWS.includes(view) && paper;
  const title = book
    ? paper.title
    : ({ settings: 'Settings', notes: 'Notes', chats: 'Chats' } as Record<string, string>)[view] ?? '';
  return (
    <header className={`toolbar drag ${mac ? '' : 'overlay'}`}>
      <Btn
        variant="icon"
        tip="Toggle sidebar (Ctrl+B)"
        onClick={() => {
          store.set({ sidebar: !sidebar });
          savePref({ sidebar: !sidebar });
        }}
      >
        <PanelLeft size={18} />
      </Btn>
      <span className="divider" />
      {home || view === 'explore' ? (
        <label className="search">
          <Search size={17} />
          <input
            id="search"
            value={query}
            placeholder={
              home ? 'Search papers, authors, abstracts…' : exploreMode === 'Recommended' ? 'Filter recommendations…' : exploreMode === 'Map' ? 'Search this map…' : 'Search this review…'
            }
            aria-label="Search"
            onChange={(e) => store.set({ query: e.target.value })}
            onKeyDown={(e) => {
              if (e.key === 'Escape') {
                store.set({ query: '' });
                (e.target as HTMLInputElement).blur();
              }
            }}
          />
          {query ? (
            <Btn variant="icon sm" tip="Clear search" onClick={() => store.set({ query: '' })}>
              <X size={14} />
            </Btn>
          ) : (
            <kbd>/</kbd>
          )}
        </label>
      ) : (
        <div className="flex grow">
          <Btn variant="icon" tip="Back" onClick={back}>
            <ArrowLeft size={18} />
          </Btn>
          <span className="title ellipsis">{title}</span>
        </div>
      )}
      {book ? (
        <>
          <div className="group nodrag" style={{ marginLeft: 8 }}>
            <Btn className={view === 'overview' ? 'current' : ''} onClick={() => openPaper(paper.path, 'overview')}>
              Overview
            </Btn>
            <Btn
              className={view === 'reader' ? 'current' : ''}
              disabled={paper.status === 'missing'}
              onClick={() => openPaper(paper.path, 'reader')}
            >
              PDF
            </Btn>
            <Btn
              className={view === 'alphaxiv' ? 'current' : ''}
              tip="Read this paper in alphaXiv, with citation previews and Skim"
              onClick={() => openPaper(paper.path, 'alphaxiv')}
            >
              alphaXiv
            </Btn>
          </div>
          <span className="divider" />
          <Btn variant="icon" tip="Edit tags" onClick={(e) => tagPicker(e.currentTarget, paper)}>
            <TagIcon size={17} />
          </Btn>
          <Btn variant={`icon ${side === 'notes' ? 'selected' : ''}`} tip="Notes" onClick={() => toggleSide('notes')}>
            <NotebookText size={17} />
          </Btn>
        </>
      ) : (
        <div className="grow" />
      )}
      {view !== 'settings' && view !== 'chats' && (
        <Btn
          className={`ask ${side === 'chat' ? 'selected' : ''}`}
          tip="Ask Anything (Ctrl+Shift+A)"
          onClick={() => toggleSide('chat')}
        >
          <Sparkles size={17} />
          <span>Ask Anything</span>
        </Btn>
      )}
      {home && (
        <Btn variant="primary" disabled={!root} onClick={(e) => addMenu(e.currentTarget)}>
          <Plus size={16} />
          Add papers
        </Btn>
      )}
      {view === 'explore' && (
        <Btn variant="primary" disabled={!root} onClick={openOnlineSearch}>
          <Globe size={16} />
          Search online
        </Btn>
      )}
      {book && (
        <Btn variant="icon" tip="Paper options" onClick={(e) => paperMenu(e.currentTarget, paper)}>
          <Ellipsis size={18} />
        </Btn>
      )}
    </header>
  );
}

function Onboarding() {
  return (
    <div className="scroll">
      <div className="onboarding">
        <Logo size={56} />
        <h1>Welcome to Papercraft</h1>
        <p className="sub">
          Choose the folder where you keep your research PDFs. Papercraft indexes it locally. Your files stay where they
          are.
        </p>
        <Btn variant="primary" onClick={chooseFolder}>
          <Folder size={16} />
          Choose papers folder
        </Btn>
        <span className="tiny">You can also drop a folder anywhere on this window.</span>
      </div>
    </div>
  );
}

function Workspace() {
  const view = useApp((s) => s.view);
  const side = useApp((s) => s.side);
  const root = useApp((s) => s.root);
  const ready = useApp((s) => s.ready);
  const paper = useApp((s) => s.paper);
  const [warmAlphaxiv, setWarmAlphaxiv] = useState('');
  useEffect(() => {
    if (view === 'alphaxiv' && paper) setWarmAlphaxiv(paper);
    else if (!paper || (warmAlphaxiv && paper !== warmAlphaxiv)) setWarmAlphaxiv('');
  }, [view, paper, warmAlphaxiv]);
  if (!ready)
    return (
      <div className="workspace">
        <div className="empty grow">
          <Loader className="spin" size={22} />
        </div>
      </div>
    );
  const needsRoot = !root && view !== 'settings' && view !== 'chats';
  const keepAlphaxiv = !needsRoot && Boolean(paper) && (view === 'alphaxiv' || warmAlphaxiv === paper);
  let body = null;
  if (needsRoot) body = <Onboarding />;
  else if (view === 'overview' && paper) body = <Overview />;
  else if (view === 'reader' && paper)
    body = (
      <Suspense fallback={<div className="reader" />}>
        <Reader />
      </Suspense>
    );
  else if (view === 'alphaxiv' && paper) body = null;
  else if (view === 'explore') body = <Explore />;
  else if (view === 'notes') body = <NotesView />;
  else if (view === 'chats') body = <ChatsView />;
  else if (view === 'settings') body = <Settings />;
  else body = <Library />;
  return (
    <div className="workspace">
      {body}
      {keepAlphaxiv && (
        <Suspense fallback={view === 'alphaxiv' ? <div className="reader" /> : null}>
          <Alphaxiv key={paper} active={view === 'alphaxiv'} />
        </Suspense>
      )}
      {!needsRoot && side === 'chat' && view !== 'chats' && <ChatPanel />}
      {!needsRoot && side === 'notes' && view !== 'notes' && <NotesPanel />}
      {!needsRoot && side === 'overview' && paper && <OverviewPanel />}
    </div>
  );
}

function useGlobalKeys() {
  useEffect(() => {
    const key = (e: KeyboardEvent) => {
      const mod = e.ctrlKey || e.metaKey;
      const k = e.key.toLowerCase();
      const typing = (e.target as HTMLElement).matches?.('input, textarea, select, [contenteditable]');
      const s = store.get();
      if (mod && k === 'o') {
        e.preventDefault();
        chooseFolder();
      } else if (mod && k === 'b') {
        e.preventDefault();
        store.set({ sidebar: !s.sidebar });
        savePref({ sidebar: !s.sidebar });
      } else if (mod && k === 'r') {
        e.preventDefault();
        refresh();
      } else if (mod && e.shiftKey && k === 'a') {
        e.preventDefault();
        toggleSide('chat');
      } else if (mod && k === ',') {
        e.preventDefault();
        go('settings');
      } else if ((k === '/' && !typing) || (mod && k === 'f' && s.view !== 'reader')) {
        const search = document.getElementById('search') as HTMLInputElement | null;
        if (search) {
          e.preventDefault();
          search.focus();
          search.select();
        }
      } else if (k === 'escape' && !typing && !e.defaultPrevented) {
        if (s.side) store.set({ side: '' });
        else if (s.view === 'overview' || s.view === 'settings' || s.view === 'notes' || s.view === 'chats') back();
      }
    };
    window.addEventListener('keydown', key);
    return () => window.removeEventListener('keydown', key);
  }, []);
}

function useDrop() {
  const [over, setOver] = useState(false);
  useEffect(() => {
    let depth = 0;
    const enter = (e: DragEvent) => {
      if (!e.dataTransfer?.types.includes('Files')) return;
      depth++;
      setOver(true);
    };
    const leave = () => {
      depth = Math.max(0, depth - 1);
      if (!depth) setOver(false);
    };
    const overHandler = (e: DragEvent) => e.preventDefault();
    const drop = async (e: DragEvent) => {
      e.preventDefault();
      depth = 0;
      setOver(false);
      const files = [...(e.dataTransfer?.files ?? [])];
      const paths = files.map((f) => bridge.pathForFile(f)).filter(Boolean);
      const pdfs = paths.filter((p) => p.toLowerCase().endsWith('.pdf'));
      if (pdfs.length) {
        if (!store.get().root) return;
        importFiles(pdfs, store.get().view === 'seed');
      } else if (paths.length === 1) openFolder(paths[0]);
    };
    window.addEventListener('dragenter', enter);
    window.addEventListener('dragleave', leave);
    window.addEventListener('dragover', overHandler);
    window.addEventListener('drop', drop);
    return () => {
      window.removeEventListener('dragenter', enter);
      window.removeEventListener('dragleave', leave);
      window.removeEventListener('dragover', overHandler);
      window.removeEventListener('drop', drop);
    };
  }, []);
  return over;
}

export function App() {
  const sidebar = useApp((s) => s.sidebar);
  useGlobalKeys();
  const dropping = useDrop();
  return (
    <div className="app">
      {sidebar && <Rail />}
      <main className="main">
        <Toolbar />
        <Workspace />
      </main>
      <PopoverHost />
      <ModalHost />
      <Toasts />
      {dropping && <div className="drop-hint">Drop PDFs to add them, or a folder to open it</div>}
    </div>
  );
}
