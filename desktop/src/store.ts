import { useSyncExternalStore } from 'react';
import type { Paper, Quote, Tag } from './types';

export type View =
  | 'library'
  | 'seed'
  | 'survey'
  | 'overview'
  | 'reader'
  | 'alphaxiv'
  | 'explore'
  | 'notes'
  | 'chats'
  | 'settings';

// Views of one open paper; the toolbar switches between them.
export const PAPER_VIEWS: View[] = ['overview', 'reader', 'alphaxiv'];

export type Side = '' | 'chat' | 'notes' | 'overview';

export interface Toast {
  id: number;
  text: string;
  action?: { label: string; run: () => void };
}

export interface State {
  ready: boolean;
  version: string;
  root: string;
  papers: Paper[];
  byPath: Map<string, Paper>;
  tags: Tag[];
  recent: string[];
  indexing: { done: number; total: number; name: string } | null;
  indexJob: string;
  enriching: string;
  view: View;
  previous: View;
  paper: string;
  side: Side;
  previousSide: Side;
  sidebar: boolean;
  theme: string;
  query: string;
  filterTags: number[];
  sort: 'Title' | 'Recently added' | 'Year' | 'Last read';
  grid: boolean;
  toasts: Toast[];
  thumbs: Record<string, string>;
  quote: Quote | null;
  quoteChat: string;
  jump: { path: string; page: number; nonce: number } | null;
  readerPage: number;
  settingsTab: string;
  collectSideChats: boolean;
  exploreMode: 'List' | 'Map' | 'Recommended';
  recommendFrom: string[];
  discovery: { review: number; stage: string; cancel: () => void } | null;
  chat: string;
  note: number;
  autoUpdates: boolean;
  update: Update | null;
  updateChecked: number;
  updateInstalled: boolean;
  updateStage: 'idle' | 'downloading' | 'ready' | 'installing';
  updateProgress: number;
  updateError: string;
  packaged: boolean;
}

export interface Update {
  version: string;
  tag: string;
  url: string;
  current: string;
  target: string;
  installer: boolean;
}

let state: State = {
  ready: false,
  version: '',
  root: '',
  papers: [],
  byPath: new Map(),
  tags: [],
  recent: [],
  indexing: null,
  indexJob: '',
  enriching: '',
  view: 'library',
  previous: 'library',
  paper: '',
  side: '',
  previousSide: '',
  sidebar: true,
  theme: 'Still',
  query: '',
  filterTags: [],
  sort: 'Recently added',
  grid: false,
  toasts: [],
  thumbs: {},
  quote: null,
  quoteChat: '',
  jump: null,
  readerPage: 1,
  settingsTab: 'Appearance',
  collectSideChats: false,
  exploreMode: 'List',
  recommendFrom: [],
  discovery: null,
  chat: '',
  note: 0,
  autoUpdates: true,
  update: null,
  updateChecked: 0,
  updateInstalled: false,
  updateStage: 'idle',
  updateProgress: 0,
  updateError: '',
  packaged: false,
};

const subscribers = new Set<() => void>();

export const store = {
  get: () => state,
  set(update: Partial<State> | ((s: State) => Partial<State>)) {
    const patch = typeof update === 'function' ? update(state) : update;
    if (patch.papers) patch.byPath = new Map(patch.papers.map((p) => [p.path, p]));
    state = { ...state, ...patch };
    subscribers.forEach((notify) => notify());
  },
  subscribe(notify: () => void) {
    subscribers.add(notify);
    return () => void subscribers.delete(notify);
  },
};

export function useApp<T>(selector: (s: State) => T): T {
  return useSyncExternalStore(store.subscribe, () => selector(state));
}

export function openRecommendations(recommendFrom: string[]) {
  store.set({ view: 'explore', exploreMode: 'Recommended', recommendFrom, query: '', side: '' });
}
