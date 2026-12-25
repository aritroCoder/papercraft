import { bridge, call, job, on, start } from './api';
import { PAPER_VIEWS, store, type Side, type Update, type View } from './store';
import type { LibraryState, Paper, Quote } from './types';
import { THEMES } from './themes';

let toastId = 0;

export function toast(text: string, action?: { label: string; run: () => void }, ms = 4200) {
  const id = ++toastId;
  store.set((s) => ({ toasts: [...s.toasts.slice(-2), { id, text, action }] }));
  setTimeout(() => store.set((s) => ({ toasts: s.toasts.filter((t) => t.id !== id) })), ms);
}

export function fail(error: unknown) {
  const message = error instanceof Error ? error.message : String(error);
  if (message !== 'Cancelled') toast(message);
}

function applyLibrary(data: LibraryState) {
  store.set((s) => ({
    root: data.root,
    papers: data.papers,
    tags: data.tags,
    recent: data.recent,
    filterTags: s.filterTags.filter((id) => data.tags.some((t) => t.id === id)),
    paper: data.papers.some((p) => p.path === s.paper) ? s.paper : '',
    view:
      !data.papers.some((p) => p.path === s.paper) && PAPER_VIEWS.includes(s.view)
        ? 'library'
        : s.view,
  }));
}

export function applyTheme(name: string) {
  const theme = THEMES[name] ?? THEMES.Still;
  const root = document.documentElement;
  for (const [key, value] of Object.entries(theme.vars)) root.style.setProperty(key, value);
  root.dataset.theme = name;
  root.style.colorScheme = theme.dark ? 'dark' : 'light';
  bridge.setTheme({ background: theme.vars['--rail'], symbol: theme.vars['--soft'], dark: Boolean(theme.dark) });
  store.set({ theme: name });
}

export async function init() {
  on('library.changed', applyLibrary);
  on('paper.updated', (paper: Paper) => {
    store.set((s) => ({ papers: s.papers.map((p) => (p.path === paper.path ? paper : p)) }));
  });
  on('thumb.ready', ({ path, name }) => store.set((s) => ({ thumbs: { ...s.thumbs, [path]: name } })));
  on('library.indexing', ({ job }) => store.set({ indexJob: job, indexing: { done: 0, total: 0, name: '' } }));
  on('job.progress', ({ id, kind, data }) => {
    if (kind === 'index' && id === store.get().indexJob) store.set({ indexing: data });
    if (kind === 'enrich') store.set({ enriching: data.path });
  });
  on('job.done', ({ kind, result, error }) => {
    if (kind === 'index') {
      store.set({ indexing: null, indexJob: '' });
      if (error && error !== 'Cancelled') toast(`Indexing stopped: ${error}`);
      else if (result?.errors) toast(`${result.total} PDFs indexed · ${result.errors} need attention`);
    }
    if (kind === 'enrich') store.set({ enriching: '' });
  });
  on('updates.progress', (updateProgress) => store.set({ updateProgress }));
  on('research.error', (message: string) => toast(message));
  on('backend.exit', () => toast('The Papercraft service restarted. Your library is safe.'));
  on('alphaxiv.error', (message: string) => fail(new Error(message)));
  const data = await call<LibraryState & { version: string; prefs: Record<string, any>; update: Update | null }>('app.init');
  const prefs = data.prefs;
  applyTheme(prefs.theme || 'Still');
  store.set({
    ready: true,
    collectSideChats: Boolean(prefs.researchData?.enabled && prefs.researchData?.sideChats),
    version: data.version,
    sidebar: prefs.sidebar ?? true,
    sort: prefs.librarySort || 'Recently added',
    grid: Boolean(prefs.libraryGrid),
    chat: prefs.chatActive || '',
    autoUpdates: prefs.autoUpdates !== false,
    update: data.update,
    updateChecked: prefs.updateChecked || 0,
  });
  bridge.appInfo().then(({ packaged }) => store.set({ packaged }));
  scheduleUpdateChecks();
  applyLibrary(data);
  const folder = await bridge.startFolder();
  if (folder) await openFolder(folder);
  else if (data.root) refresh();
}

export function savePref(values: Record<string, unknown>) {
  call('prefs.set', { values }).catch(() => {});
}

export async function chooseFolder() {
  const folder = await bridge.chooseFolder(store.get().root);
  if (folder) await openFolder(folder);
}

export async function openFolder(folder: string) {
  try {
    const data = await call<LibraryState>('library.open', { folder });
    store.set({ view: 'library', paper: '', side: '', query: '', filterTags: [], thumbs: {} });
    applyLibrary(data);
  } catch (error) {
    fail(error);
  }
}

export function refresh(force = false) {
  call('library.refresh', { force }).catch(fail);
}

export function cancelIndex() {
  const id = store.get().indexJob;
  if (id) call('job.cancel', { id });
}

export function go(view: View) {
  store.set((s) => ({
    view,
    previous: s.view === view ? s.previous : s.view,
    side: view === 'chats' || view === 'notes' || view === 'settings' ? '' : s.side,
  }));
}

export function back() {
  const { view, previous } = store.get();
  if (view === 'reader' || view === 'alphaxiv') return go('overview');
  go(previous && previous !== view && !PAPER_VIEWS.includes(previous) ? previous : 'library');
}

export function openPaper(path: string, view: View = 'overview') {
  store.set((s) => ({
    paper: path,
    view,
    previous: PAPER_VIEWS.includes(s.view) ? s.previous : s.view,
    side: s.side === 'overview' ? '' : s.side,
  }));
}

export function peekPaper(path: string) {
  store.set({ paper: path, side: 'overview' });
}

export function read(path: string, page?: number) {
  openPaper(path, 'reader');
  if (page) jumpTo(path, page);
}

export function jumpTo(path: string, page: number) {
  const s = store.get();
  // The alphaXiv tab follows page links for its own paper; it falls back to the PDF tab.
  if (s.paper !== path || (s.view !== 'reader' && s.view !== 'alphaxiv')) openPaper(path, 'reader');
  store.set({ jump: { path, page, nonce: Date.now() } });
}

export function toggleSide(side: Side) {
  store.set((s) => ({ side: s.side === side ? '' : side, previousSide: s.side }));
}

export function addToChat(quote: Quote) {
  store.set({ quote, quoteChat: store.get().chat, side: store.get().view === 'chats' ? '' : 'chat' });
}

export async function setShelf(paths: string[], seed: boolean) {
  try {
    await call('library.setSeed', { paths, seed });
    toast(
      paths.length === 1
        ? `Moved to ${seed ? 'Seed' : 'Survey'} papers`
        : `${paths.length} papers moved to ${seed ? 'Seed' : 'Survey'}`,
      { label: 'Undo', run: () => call('library.setSeed', { paths, seed: !seed }) },
    );
  } catch (error) {
    fail(error);
  }
}

export async function addPdfs(seed: boolean) {
  const files = await bridge.choosePdfs({ title: `Add ${seed ? 'Seed' : 'Survey'} papers` });
  if (files.length) importFiles(files, seed);
}

export async function importFiles(files: string[], seed: boolean) {
  try {
    const running = await start<{ added: string[]; failed: { name: string; error: string }[] }>(
      'library.addFiles',
      { paths: files, seed },
    );
    toast(`Adding ${files.length} PDF${files.length === 1 ? '' : 's'}…`);
    const result = await running.done;
    if (result.failed.length) toast(`${result.failed[0].name}: ${result.failed[0].error}`);
    else toast(`Added ${result.added.length} paper${result.added.length === 1 ? '' : 's'} to ${seed ? 'Seed' : 'Survey'}`);
  } catch (error) {
    fail(error);
  }
}

let thumbQueue = new Set<string>();
let thumbTimer = 0;

export function wantThumb(path: string) {
  if (store.get().thumbs[path] || thumbQueue.has(path)) return;
  thumbQueue.add(path);
  clearTimeout(thumbTimer);
  thumbTimer = window.setTimeout(async () => {
    const paths = [...thumbQueue];
    thumbQueue = new Set();
    const ready = await call<Record<string, string>>('thumbs.get', { paths }).catch(() => ({}));
    if (Object.keys(ready).length) store.set((s) => ({ thumbs: { ...s.thumbs, ...ready } }));
  }, 16);
}

export const paperOf = (path: string) => store.get().byPath.get(path);

export async function checkUpdates() {
  const update = await job<Update | null>('updates.check');
  const { updateInstalled, updateStage } = store.get();
  if (!updateInstalled && updateStage === 'idle') store.set({ update, updateChecked: Date.now() / 1000 });
  return update;
}

function scheduleUpdateChecks() {
  // Background checks stay quiet on failure; Settings → About reports errors.
  const tick = () => {
    const { autoUpdates, updateInstalled, updateStage } = store.get();
    if (autoUpdates && !updateInstalled && updateStage === 'idle') checkUpdates().catch(() => {});
  };
  setTimeout(tick, 5000);
  setInterval(tick, 3600_000);
}
