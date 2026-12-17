import { useEffect, useRef, useState } from 'react';
import {
  ArrowLeft,
  ArrowRight,
  Copy,
  ExternalLink,
  FileText,
  Link2,
  Loader,
  MessageSquarePlus,
  PanelRightOpen,
  RotateCcw,
  RotateCw,
  Sparkles,
} from 'lucide-react';
import { bridge, call, isCancelled, start } from './api';
import { addToChat, fail, openPaper, toast } from './actions';
import { askInSideChat } from './Chat';
import { store, useApp } from './store';
import type { Paper, Quote } from './types';
import { Btn, closeMenu, MenuItem, openMenu, prompt, useDebounced } from './ui';

const ORIGIN = 'https://www.alphaxiv.org';
const POP_HEIGHT = 48;

function isAlphaxivHost(url: string) {
  try {
    const { protocol, hostname } = new URL(url);
    return protocol === 'https:' && (hostname === 'alphaxiv.org' || hostname.endsWith('.alphaxiv.org'));
  } catch {
    return false;
  }
}

function isOwnPaperUrl(url: string, arxiv: string) {
  try {
    if (!isAlphaxivHost(url)) return false;
    const match = /^\/(?:pdf|abs|overview)\/(\d{4}\.\d{4,5}|[a-z-]+(?:\.[a-z]{2})?\/\d{7})(?:v\d+)?\/?$/i.exec(
      new URL(url).pathname,
    );
    return Boolean(match && match[1].toLowerCase() === arxiv.toLowerCase());
  } catch {
    return false;
  }
}

function isAuthUrl(url: string) {
  try {
    return (
      isAlphaxivHost(url) &&
      /^\/(?:signin|signup|login|logout|auth|oauth|sso|callback|api\/auth)(?:\/|$)/i.test(new URL(url).pathname)
    );
  } catch {
    return false;
  }
}

interface Webview extends HTMLElement {
  canGoBack(): boolean;
  canGoForward(): boolean;
  goBack(): void;
  goForward(): void;
  reload(): void;
  getURL(): string;
  send(channel: string, ...args: unknown[]): Promise<void>;
}

interface GuestSelection {
  kind: 'select' | 'menu' | 'move';
  text: string;
  page: number;
  rect: { left: number; top: number; right: number; bottom: number };
  x: number;
  y: number;
}

interface ArxivLookup {
  id: string;
  manual: boolean;
}

type Lookup =
  | { state: 'finding' }
  | { state: 'found'; id: string; manual: boolean }
  | { state: 'missing' }
  | { state: 'error'; message: string };

async function linkArxiv(path: string, current = '', manual = false): Promise<string | null> {
  const value = await prompt({
    title: 'Open this paper in alphaXiv',
    label: manual ? 'arXiv ID or link (leave blank to auto-detect)' : 'arXiv ID or link',
    placeholder: 'e.g. 1706.03762 or https://arxiv.org/abs/1706.03762',
    value: current,
    ok: 'Open in alphaXiv',
    validate: manual ? () => '' : undefined,
  });
  if (value === undefined) return null;
  try {
    return await call<string>('paper.linkArxiv', { path, value });
  } catch (error) {
    fail(error);
    return null;
  }
}

function showInPdf(path: string, page: number) {
  openPaper(path, 'reader');
  if (page) store.set({ jump: { path, page, nonce: Date.now() } });
}

function passageActions(quote: Quote, done: () => void) {
  return {
    chat: () => (addToChat(quote), done()),
    side: () => (askInSideChat(quote), done()),
    explain: () => (askInSideChat(quote, 'Explain this passage in the context of this paper.'), done()),
    copy: () => (navigator.clipboard.writeText(quote.text), toast('Copied'), done()),
  };
}

function Guest({
  paper,
  arxiv,
  manual,
  active,
  relink,
  clearLink,
}: {
  paper: Paper;
  arxiv: string;
  manual: boolean;
  active: boolean;
  relink: () => void;
  clearLink: () => void;
}) {
  const ref = useRef<Webview>(null);
  const [src] = useState(`${ORIGIN}/pdf/${arxiv}`);
  const [loading, setLoading] = useState(true);
  const [covered, setCovered] = useState(true);
  const [failed, setFailed] = useState('');
  const [nav, setNav] = useState({ back: false, forward: false });
  const [page, setPage] = useState(0);
  const [selection, setSelection] = useState<{ x: number; y: number; quote: Quote } | null>(null);
  const jump = useApp((s) => s.jump);
  const ready = useRef(false);
  const gotoToken = useRef(1);
  const pending = useRef<{ page: number; explicit: boolean; token: number }>({
    page: paper.page > 0 ? paper.page + 1 : 0,
    explicit: false,
    token: 1,
  });
  const paperRef = useRef(paper);
  paperRef.current = paper;
  const activeRef = useRef(active);
  activeRef.current = active;
  const pageRef = useRef(page);
  pageRef.current = page;

  const remember = useDebounced((target: string, number: number) => {
    call('library.setPage', { path: target, page: number - 1 }).catch(() => {});
  }, 600);

  const goto = (number: number, explicit = false) => {
    const token = ++gotoToken.current;
    pending.current = { page: number, explicit, token };
    if (ready.current) ref.current?.send('goto', { page: number, token }).catch(() => {});
  };

  useEffect(() => {
    if (!active) {
      setSelection(null);
      return;
    }
    if (failed) {
      store.set({ readerPage: 0 });
      return;
    }
    const shared = paperRef.current.page + 1;
    const onPdf = !ready.current || /\/pdf\//i.test(ref.current?.getURL() || '');
    if (!pending.current.explicit && onPdf && shared > 0 && shared !== pageRef.current) {
      goto(shared, false);
      store.set({ readerPage: pageRef.current > 0 ? shared : 0 });
    } else {
      store.set({ readerPage: pageRef.current });
    }
  }, [active, failed]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    const view = ref.current!;
    const update = () => setNav({ back: view.canGoBack(), forward: view.canGoForward() });
    const started = () => {
      setLoading(true);
      setFailed('');
    };
    const navigating = (e: Event) => {
      const { isMainFrame, isInPlace } = e as Event & { isMainFrame: boolean; isInPlace: boolean };
      if (!isMainFrame || isInPlace) return;
      ready.current = false;
      setPage(0);
      setSelection(null);
      if (activeRef.current) store.set({ readerPage: 0 });
    };
    const inPage = () => {
      update();
      const currentUrl = view.getURL();
      if (isAlphaxivHost(currentUrl) && !isOwnPaperUrl(currentUrl, arxiv) && !isAuthUrl(currentUrl)) {
        bridge.openExternal(currentUrl);
        if (view.canGoBack()) view.goBack();
      }
    };
    const stopped = () => {
      setLoading(false);
      update();
    };
    const domReady = () => {
      ready.current = true;
      setCovered(false);
      update();
      if (pending.current.page) {
        view.send('goto', { page: pending.current.page, token: pending.current.token }).catch(() => {});
      }
    };
    const loadFailed = (e: Event) => {
      const { errorCode, errorDescription, isMainFrame } = e as Event & { errorCode: number; errorDescription: string; isMainFrame: boolean };
      // -3 is a navigation replaced by another one.
      if (!isMainFrame || errorCode === -3) return;
      setFailed(errorDescription || 'alphaXiv could not be reached.');
      setLoading(false);
      setCovered(false);
      if (activeRef.current) {
        store.set({ readerPage: 0 });
        if (pending.current.explicit && paperRef.current.status !== 'missing') {
          const target = pending.current.page;
          pending.current = { page: 0, explicit: false, token: pending.current.token };
          showInPdf(paperRef.current.path, target);
        }
      }
    };
    const message = (e: Event) => {
      const { channel, args } = e as Event & { channel: string; args: any[] };
      const data = args[0];
      const current = paperRef.current;
      if (channel === 'open-external') {
        if (typeof data === 'string' && /^https?:\/\//.test(data)) bridge.openExternal(data);
        return;
      }
      if (channel === 'pointer') {
        closeMenu();
        setSelection(null);
      } else if (channel === 'page') {
        if (!isOwnPaperUrl(view.getURL(), arxiv)) return;
        setPage(data);
        if (!activeRef.current) return;
        store.set((s) => ({
          readerPage: data,
          ...(data > 0
            ? {
                papers: s.papers.map((p) => (p.path === current.path && p.page !== data - 1 ? { ...p, page: data - 1 } : p)),
              }
            : {}),
        }));
        if (data > 0) remember(current.path, data);
      } else if (channel === 'goto') {
        if (data.token !== pending.current.token) return;
        const wasExplicit = pending.current.explicit;
        pending.current = { page: 0, explicit: false, token: data.token };
        if (!data.ok && wasExplicit && activeRef.current) {
          toast('That page isn’t open in alphaXiv right now, so it opened in the PDF tab.');
          showInPdf(current.path, data.page);
        }
      } else if (channel === 'key') {
        if (activeRef.current) window.dispatchEvent(new KeyboardEvent('keydown', { ...data, bubbles: true }));
      } else if (channel === 'selection') {
        if (!data || !activeRef.current || !isOwnPaperUrl(view.getURL(), arxiv)) return setSelection(null);
        const found = data as GuestSelection;
        const box = view.getBoundingClientRect();
        const quote: Quote = {
          text: found.text,
          page: found.page || undefined,
          title: current.title,
          path: current.path,
        };
        if (found.kind === 'menu') {
          setSelection(null);
          return passageMenu(new DOMRect(box.left + found.x, box.top + found.y, 0, 0), quote);
        }
        const top = box.top + found.rect.top;
        const bottom = box.top + found.rect.bottom;
        if (bottom < box.top || top > box.bottom) return setSelection(null);
        const y = top - POP_HEIGHT >= box.top + 4 ? top - POP_HEIGHT : Math.min(bottom + 8, box.bottom - POP_HEIGHT);
        const center = box.left + (found.rect.left + found.rect.right) / 2;
        setSelection({ x: Math.max(box.left + 8, Math.min(center - 190, box.right - 390)), y, quote });
      }
    };
    const events: [string, (e: Event) => void][] = [
      ['did-start-loading', started],
      ['did-start-navigation', navigating],
      ['did-stop-loading', stopped],
      ['did-navigate-in-page', inPage],
      ['dom-ready', domReady],
      ['did-fail-load', loadFailed],
      ['ipc-message', message],
    ];
    events.forEach(([name, handler]) => view.addEventListener(name, handler));
    return () => events.forEach(([name, handler]) => view.removeEventListener(name, handler));
  }, [arxiv, remember]);

  useEffect(() => {
    if (!active || !jump || jump.path !== paper.path) return;
    store.set({ jump: null });
    if (failed) {
      if (paper.status !== 'missing') showInPdf(paper.path, jump.page);
      return;
    }
    goto(jump.page, true);
  }, [active, failed, jump, paper.path, paper.status]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    const down = (e: MouseEvent) => {
      if (!(e.target as Element).closest('.selection-pop')) setSelection(null);
    };
    document.addEventListener('mousedown', down);
    return () => document.removeEventListener('mousedown', down);
  }, []);

  const passageMenu = (anchor: DOMRect, quote: Quote) => {
    const act = passageActions(quote, () => {});
    openMenu(anchor, () => (
      <>
        <MenuItem icon={<MessageSquarePlus size={15} />} onClick={act.chat}>
          Add to chat
        </MenuItem>
        <MenuItem icon={<PanelRightOpen size={15} />} onClick={act.side}>
          Ask in side chat
        </MenuItem>
        <MenuItem icon={<Sparkles size={15} />} onClick={act.explain}>
          Explain with AI
        </MenuItem>
        <MenuItem icon={<Copy size={15} />} onClick={act.copy}>
          Copy
        </MenuItem>
        {quote.page ? (
          <>
            <div className="sep" />
            <MenuItem icon={<FileText size={15} />} onClick={() => showInPdf(quote.path!, quote.page!)}>
              Show page {quote.page} in the PDF tab
            </MenuItem>
          </>
        ) : null}
      </>
    ));
  };

  const url = () => ref.current?.getURL() || src;
  const act = selection && passageActions(selection.quote, () => setSelection(null));
  return (
    <>
      <div className="reader-tools">
        <Btn variant="icon" tip="Back" disabled={!nav.back} onClick={() => ref.current?.goBack()}>
          <ArrowLeft size={16} />
        </Btn>
        <Btn variant="icon" tip="Forward" disabled={!nav.forward} onClick={() => ref.current?.goForward()}>
          <ArrowRight size={16} />
        </Btn>
        <Btn variant="icon" tip="Reload" onClick={() => ref.current?.reload()}>
          {loading ? <Loader size={15} className="spin" /> : <RotateCw size={15} />}
        </Btn>
        <span className="divider" />
        <Btn
          tip="arXiv paper shown in alphaXiv"
          onClick={(e) =>
            openMenu(e.currentTarget, () => (
              <>
                <MenuItem icon={<Link2 size={15} />} onClick={relink}>
                  Change arXiv paper…
                </MenuItem>
                {manual && (
                  <MenuItem icon={<RotateCcw size={15} />} onClick={clearLink}>
                    Reset to automatic
                  </MenuItem>
                )}
                <MenuItem
                  icon={<Copy size={15} />}
                  onClick={() => (navigator.clipboard.writeText(`${ORIGIN}/abs/${arxiv}`), toast('alphaXiv link copied'))}
                >
                  Copy alphaXiv link
                </MenuItem>
                <MenuItem icon={<ExternalLink size={15} />} onClick={() => bridge.openExternal(`https://arxiv.org/abs/${arxiv}`)}>
                  Open on arxiv.org
                </MenuItem>
              </>
            ))
          }
        >
          <span className="alphaxiv-id">arXiv {arxiv}</span>
        </Btn>
        {page > 0 && <span className="tiny">p. {page}</span>}
        <div className="grow" />
        <Btn variant="icon" tip="Open in your browser" onClick={() => bridge.openExternal(url())}>
          <ExternalLink size={15} />
        </Btn>
      </div>
      <div className="viewer-wrap alphaxiv">
        <webview ref={ref as any} src={src} partition="persist:alphaxiv" {...({ allowpopups: 'true' } as object)} />
        {covered && (
          <div className="empty alphaxiv-cover">
            <Loader className="spin" size={22} />
            <span className="tiny">Opening alphaXiv…</span>
          </div>
        )}
        {failed && (
          <div className="empty alphaxiv-cover">
            <b>alphaXiv could not be loaded</b>
            <span className="tiny">{failed}</span>
            <div className="flex">
              <Btn variant="outline" onClick={() => ref.current?.reload()}>
                <RotateCw size={14} />
                Try again
              </Btn>
              <Btn onClick={() => bridge.openExternal(url())}>
                <ExternalLink size={14} />
                Open in browser
              </Btn>
            </div>
          </div>
        )}
      </div>
      {active && selection && act && (
        <div className="selection-pop" style={{ left: selection.x, top: selection.y }}>
          <Btn className="ghost-accent" onClick={act.chat}>
            <MessageSquarePlus size={15} />
            Add to chat
          </Btn>
          <Btn tip="Ask about this passage in a temporary side chat" onClick={act.side}>
            <PanelRightOpen size={15} />
            Side chat
          </Btn>
          <Btn tip="Explain this passage with Papercraft’s AI" onClick={act.explain}>
            <Sparkles size={15} />
            Explain
          </Btn>
          <Btn variant="icon" tip="Copy" onClick={act.copy}>
            <Copy size={15} />
          </Btn>
        </div>
      )}
    </>
  );
}

export default function Alphaxiv({ active = true }: { active?: boolean }) {
  const path = useApp((s) => s.paper);
  const paper = useApp((s) => s.byPath.get(s.paper));
  const jump = useApp((s) => s.jump);
  const [lookup, setLookup] = useState<Lookup>({ state: 'finding' });
  const [verifying, setVerifying] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const prevPath = useRef(path);

  useEffect(() => {
    let activeLookup = true;
    let cancel = () => {};
    const switched = prevPath.current !== path;
    if (switched) {
      prevPath.current = path;
      setLookup({ state: 'finding' });
      setVerifying(false);
    } else {
      closeMenu();
      setVerifying(true);
    }
    start<ArxivLookup>('paper.arxiv', { path })
      .then((running) => {
        cancel = running.cancel;
        return running.done;
      })
      .then(
        (result) => {
          if (!activeLookup) return;
          setVerifying(false);
          setLookup((prev) => {
            if (result.id) {
              if (prev.state === 'found' && prev.id === result.id && prev.manual === result.manual) return prev;
              return { state: 'found', id: result.id, manual: result.manual };
            }
            return { state: 'missing' };
          });
        },
        (error) => {
          if (!activeLookup || isCancelled(error)) return;
          setVerifying(false);
          setLookup({ state: 'error', message: (error as Error).message });
        },
      );
    return () => {
      activeLookup = false;
      cancel();
    };
  }, [path, paper?.mtime, paper?.title, paper?.doi, attempt]);

  // Clear readerPage while alphaXiv has no active PDF or is re-verifying a changed file,
  // and route page links to the PDF tab if unavailable.
  useEffect(() => {
    if (!active) return;
    if (verifying) {
      closeMenu();
      store.set({ readerPage: 0 });
      return;
    }
    if (lookup.state === 'found') return;
    store.set({ readerPage: 0 });
    if (paper && jump && jump.path === paper.path && (lookup.state === 'missing' || lookup.state === 'error')) {
      store.set({ jump: null });
      if (paper.status !== 'missing') showInPdf(paper.path, jump.page);
    }
  }, [active, verifying, lookup.state, jump, paper]);

  const clearLink = async () => {
    try {
      await call<string>('paper.linkArxiv', { path, value: '' });
      toast('Reset to automatic arXiv detection');
      setLookup({ state: 'finding' });
      setAttempt((n) => n + 1);
    } catch (error) {
      fail(error);
    }
  };

  const relink = async () => {
    const current = lookup.state === 'found' ? lookup.id : '';
    const manual = lookup.state === 'found' ? lookup.manual : false;
    const id = await linkArxiv(path, current, manual);
    if (id === null) return;
    if (!id) {
      toast('Reset to automatic arXiv detection');
      setLookup({ state: 'finding' });
      setAttempt((n) => n + 1);
    } else if (id !== current || !manual) {
      setLookup({ state: 'found', id, manual: true });
    }
  };

  const style = active ? undefined : { display: 'none' };
  if (!paper) return <div className="reader" style={style} />;
  return (
    <div className="reader" style={style} aria-hidden={!active}>
      {lookup.state === 'found' ? (
        <Guest
          key={lookup.id}
          paper={paper}
          arxiv={lookup.id}
          manual={lookup.manual}
          active={active && !verifying}
          relink={relink}
          clearLink={clearLink}
        />
      ) : (
        <div className="empty grow alphaxiv-empty">
          {lookup.state === 'finding' ? (
            <>
              <Loader className="spin" size={22} />
              <span className="tiny">Finding this paper on arXiv…</span>
            </>
          ) : (
            <>
              <b>{lookup.state === 'missing' ? 'This paper isn’t on arXiv' : 'arXiv could not be checked'}</b>
              <p className="tiny" style={{ maxWidth: 420 }}>
                {lookup.state === 'missing'
                  ? 'Papercraft searched arXiv for this paper and found no match, so alphaXiv can’t open it. If you know it has an arXiv version, enter its ID or link.'
                  : lookup.message}
              </p>
              <div className="flex">
                {lookup.state === 'missing' && paper.status !== 'missing' && (
                  <Btn onClick={() => showInPdf(paper.path, 0)}>
                    <FileText size={14} />
                    Open PDF tab
                  </Btn>
                )}
                <Btn variant="outline" onClick={relink}>
                  <Link2 size={14} />
                  Enter arXiv ID…
                </Btn>
                {lookup.state === 'error' && (
                  <Btn onClick={() => (setLookup({ state: 'finding' }), setAttempt((n) => n + 1))}>
                    <RotateCw size={14} />
                    Try again
                  </Btn>
                )}
              </div>
            </>
          )}
        </div>
      )}
    </div>
  );
}
