import { memo, useEffect, useMemo, useRef, useState, useSyncExternalStore, type ReactNode } from 'react';
import {
  ArrowUp,
  AtSign,
  BookOpen,
  Check,
  ChevronDown,
  CircleAlert,
  FileText,
  History,
  Loader,
  Maximize2,
  MessageSquarePlus,
  MessagesSquare,
  PanelRightOpen,
  Pencil,
  Plus,
  RotateCcw,
  Search,
  Settings as SettingsIcon,
  Sparkles,
  SquarePen,
  Square,
  Trash2,
  Wrench,
  X,
} from 'lucide-react';
import { bridge, call, finishedEarly, on } from './api';
import { fail, go, jumpTo, openPaper, savePref, toast } from './actions';
import { PAPER_VIEWS, store, useApp } from './store';
import type { Connection, Conversation, Quote, Source, ToolEvent, Turn } from './types';
import { ask, Btn, Logo, MenuItem, openMenu, prompt, relativeTime, shortAuthors, useDebounced } from './ui';
import { pageLink, parsePageLink, renderMarkdown } from './markdown';

// ---- chat data, shared by the side panel, the Chats view and side chats ----

interface Thread {
  conversation: Conversation;
  turns: Turn[];
  sources: string[] | null;
}

interface Running {
  job: string;
  tools: ToolEvent[];
  turn: Turn;
}

interface SideChat {
  id: string;
  parent: { thread_id: string; title: string };
  sources: string[];
  quote: Quote | null;
  turns: Turn[];
  draft: string;
}

interface ChatData {
  list: Conversation[];
  threads: Record<string, Thread>;
  running: Record<string, Running>;
  connections: Connection[];
  side: SideChat | null;
  sending: string[];
}

const NO_SOURCES: string[] = [];
const NO_CONNECTION = 'Add a Bedrock connection to start chatting.';
let data: ChatData = { list: [], threads: {}, running: {}, connections: [], side: null, sending: [] };
const subs = new Set<() => void>();
const setData = (patch: Partial<ChatData>) => {
  data = { ...data, ...patch };
  subs.forEach((s) => s());
};
const useChat = <T,>(select: (d: ChatData) => T) =>
  useSyncExternalStore(
    (s) => (subs.add(s), () => void subs.delete(s)),
    () => select(data),
  );
const sideKey = (id: string) => 'side:' + id;

async function loadList(query = '') {
  const list = await call<Conversation[]>('chat.list', { query });
  if (!query) setData({ list });
  return list;
}

async function loadThread(id: string) {
  const result = await call<Thread & { running: string[] }>('chat.get', { id });
  setData({ threads: { ...data.threads, [id]: result } });
  return result;
}

async function loadConnections() {
  const result = await call<{ connections: Connection[] }>('ai.list');
  setData({ connections: result.connections });
}

async function saveSources(id: string, paths: string[]) {
  await call('chat.saveSources', { id, paths });
  const thread = data.threads[id];
  if (thread) setData({ threads: { ...data.threads, [id]: { ...thread, sources: paths } } });
}

on('job.progress', ({ id, kind, data: progress }) => {
  if (kind !== 'chat' || !progress.tool) return;
  const entry = Object.entries(data.running).find(([, r]) => r.job === id);
  if (!entry) return;
  const [key, running] = entry;
  const tools = [...running.tools.filter((t) => t.id !== progress.tool.id), progress.tool];
  setData({ running: { ...data.running, [key]: { ...running, tools } } });
});

on('job.done', async ({ kind, meta, result, error }) => {
  if (kind !== 'chat') return;
  const running = data.running[meta.conversation];
  const { [meta.conversation]: _done, ...rest } = data.running;
  setData({ running: rest });
  if (meta.temporary) {
    const side = data.side;
    if (!side || sideKey(side.id) !== meta.conversation) return;
    const turn: Turn = result ?? { ...running?.turn, state: 'error', error, tools: running?.tools ?? [] };
    setData({ side: { ...side, turns: [...side.turns, turn] } });
    return;
  }
  await loadThread(meta.conversation).catch(() => {});
  loadList().catch(() => {});
});

on('chat.renamed', ({ id, title }) => {
  const thread = data.threads[id];
  setData({
    list: data.list.map((c) => (c.id === id ? { ...c, title } : c)),
    threads: thread ? { ...data.threads, [id]: { ...thread, conversation: { ...thread.conversation, title } } } : data.threads,
  });
});

export async function newChat(sources?: string[]) {
  const id = await call<string>('chat.create');
  if (sources?.length) await call('chat.saveSources', { id, paths: sources });
  store.set({ chat: id });
  savePref({ chatActive: id });
  await loadThread(id);
  loadList();
  return id;
}

async function ensureChat() {
  const current = store.get().chat;
  if (current && (data.threads[current] || (await loadThread(current).catch(() => null)))) return current;
  const list = data.list.length ? data.list : await loadList();
  if (list.length) {
    store.set({ chat: list[0].id });
    await loadThread(list[0].id);
    return list[0].id;
  }
  return newChat();
}

function selectChat(id: string) {
  store.set({ chat: id });
  savePref({ chatActive: id });
  loadThread(id).catch(fail);
}

function closeSide() {
  const side = data.side;
  if (!side) return;
  const running = data.running[sideKey(side.id)];
  if (running) call('job.cancel', { id: running.job });
  setData({ side: null });
}

function openSide(parent: { thread_id: string; title: string }, quote: Quote, sources: string[], draft = '') {
  closeSide();
  const side: SideChat = { id: crypto.randomUUID(), parent, sources, quote, turns: [], draft };
  setData({ side });
  return side;
}

// A passage from a paper opens a side chat beside the active chat, which it follows up on.
// When a question is provided and a Bedrock connection is ready, it asks right away.
export async function askInSideChat(quote: Quote, question?: string) {
  if (quote.text.length > 12000) return toast('Select a shorter passage (up to 12,000 characters).');
  store.set({ side: store.get().view === 'chats' ? '' : 'chat' });
  try {
    const id = await ensureChat();
    const thread = data.threads[id];
    const sources = [...new Set([...(thread?.sources ?? []), ...(quote.path ? [quote.path] : [])])];
    const parent = { thread_id: id, title: thread?.conversation.title ?? 'Chat' };
    const side = openSide(parent, quote, sources, question ?? '');
    if (!question) return;
    if (!data.connections.length) await loadConnections().catch(() => {});
    const saved = localStorage.getItem('chatConnection') ?? '';
    const chosen = data.connections.find((c) => c.id === saved) ?? data.connections[0];
    if (!chosen) return;
    const reply = await call<{ job: string; turn: Turn }>('chat.sendSide', {
      side: side.id,
      question,
      quote,
      sources,
      connection: chosen.id,
      parent,
      history: [],
      mentions: [],
    });
    if (data.side?.id !== side.id) return;
    if (!finishedEarly(reply.job))
      setData({ running: { ...data.running, [sideKey(side.id)]: { job: reply.job, tools: [], turn: reply.turn } } });
    setData({ side: { ...data.side, draft: '', quote: null } });
  } catch (error) {
    fail(error);
  }
}

window.addEventListener('papercraft:ask', async (event) => {
  const path = (event as CustomEvent<string>).detail;
  const id = await ensureChat();
  const thread = data.threads[id];
  if (thread?.turns.length) await newChat([path]);
  else await saveSources(id, [...new Set([...(thread?.sources ?? []), path])]);
  setTimeout(() => (document.querySelector('.side .composer textarea') as HTMLTextAreaElement | null)?.focus(), 50);
});

// ---- rendering ----

function onMarkdownClick(event: React.MouseEvent) {
  const anchor = (event.target as HTMLElement).closest('a');
  if (!anchor) return;
  event.preventDefault();
  const href = anchor.getAttribute('href') ?? '';
  const page = parsePageLink(href);
  if (page) jumpTo(page.path, page.page);
  else if (/^https?:/.test(href)) bridge.openExternal(href);
}

export const Markdown = memo(function Markdown({ text, className = '' }: { text: string; className?: string }) {
  const html = useMemo(() => renderMarkdown(text), [text]);
  return <div className={`md selectable ${className}`} onClick={onMarkdownClick} dangerouslySetInnerHTML={{ __html: html }} />;
});

// Answers cite pages as [paper_<id> p. N], or as ranges and lists like [paper_<id> pp. 2, 5–6].
// Each page or range becomes its own link, and only if the tools actually read all of it.
function linkCitations(text: string, sources: Source[] = []) {
  const numbers = new Map(sources.map((s, i) => [s.paper_id, i + 1]));
  const verified = new Map(sources.map((s) => [s.paper_id, s]));
  return text.replace(/\[(paper_[a-f0-9]{16}) pp?\.\s*(\d+(?:\s*[-–—,]\s*\d+)*)\]/g, (_m, id: string, pages: string) => {
    const source = verified.get(id);
    return pages
      .split(',')
      .map((part) => {
        const ends = part.split(/[-–—]/).map(Number);
        const [first, last] = [ends[0], ends.at(-1)!];
        const read = source?.pages.filter((p) => p >= first && p <= last).length;
        if (!source || !read || read !== last - first + 1) return '[Unverified citation]';
        const label = first === last ? `p. ${first}` : `pp. ${first}–${last}`;
        return `[[Source ${numbers.get(id)} · ${label}]](${pageLink(source.path, first)})`;
      })
      .join(' ');
  });
}

function ToolLog({ tools, open = false }: { tools: ToolEvent[]; open?: boolean }) {
  if (!tools.length) return null;
  return (
    <details className="tools-log" open={open}>
      <summary>
        <Wrench size={13} />
        {tools.length} tool call{tools.length === 1 ? '' : 's'}
      </summary>
      <ul>
        {tools.map((t) => (
          <li key={t.id}>
            {t.state === 'running' ? (
              <Loader size={13} className="spin" />
            ) : t.state === 'error' ? (
              <CircleAlert size={13} color="#c73a3a" />
            ) : (
              <Check size={13} />
            )}
            <span>
              {t.label}
              {t.detail && <span className="tiny"> — {t.detail.split('\n')[0]}</span>}
            </span>
          </li>
        ))}
      </ul>
    </details>
  );
}

function SourceChips({ turn }: { turn: Turn }) {
  const byPath = useApp((s) => s.byPath);
  const chips = (turn.sources ?? []).flatMap((source, index) => {
    const paper = byPath.get(source.path);
    const label = shortAuthors(paper?.authors ?? '') || source.title.split(/\s+/).slice(0, 4).join(' ');
    return source.pages.slice(0, 6).map((page) => (
      <button
        type="button"
        key={source.path + page}
        className="chip"
        title={`Source ${index + 1}: ${source.title}, page ${page}`}
        onClick={() => jumpTo(source.path, page)}
      >
        <FileText size={13} />
        <span className="ellipsis">
          {index + 1}. {label} · p. {page}
        </span>
      </button>
    ));
  });
  return chips.length ? <div className="chips">{chips}</div> : null;
}

function QuotePreview({ quote }: { quote: Quote }) {
  const label = quote.role ? `From ${quote.role === 'assistant' ? 'an answer' : 'a question'}` : quote.page ? `p. ${quote.page}` : 'Abstract';
  return (
    <div className="quoted two">
      {label} · “{quote.text}”
    </div>
  );
}

const TurnView = memo(function TurnView({ turn, index, onRetry }: { turn: Turn; index: number; onRetry?: (turn: Turn) => void }) {
  const answer = useMemo(() => (turn.answer ? linkCitations(turn.answer, turn.sources) : ''), [turn.answer, turn.sources]);
  return (
    <>
      <div className="question selectable" data-index={index} data-role="user">
        {turn.quote && <QuotePreview quote={turn.quote} />}
        {turn.question}
      </div>
      <div className="answer">
        <div className="who">
          <Logo size={18} />
          Papercraft
          {turn.model && <span className="tiny" style={{ fontWeight: 450 }}>{turn.model.split('/').at(-1)}</span>}
        </div>
        {answer ? (
          <div data-index={index} data-role="assistant">
            <Markdown text={answer} />
          </div>
        ) : null}
        {turn.state !== 'complete' && (
          <div className="error">
            {turn.error || 'Interrupted before completion.'}
            {onRetry && (
              <Btn variant="link" style={{ marginLeft: 8 }} onClick={() => onRetry(turn)}>
                <RotateCcw size={13} />
                Retry
              </Btn>
            )}
          </div>
        )}
        <SourceChips turn={turn} />
        <ToolLog tools={turn.tools ?? []} />
      </div>
    </>
  );
});

function PendingTurn({ running }: { running: Running }) {
  return (
    <>
      <div className="question selectable">
        {running.turn.quote && <QuotePreview quote={running.turn.quote} />}
        {running.turn.question}
      </div>
      <div className="answer">
        <div className="who">
          <Logo size={18} />
          Papercraft
        </div>
        <div className="flex tiny">
          <span className="typing">
            <i />
            <i />
            <i />
          </span>
          {running.tools.at(-1)?.state === 'running' ? running.tools.at(-1)!.label : 'Thinking…'}
        </div>
        <ToolLog tools={running.tools} open />
      </div>
    </>
  );
}

function SourcePicker({ sources, onChange }: { sources: string[]; onChange: (paths: string[]) => void }) {
  const papers = useApp((s) => s.papers);
  const [text, setText] = useState('');
  const [chosen, setChosen] = useState(sources);
  const set = new Set(chosen);
  const words = text.toLowerCase().split(/\s+/).filter(Boolean);
  const shown = papers
    .filter((p) => words.every((w) => `${p.title} ${p.authors} ${p.year}`.toLowerCase().includes(w)))
    .sort((a, b) => Number(sources.includes(b.path)) - Number(sources.includes(a.path)));
  const update = (paths: string[]) => {
    setChosen(paths);
    onChange(paths);
  };
  return (
    <div style={{ width: 340 }}>
      <div className="label">Papers to focus on</div>
      <label className="field">
        <Search size={14} />
        <input autoFocus placeholder="Search your library…" value={text} onChange={(e) => setText(e.target.value)} />
      </label>
      <div style={{ maxHeight: 300, overflow: 'auto' }}>
        {shown.map((p) => (
          <label key={p.path} className="btn" style={{ justifyContent: 'flex-start', gap: 10 }} title={`${p.title}\n${p.authors}`}>
            <input
              type="checkbox"
              checked={set.has(p.path)}
              onChange={() => update(set.has(p.path) ? chosen.filter((x) => x !== p.path) : [...chosen, p.path])}
            />
            <span className="grow ellipsis">{p.title}</span>
          </label>
        ))}
        {!shown.length && <div className="tiny" style={{ padding: 10 }}>No matching papers.</div>}
      </div>
      <div className="sep" />
      <div className="row" style={{ padding: '2px 6px' }}>
        <span className="tiny">The model can still search your whole library.</span>
        <span className="flex">
          {shown.some((p) => !set.has(p.path)) && (
            <Btn variant="link" onClick={() => update([...new Set([...chosen, ...shown.map((p) => p.path)])])}>
              Select all
            </Btn>
          )}
          {chosen.length > 0 && (
            <Btn variant="link" onClick={() => update([])}>
              Clear
            </Btn>
          )}
        </span>
      </div>
    </div>
  );
}

// ---- composer, shared by saved chats and side chats ----

interface Mention {
  thread_id: string;
  title: string;
}

function mentioned(text: string, labels: Record<string, string>): Mention[] {
  const found: Mention[] = [];
  for (const label of Object.keys(labels).sort((a, b) => b.length - a.length)) {
    if (text.includes(label)) {
      text = text.replaceAll(label, '');
      found.push({ thread_id: labels[label], title: label.slice(1) });
    }
  }
  return found;
}

interface ComposerProps {
  draft: string;
  setDraft: (text: string) => void;
  quote: Quote | null;
  setQuote: (quote: Quote | null) => void;
  sources: string[];
  setSources: (paths: string[]) => void;
  running?: Running;
  locked?: boolean;
  exclude?: string;
  placeholder: string;
  autoFocus?: boolean;
  onSend: (question: string, quote: Quote | null, mentions: Mention[], connection: Connection) => Promise<void>;
}

function Composer(props: ComposerProps) {
  const { draft, setDraft, quote, setQuote, sources, setSources, running } = props;
  const connections = useChat((d) => d.connections);
  const list = useChat((d) => d.list);
  const [connection, setConnection] = useState(() => localStorage.getItem('chatConnection') ?? '');
  const [status, setStatus] = useState('');
  const [ownSend, setSending] = useState(false);
  const sending = ownSend || Boolean(props.locked);
  const [labels, setLabels] = useState<Record<string, string>>({});
  const [picker, setPicker] = useState<{ prefix: string; index: number } | null>(null);
  const area = useRef<HTMLTextAreaElement>(null);
  const chosen = connections.find((c) => c.id === connection) ?? connections[0];

  const candidates = useMemo(() => {
    if (!picker) return [];
    const q = picker.prefix.toLowerCase();
    return list.filter((c) => c.id !== props.exclude && c.last_question && c.title.toLowerCase().includes(q)).slice(0, 8);
  }, [picker, list, props.exclude]);

  const updatePicker = (text: string, caret: number) => {
    const before = text.slice(0, caret);
    const at = before.lastIndexOf('@');
    if (at < 0 || (at > 0 && !/\s/.test(before[at - 1])) || caret - at > 120 || before.slice(at).includes('\n')) return setPicker(null);
    if (!data.list.length) loadList();
    setPicker({ prefix: before.slice(at + 1), index: 0 });
  };

  const insertMention = (chat: Conversation) => {
    const el = area.current!;
    const caret = el.selectionStart;
    const at = draft.slice(0, caret).lastIndexOf('@');
    const label = '@' + chat.title;
    const next = draft.slice(0, at) + label + ' ' + draft.slice(caret);
    setDraft(next);
    setLabels((l) => ({ ...l, [label]: chat.id }));
    setPicker(null);
    requestAnimationFrame(() => {
      el.focus();
      el.selectionStart = el.selectionEnd = at + label.length + 1;
    });
  };

  const send = async () => {
    const question = draft.trim();
    if (!question || running || sending) return;
    if (!chosen) return setStatus(NO_CONNECTION);
    setStatus('');
    setSending(true);
    try {
      await props.onSend(question, quote, mentioned(question, labels), chosen);
      setLabels({});
    } catch (error) {
      setStatus(error instanceof Error ? error.message : String(error));
    } finally {
      setSending(false);
    }
  };

  useEffect(() => {
    if (props.autoFocus) area.current?.focus();
  }, [props.autoFocus]);

  const sourceLabel = sources.length ? `${sources.length} paper${sources.length === 1 ? '' : 's'}` : 'Library';
  return (
    <div className="compose">
      <div className="composer" style={{ position: 'relative' }}>
        {quote && (
          <div className="quote-card">
            <div className="grow">
              <b>
                {quote.role ? `From ${quote.role === 'assistant' ? 'an answer' : 'a question'}` : quote.page ? `p. ${quote.page}` : 'Abstract'} ·{' '}
                {(quote.title ?? '').split(/\s+/).slice(0, 6).join(' ')}
              </b>
              <span className="two">“{quote.text}”</span>
            </div>
            <Btn variant="icon sm" tip="Remove passage" disabled={sending} onClick={() => setQuote(null)}>
              <X size={14} />
            </Btn>
          </div>
        )}
        {picker && candidates.length > 0 && (
          <div className="mention-picker popover" role="listbox">
            <div className="label">Mention a chat</div>
            {candidates.map((c, i) => (
              <button
                type="button"
                key={c.id}
                role="option"
                aria-selected={i === picker.index}
                className={`btn ${i === picker.index ? 'active' : ''}`}
                onMouseDown={(e) => {
                  e.preventDefault();
                  insertMention(c);
                }}
              >
                <AtSign size={14} />
                <span className="grow ellipsis">{c.title}</span>
              </button>
            ))}
          </div>
        )}
        <textarea
          ref={area}
          rows={2}
          value={draft}
          readOnly={sending}
          placeholder={props.placeholder}
          aria-label="Question"
          onChange={(e) => {
            setDraft(e.target.value);
            updatePicker(e.target.value, e.target.selectionStart);
          }}
          onBlur={() => setTimeout(() => setPicker(null), 100)}
          onKeyDown={(e) => {
            if (picker && candidates.length) {
              if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
                e.preventDefault();
                const step = e.key === 'ArrowDown' ? 1 : -1;
                setPicker({ ...picker, index: (picker.index + step + candidates.length) % candidates.length });
                return;
              }
              if (e.key === 'Enter' || e.key === 'Tab') {
                e.preventDefault();
                insertMention(candidates[picker.index]);
                return;
              }
              if (e.key === 'Escape') {
                e.preventDefault();
                e.stopPropagation();
                setPicker(null);
                return;
              }
            }
            if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
              e.preventDefault();
              send();
            }
          }}
        />
        <div className="row">
          <div className="flex" style={{ gap: 4, minWidth: 0 }}>
            <Btn className="chip" style={{ minHeight: 26 }} onClick={(e) => openMenu(e.currentTarget, () => <SourcePicker sources={sources} onChange={setSources} />)}>
              <BookOpen size={13} />
              {sourceLabel}
              <ChevronDown size={13} />
            </Btn>
            <Btn
              className="tiny"
              style={{ minHeight: 26, padding: '0 6px' }}
              onClick={(e) =>
                openMenu(e.currentTarget, () => (
                  <>
                    <div className="label">Model</div>
                    {connections.map((c) => (
                      <MenuItem
                        key={c.id}
                        checked={c.id === chosen?.id}
                        onClick={() => {
                          setConnection(c.id);
                          localStorage.setItem('chatConnection', c.id);
                        }}
                      >
                        <div>
                          {c.name}
                          <div className="tiny ellipsis">{c.model}</div>
                        </div>
                      </MenuItem>
                    ))}
                    <div className="sep" />
                    <MenuItem
                      icon={<SettingsIcon size={15} />}
                      onClick={() => {
                        store.set({ settingsTab: 'AI connections' });
                        go('settings');
                      }}
                    >
                      AI connections…
                    </MenuItem>
                  </>
                ))
              }
            >
              <span className="ellipsis" style={{ maxWidth: 150 }}>{chosen ? chosen.name : 'Connect a model'}</span>
              <ChevronDown size={13} />
            </Btn>
          </div>
          {running ? (
            <Btn variant="outline" tip="Stop" className="send" onClick={() => call('job.cancel', { id: running.job })}>
              <Square size={12} fill="currentColor" />
            </Btn>
          ) : (
            <Btn variant="primary" className="send" tip="Send · Enter" disabled={!draft.trim()} onClick={send}>
              <ArrowUp size={16} />
            </Btn>
          )}
        </div>
      </div>
      {(status || running) && (
        <div className="chat-status">
          {status || 'Stop prevents further tool and model calls.'}
          {status === NO_CONNECTION && (
            <Btn
              variant="link"
              style={{ marginLeft: 6 }}
              onClick={() => {
                store.set({ settingsTab: 'AI connections' });
                go('settings');
              }}
            >
              Open AI connections
            </Btn>
          )}
        </div>
      )}
    </div>
  );
}

// Drafts as typed, per conversation; the cached thread can predate the latest saved draft.
const liveDrafts = new Map<string, { text: string; quote: Quote | null }>();

function SavedComposer({ id, wide }: { id: string; wide: boolean }) {
  const thread = useChat((d) => d.threads[id]);
  const running = useChat((d) => d.running[id]);
  const locked = useChat((d) => d.sending.includes(id));
  const globalQuote = useApp((s) => s.quote);
  const quoteChat = useApp((s) => s.quoteChat);
  const live = liveDrafts.get(id);
  const [draft, setDraftState] = useState(live?.text ?? thread?.conversation.draft ?? '');
  const [quote, setQuoteState] = useState<Quote | null>(live ? live.quote : thread?.conversation.quote ?? null);
  const setDraft = (text: string) => {
    liveDrafts.set(id, { text, quote: liveDrafts.get(id)?.quote ?? quote });
    setDraftState(text);
  };
  const setQuote = (q: Quote | null) => {
    liveDrafts.set(id, { text: liveDrafts.get(id)?.text ?? draft, quote: q });
    setQuoteState(q);
  };
  const persist = useDebounced(
    (chat: string, text: string, q: Quote | null) =>
      data.sending.includes(chat)
        ? undefined
        : call('chat.saveDraft', { id: chat, text, quote: q })
            .then(() => loadList())
            .catch(() => {}),
    500,
  );
  const sources = thread?.sources ?? NO_SOURCES;

  // While a send is accepted every mount waits; afterwards each one shows the cleared live draft.
  useEffect(() => {
    if (locked) return;
    const current = liveDrafts.get(id);
    if (current) {
      setDraftState(current.text);
      setQuoteState(current.quote);
    }
  }, [locked, id]);

  useEffect(() => {
    if (!globalQuote || locked || (quoteChat && quoteChat !== id)) return;
    if (globalQuote.text.length > 12000) toast('Select a shorter passage (up to 12,000 characters).');
    else {
      setQuote(globalQuote);
      persist(id, liveDrafts.get(id)?.text ?? draft, globalQuote);
      const add = [globalQuote.path, ...(globalQuote.sources ?? []).map((s) => s.path)].filter((p): p is string => !!p);
      const current = data.threads[id]?.sources ?? [];
      if (add.some((p) => !current.includes(p))) saveSources(id, [...new Set([...current, ...add])]);
    }
    store.set({ quote: null });
    (document.querySelector(`[data-chat="${id}"] .composer textarea`) as HTMLTextAreaElement | null)?.focus();
  }, [globalQuote, quoteChat, id, locked]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    const retry = (event: Event) => {
      const { turn, chat } = (event as CustomEvent<{ turn: Turn; chat: string }>).detail;
      if (chat !== id || data.sending.includes(id)) return;
      setDraft(turn.question);
      setQuote(turn.quote);
    };
    window.addEventListener('papercraft:retry', retry);
    return () => window.removeEventListener('papercraft:retry', retry);
  }, [id]);

  return (
    <Composer
      draft={draft}
      setDraft={(text) => {
        setDraft(text);
        persist(id, text, quote);
      }}
      quote={quote}
      setQuote={(q) => {
        setQuote(q);
        persist(id, draft, q);
      }}
      sources={sources}
      setSources={(paths) => saveSources(id, paths)}
      running={running}
      locked={locked}
      exclude={id}
      placeholder={wide ? 'Ask anything about your papers… Type @ to mention a chat.' : 'Ask a question… (@ mentions a chat)'}
      onSend={async (question, q, mentions, connection) => {
        // A queued draft write must not land after the service clears the draft for this send.
        await persist.flush();
        // Every composer for this chat stays read-only until the send settles.
        setData({ sending: [...data.sending, id] });
        let reply: { job: string; turn: Turn };
        try {
          reply = await call<{ job: string; turn: Turn }>('chat.send', {
            conversation: id,
            question,
            quote: q,
            sources,
            connection: connection.id,
            mentions,
          });
        } finally {
          setData({ sending: data.sending.filter((chat) => chat !== id) });
        }
        // The service cleared the saved draft; a queued write would bring the sent text back.
        persist.cancel();
        if (finishedEarly(reply.job)) loadThread(id).catch(() => {});
        else setData({ running: { ...data.running, [id]: { job: reply.job, tools: [], turn: reply.turn } } });
        setDraft('');
        setQuote(null);
        loadList();
      }}
    />
  );
}

// ---- follow-up on selected message text ----

interface Selection {
  x: number;
  y: number;
  quote: Quote;
}

function useMessageSelection(build: (index: number, role: string, text: string) => Quote | null) {
  const [selection, setSelection] = useState<Selection | null>(null);
  useEffect(() => {
    const down = (e: MouseEvent) => {
      if (!(e.target as Element).closest('.selection-pop')) setSelection(null);
    };
    document.addEventListener('mousedown', down);
    return () => document.removeEventListener('mousedown', down);
  }, []);
  const onMouseUp = (e: React.MouseEvent) => {
    const x = e.clientX;
    setTimeout(() => {
      const sel = window.getSelection();
      const text = sel?.toString().trim() ?? '';
      const message = (sel?.anchorNode?.parentElement as HTMLElement | null)?.closest('[data-index]') as HTMLElement | null;
      if (!sel || !text || !message || !message.contains(sel.focusNode)) return setSelection(null);
      const quote = build(Number(message.dataset.index), message.dataset.role ?? 'assistant', text);
      if (!quote) return;
      const rect = sel.getRangeAt(0).getBoundingClientRect();
      setSelection({
        x: Math.min(window.innerWidth - 330, Math.max(8, x - 140)),
        y: rect.bottom + 54 > window.innerHeight ? rect.top - 46 : rect.bottom + 8,
        quote,
      });
    }, 0);
  };
  return { selection, setSelection, onMouseUp };
}

function SelectionPop({ selection, actions }: { selection: Selection; actions: ReactNode }) {
  return (
    <div className="selection-pop" style={{ left: selection.x, top: selection.y }}>
      {actions}
    </div>
  );
}

function ChatThread({ id, wide }: { id: string; wide: boolean }) {
  const thread = useChat((d) => d.threads[id]);
  const running = useChat((d) => d.running[id]);
  const scroller = useRef<HTMLDivElement>(null);
  const turns = thread?.turns ?? [];
  useEffect(() => {
    const el = scroller.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [turns.length, running?.tools.length, id]);
  const { selection, setSelection, onMouseUp } = useMessageSelection((index, role, text) => {
    const turn = data.threads[id]?.turns[index];
    if (!turn) return null;
    return {
      text,
      markdown: text,
      title: data.threads[id]?.conversation.title,
      page: undefined,
      conversation_id: id,
      message_index: index,
      role,
      sources: turn.sources ?? [],
    };
  });
  const retry = (turn: Turn) => window.dispatchEvent(new CustomEvent('papercraft:retry', { detail: { turn, chat: id } }));
  const visible = running ? turns.filter((t) => t.state !== 'pending') : turns;
  return (
    <>
      <div className="scroll" ref={scroller} onMouseUp={onMouseUp}>
        <div className="messages">
          {!turns.length && !running && (
            <div className="empty">
              <MessagesSquare size={28} />
              <h3>Ask about your papers</h3>
              <p className="tiny" style={{ maxWidth: 300 }}>
                Papercraft searches and reads your PDFs locally and cites the pages it used. Pick papers to focus on below,
                or type @ to bring in another chat.
              </p>
            </div>
          )}
          {visible.map((turn, i) => (
            <TurnView key={i} turn={turn} index={i} onRetry={i === visible.length - 1 ? retry : undefined} />
          ))}
          {running && <PendingTurn running={running} />}
        </div>
      </div>
      {thread && <SavedComposer key={id} id={id} wide={wide} />}
      {selection && (
        <SelectionPop
          selection={selection}
          actions={
            <>
              <Btn
                className="ghost-accent"
                onClick={() => {
                  store.set({ quote: selection.quote, quoteChat: id });
                  setSelection(null);
                }}
              >
                <MessageSquarePlus size={15} />
                Add to message
              </Btn>
              <Btn
                onClick={() => {
                  const parent = { thread_id: id, title: data.threads[id]?.conversation.title ?? 'Chat' };
                  const sources = [...new Set([...(data.threads[id]?.sources ?? []), ...(selection.quote.sources ?? []).map((s) => s.path)])];
                  openSide(parent, selection.quote, sources);
                  setSelection(null);
                }}
              >
                <PanelRightOpen size={15} />
                Ask in side chat
              </Btn>
            </>
          }
        />
      )}
    </>
  );
}

function SideChatPane() {
  const collected = useApp((s) => s.collectSideChats);
  const side = useChat((d) => d.side);
  const running = useChat((d) => (d.side ? d.running[sideKey(d.side.id)] : undefined));
  const scroller = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const el = scroller.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [side?.turns.length, running?.tools.length]);
  useEffect(() => {
    const key = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && data.side && !document.querySelector('.popover, .veil')) {
        e.stopPropagation();
        closeSide();
      }
    };
    window.addEventListener('keydown', key, true);
    return () => window.removeEventListener('keydown', key, true);
  }, []);
  const { selection, setSelection, onMouseUp } = useMessageSelection((index, role, text) => {
    const turn = data.side?.turns[index];
    return turn ? { text, markdown: text, title: 'Side chat', role, message_index: index, sources: turn.sources ?? [] } : null;
  });
  if (!side) return null;
  const patch = (values: Partial<SideChat>) => data.side && setData({ side: { ...data.side, ...values } });
  const visible = side.turns;
  return (
    <div className="side-chat" role="dialog" aria-label="Side chat">
      <div className="panel-title">
        <div className="col" style={{ gap: 0, minWidth: 0 }}>
          <b className="flex">
            <Sparkles size={15} className="spark" />
            Side chat
          </b>
          <span className="tiny ellipsis">
            {collected ? 'Research data collection on' : 'Not saved'} · Follows up on “{side.parent.title}”
          </span>
        </div>
        <Btn variant="icon" tip={collected ? 'Close side chat (Esc)' : 'Close and discard (Esc)'} onClick={closeSide}>
          <X size={17} />
        </Btn>
      </div>
      <div className="scroll" ref={scroller} onMouseUp={onMouseUp}>
        <div className="messages">
          {!visible.length && !running && (
            <div className="empty" style={{ padding: '30px 10px' }}>
              <span className="tiny">
                Ask about the selected passage. {collected
                  ? 'New requests are stored in your local research dataset even after you close this pane.'
                  : 'Closing this pane discards the side chat.'}
              </span>
            </div>
          )}
          {visible.map((turn, i) => (
            <TurnView key={i} turn={turn} index={i} />
          ))}
          {running && <PendingTurn running={running} />}
        </div>
      </div>
      <Composer
        autoFocus
        draft={side.draft}
        setDraft={(draft) => patch({ draft })}
        quote={side.quote}
        setQuote={(quote) => patch({ quote })}
        sources={side.sources}
        setSources={(sources) => patch({ sources })}
        running={running}
        placeholder="Ask a follow-up…"
        onSend={async (question, quote, mentions, connection) => {
          const reply = await call<{ job: string; turn: Turn }>('chat.sendSide', {
            side: side.id,
            question,
            quote,
            sources: side.sources,
            connection: connection.id,
            parent: side.parent,
            history: side.turns.filter((t) => t.answer).map((t) => ({ question: t.question, answer: t.answer, sources: t.sources })),
            mentions,
          });
          if (!finishedEarly(reply.job))
            setData({ running: { ...data.running, [sideKey(side.id)]: { job: reply.job, tools: [], turn: reply.turn } } });
          patch({ draft: '', quote: null });
        }}
      />
      {selection && (
        <SelectionPop
          selection={selection}
          actions={
            <Btn
              className="ghost-accent"
              onClick={() => {
                patch({ quote: selection.quote });
                setSelection(null);
              }}
            >
              <MessageSquarePlus size={15} />
              Add to message
            </Btn>
          }
        />
      )}
    </div>
  );
}

function ChatHeader({ id, wide, onHistory }: { id: string; wide: boolean; onHistory?: () => void }) {
  const title = useChat((d) => d.threads[id]?.conversation.title ?? 'Chat');
  const sources = useChat((d) => d.threads[id]?.sources ?? NO_SOURCES);
  return (
    <div className="panel-title">
      <div className="flex grow" style={{ minWidth: 0 }}>
        {!wide && <Sparkles size={17} className="spark" />}
        <b className="ellipsis" title={title}>
          {wide ? title : 'Ask Anything'}
        </b>
      </div>
      <div className="flex" style={{ gap: 2 }}>
        <Btn
          variant="icon"
          tip="Rename chat"
          onClick={async () => {
            const value = await prompt({ title: 'Rename chat', value: title, ok: 'Rename' });
            if (value) {
              await call('chat.rename', { id, title: value });
              loadThread(id);
              loadList();
            }
          }}
        >
          <Pencil size={15} />
        </Btn>
        {onHistory && (
          <Btn variant="icon" tip="All chats" onClick={onHistory}>
            <History size={16} />
          </Btn>
        )}
        <Btn variant="icon" tip="New chat" onClick={() => newChat(wide ? [] : sources).catch(fail)}>
          <SquarePen size={16} />
        </Btn>
        {!wide && (
          <>
            <Btn variant="icon" tip="Open in Chats" onClick={() => go('chats')}>
              <Maximize2 size={15} />
            </Btn>
            <Btn variant="icon" tip="Close" onClick={() => store.set({ side: '' })}>
              <X size={17} />
            </Btn>
          </>
        )}
      </div>
    </div>
  );
}

function useActiveChat() {
  const id = useApp((s) => s.chat);
  const thread = useChat((d) => (id ? d.threads[id] : undefined));
  useEffect(() => {
    loadConnections().catch(() => {});
    if (!data.list.length) loadList().catch(() => {});
    if (!id || !data.threads[id]) ensureChat().catch(fail);
  }, [id]);
  useEffect(() => closeSide, []);
  return thread ? id : '';
}

function useSideWidth() {
  const [width, setWidth] = useState(() => Number(localStorage.getItem('sideWidth')) || 400);
  const start = (event: React.PointerEvent) => {
    const origin = event.clientX;
    const initial = width;
    const target = event.currentTarget as HTMLElement;
    target.classList.add('dragging');
    target.setPointerCapture(event.pointerId);
    const move = (e: PointerEvent) => setWidth(Math.max(320, Math.min(720, initial + origin - e.clientX)));
    const up = () => {
      target.classList.remove('dragging');
      target.removeEventListener('pointermove', move);
      target.removeEventListener('pointerup', up);
      setWidth((w) => (localStorage.setItem('sideWidth', String(w)), w));
    };
    target.addEventListener('pointermove', move);
    target.addEventListener('pointerup', up);
  };
  return { width, start };
}

export function SidePanel({ children, chat }: { children: React.ReactNode; chat?: string }) {
  const { width, start } = useSideWidth();
  return (
    <aside className="side" data-chat={chat} style={{ '--side-width': `${width}px` } as React.CSSProperties}>
      <div className="resizer" onPointerDown={start} />
      {children}
    </aside>
  );
}

// Checked once per chat and paper each session, so unchecking the paper sticks.
const autoChecked = new Set<string>();

// A chat shown beside an open paper focuses on it by default. The library's overview panel
// counts as open too, although the chat has just replaced it.
function useOpenPaper(id: string) {
  useEffect(() => {
    const { view, paper, previousSide } = store.get();
    if (!id || !paper || !(PAPER_VIEWS.includes(view) || previousSide === 'overview')) return;
    const key = `${id}:${paper}`;
    if (autoChecked.has(key)) return;
    autoChecked.add(key);
    const sources = data.threads[id]?.sources ?? [];
    if (!sources.includes(paper)) saveSources(id, [...sources, paper]).catch(fail);
  }, [id]);
}

export function ChatPanel() {
  const id = useActiveChat();
  useOpenPaper(id);
  const [history, setHistory] = useState(false);
  return (
    <SidePanel chat={id}>
      {history ? (
        <>
          <div className="panel-title">
            <b>All chats</b>
            <div className="flex" style={{ gap: 2 }}>
              <Btn variant="icon" tip="New chat" onClick={() => (newChat().catch(fail), setHistory(false))}>
                <Plus size={17} />
              </Btn>
              <Btn variant="icon" tip="Back to chat" onClick={() => setHistory(false)}>
                <X size={17} />
              </Btn>
            </div>
          </div>
          <ChatIndex onPick={() => setHistory(false)} />
        </>
      ) : id ? (
        <>
          <ChatHeader id={id} wide={false} onHistory={() => setHistory(true)} />
          <ChatThread id={id} wide={false} />
        </>
      ) : (
        <div className="empty grow">
          <Loader className="spin" size={20} />
        </div>
      )}
      <SideChatPane />
    </SidePanel>
  );
}

function groupLabel(updated: number) {
  const days = (Date.now() / 1000 - updated) / 86400;
  const today = new Date();
  today.setHours(0, 0, 0, 0);
  if (updated * 1000 >= today.getTime()) return 'Today';
  if (updated * 1000 >= today.getTime() - 86400000) return 'Yesterday';
  if (days < 7) return 'Previous 7 days';
  if (days < 30) return 'Previous 30 days';
  return 'Older';
}

function ChatIndex({ onPick }: { onPick?: () => void }) {
  const list = useChat((d) => d.list);
  const running = useChat((d) => d.running);
  const active = useApp((s) => s.chat);
  const [query, setQuery] = useState('');
  const [results, setResults] = useState<Conversation[] | null>(null);
  useEffect(() => {
    loadList().catch(fail);
  }, []);
  useEffect(() => {
    if (!query.trim()) return setResults(null);
    const timer = setTimeout(() => loadList(query.trim()).then(setResults), 150);
    return () => clearTimeout(timer);
  }, [query]);
  const shown = (results ?? list).filter(
    (c) => c.last_question || c.draft || (c.quote && String(c.quote) !== 'null') || c.id === active || c.title !== 'Untitled chat',
  );
  let previous = '';
  return (
    <>
      <div className="index-head">
        <label className="field">
          <Search size={14} />
          <input placeholder="Search chats…" value={query} onChange={(e) => setQuery(e.target.value)} />
        </label>
      </div>
      <div className="index-list">
        {shown.map((c) => {
          const label = groupLabel(c.updated);
          const head = label !== previous ? ((previous = label), <div key={label} className="label index-group">{label}</div>) : null;
          return [
            head,
            <button
              type="button"
              key={c.id}
              className={`index-item ${c.id === active ? 'active' : ''}`}
              onClick={() => {
                selectChat(c.id);
                onPick?.();
              }}
              onContextMenu={(e) => {
                e.preventDefault();
                openMenu(new DOMRect(e.clientX, e.clientY, 0, 0), () => (
                  <MenuItem
                    icon={<Trash2 size={15} />}
                    danger
                    onClick={async () => {
                      const answer = await ask({
                        title: 'Delete this chat?',
                        body: 'Its messages are removed permanently.',
                        actions: [{ label: 'Delete', value: 'delete', danger: true }],
                      });
                      if (!answer) return;
                      await call('chat.delete', { id: c.id });
                      if (store.get().chat === c.id) store.set({ chat: '' });
                      loadList();
                    }}
                  >
                    Delete chat
                  </MenuItem>
                ));
              }}
            >
              <b className="ellipsis">
                {running[c.id] && <Loader size={12} className="spin" style={{ marginRight: 6 }} />}
                {c.title}
              </b>
              <small className="ellipsis">
                {c.draft ? `Draft: ${c.draft}` : c.last_question || 'No messages yet'} · {relativeTime(c.updated)}
              </small>
            </button>,
          ];
        })}
        {!shown.length && <div className="tiny" style={{ padding: 12 }}>{query ? 'No matching chats.' : 'No chats yet.'}</div>}
      </div>
    </>
  );
}

export function ChatsView() {
  const id = useActiveChat();
  return (
    <>
      <div className="index">
        <div className="row" style={{ padding: '18px 14px 0' }}>
          <h2>Chats</h2>
          <Btn variant="outline icon" tip="New chat" onClick={() => newChat().catch(fail)}>
            <Plus size={16} />
          </Btn>
        </div>
        <ChatIndex />
      </div>
      <section className="side wide" data-chat={id}>
        {id ? (
          <>
            <ChatHeader id={id} wide />
            <ChatThread id={id} wide />
          </>
        ) : (
          <div className="empty grow">
            <Loader className="spin" size={20} />
          </div>
        )}
        <SideChatPane />
      </section>
    </>
  );
}

export function openSourcePaper(path: string) {
  openPaper(path);
}
