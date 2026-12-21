import {
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  useSyncExternalStore,
  type ButtonHTMLAttributes,
  type ReactNode,
} from 'react';
import { FileText, FileWarning, X } from 'lucide-react';
import { store, useApp } from './store';
import { wantThumb } from './actions';
import type { Paper, Tag } from './types';

type BtnProps = ButtonHTMLAttributes<HTMLButtonElement> & { variant?: string; tip?: string };

export function Btn({ variant = '', tip, className = '', children, ...rest }: BtnProps) {
  return (
    <button
      type="button"
      className={`btn ${variant} ${className}`}
      title={tip}
      aria-label={rest['aria-label'] ?? (variant.includes('icon') ? tip : undefined)}
      {...rest}
    >
      {children}
    </button>
  );
}

export function Logo({ size = 28 }: { size?: number }) {
  return (
    <svg viewBox="0 0 64 64" width={size} height={size} aria-hidden="true">
      <rect width="64" height="64" rx="14" fill="#526744" />
      <path d="M15 15h13c4 0 6 3 6 6v31c-2-4-5-6-10-6h-9z" fill="#f7f5e9" />
      <path d="M49 15H36c-4 0-6 3-6 6v31c2-4 5-6 10-6h9z" fill="#dce5cf" />
      <path d="M32 22v27" fill="none" stroke="#526744" strokeWidth="2" />
      <path d="M19 23h7m-7 6h7m12-6h7m-7 6h7" fill="none" stroke="#8c9c7e" strokeWidth="2" />
    </svg>
  );
}

export function TagBadge({ tag, onClick }: { tag: Tag; onClick?: () => void }) {
  const style = { '--hue': tag.color } as React.CSSProperties;
  return onClick ? (
    <button type="button" className="badge" style={style} onClick={onClick}>
      {tag.name}
    </button>
  ) : (
    <span className="badge" style={style}>
      {tag.name}
    </span>
  );
}

const onVisible = new WeakMap<Element, () => void>();
let visibility: IntersectionObserver | null = null;

// First pages render in the service, so only ask for those that are about to scroll into view.
export function whenVisible(element: Element, callback: () => void) {
  visibility ??= new IntersectionObserver(
    (entries) => {
      for (const entry of entries) {
        if (!entry.isIntersecting) continue;
        onVisible.get(entry.target)?.();
        visibility!.unobserve(entry.target);
      }
    },
    { rootMargin: '600px 0px' },
  );
  onVisible.set(element, callback);
  visibility.observe(element);
  return () => visibility!.unobserve(element);
}

export function usePaperThumb(paper: Paper) {
  const ref = useRef<HTMLDivElement>(null);
  const name = useApp((s) => s.thumbs[paper.path]);
  useEffect(() => {
    if (name || paper.status === 'missing' || !ref.current) return;
    return whenVisible(ref.current, () => wantThumb(paper.path));
  }, [name, paper.path, paper.status]);
  return { ref, name };
}

export function Thumb({ paper }: { paper: Paper }) {
  const { ref, name } = usePaperThumb(paper);
  if (paper.status === 'missing')
    return (
      <div className="thumb missing" title="PDF needed">
        <FileWarning size={22} />
      </div>
    );
  return (
    <div className="thumb" ref={ref}>
      {name ? <img alt="" src={`pcthumb://t/${name}`} decoding="async" /> : <FileText size={22} />}
    </div>
  );
}

export const shortAuthors = (authors: string) => {
  const names = authors
    .split(/;|,| and /)
    .map((n) => n.trim())
    .filter(Boolean);
  if (!names.length) return '';
  const last = (n: string) => n.split(/\s+/).at(-1);
  return names.length > 2 ? `${last(names[0])} et al.` : names.map(last).join(' & ');
};

export function authorList(authors: string, limit = 3) {
  const names = authors
    .split(';')
    .flatMap((n) => (authors.includes(';') ? [n] : n.split(', ')))
    .map((n) => n.trim())
    .filter(Boolean);
  return names.slice(0, limit).join(', ') + (names.length > limit ? ' et al.' : '');
}

// ---- popovers ----

interface PopState {
  anchor: DOMRect;
  render: (close: () => void) => ReactNode;
  align: 'start' | 'end';
  id: number;
}

let pop: PopState | null = null;
const popSubs = new Set<() => void>();
const setPop = (value: PopState | null) => {
  pop = value;
  popSubs.forEach((s) => s());
};
let popId = 0;

export function openMenu(
  anchor: Element | DOMRect,
  render: (close: () => void) => ReactNode,
  align: 'start' | 'end' = 'start',
) {
  const rect = anchor instanceof Element ? anchor.getBoundingClientRect() : anchor;
  setPop({ anchor: rect, render, align, id: ++popId });
}

export const closeMenu = () => setPop(null);

export function PopoverHost() {
  const current = useSyncExternalStore(
    (s) => (popSubs.add(s), () => void popSubs.delete(s)),
    () => pop,
  );
  const ref = useRef<HTMLDivElement>(null);
  const [pos, setPos] = useState<{ left: number; top: number } | null>(null);
  useLayoutEffect(() => {
    const element = ref.current;
    if (!current || !element) return setPos(null);
    const place = () => {
      const box = element.getBoundingClientRect();
      const { anchor, align } = current;
      let left = align === 'end' ? anchor.right - box.width : anchor.left;
      left = Math.max(8, Math.min(left, window.innerWidth - box.width - 8));
      let top = anchor.bottom + 5;
      if (top + box.height > window.innerHeight - 8) top = Math.max(8, anchor.top - box.height - 5);
      setPos({ left, top });
    };
    place();
    const resized = new ResizeObserver(place);
    resized.observe(element);
    return () => resized.disconnect();
  }, [current]);
  useEffect(() => {
    if (!current) return;
    const down = (e: MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) closeMenu();
    };
    const key = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.stopPropagation();
        closeMenu();
      }
    };
    const timer = setTimeout(() => document.addEventListener('mousedown', down), 0);
    window.addEventListener('keydown', key, true);
    window.addEventListener('resize', closeMenu);
    return () => {
      clearTimeout(timer);
      document.removeEventListener('mousedown', down);
      window.removeEventListener('keydown', key, true);
      window.removeEventListener('resize', closeMenu);
    };
  }, [current]);
  if (!current) return null;
  return (
    <div
      ref={ref}
      key={current.id}
      className="popover"
      role="menu"
      style={pos ? { left: pos.left, top: pos.top } : { left: -9999, top: -9999 }}
    >
      {current.render(closeMenu)}
    </div>
  );
}

export function MenuItem({
  icon,
  children,
  onClick,
  checked,
  danger,
  disabled,
}: {
  icon?: ReactNode;
  children: ReactNode;
  onClick: () => void;
  checked?: boolean;
  danger?: boolean;
  disabled?: boolean;
}) {
  return (
    <button
      type="button"
      role="menuitem"
      className={`btn ${danger ? 'danger' : ''}`}
      disabled={disabled}
      onClick={() => {
        closeMenu();
        onClick();
      }}
    >
      {icon}
      <span className="grow">{children}</span>
      {checked && <span className="menu-check">✓</span>}
    </button>
  );
}

// ---- modal dialogs ----

interface ModalState {
  id: number;
  render: (close: (value?: unknown) => void) => ReactNode;
  resolve: (value: unknown) => void;
  large?: boolean;
  size?: 'full';
}

let modals: ModalState[] = [];
const modalSubs = new Set<() => void>();
const setModals = (value: ModalState[]) => {
  modals = value;
  modalSubs.forEach((s) => s());
};
let modalId = 0;

export function showModal<T = unknown>(
  render: (close: (value?: T) => void) => ReactNode,
  options: { large?: boolean; size?: 'full' } = {},
): Promise<T | undefined> {
  closeMenu();
  return new Promise((resolve) => {
    const id = ++modalId;
    setModals([...modals, { id, render: render as ModalState['render'], resolve: resolve as never, ...options }]);
  });
}

function closeModal(id: number, value?: unknown) {
  const match = modals.find((m) => m.id === id);
  setModals(modals.filter((m) => m.id !== id));
  match?.resolve(value);
}

export function ModalHost() {
  const current = useSyncExternalStore(
    (s) => (modalSubs.add(s), () => void modalSubs.delete(s)),
    () => modals,
  );
  useEffect(() => {
    if (!current.length) return;
    const key = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.stopPropagation();
        e.preventDefault();
        closeModal(current.at(-1)!.id);
      }
    };
    window.addEventListener('keydown', key, true);
    return () => window.removeEventListener('keydown', key, true);
  }, [current]);
  return (
    <>
      {current.map((m) => (
        <div key={m.id} className="veil" onMouseDown={(e) => e.target === e.currentTarget && closeModal(m.id)}>
          <div className={`modal ${m.large ? 'large' : ''} ${m.size ?? ''}`} role="dialog" aria-modal="true">
            {m.render((value) => closeModal(m.id, value))}
          </div>
        </div>
      ))}
    </>
  );
}

export function ModalHead({ title, close, children }: { title: ReactNode; close: () => void; children?: ReactNode }) {
  return (
    <div className="row">
      <h2>{title}</h2>
      <div className="flex">
        {children}
        <Btn variant="icon" tip="Close" onClick={close}>
          <X size={18} />
        </Btn>
      </div>
    </div>
  );
}

export function ask(options: {
  title: string;
  body?: ReactNode;
  actions: { label: string; value: string; primary?: boolean; danger?: boolean }[];
}) {
  return showModal<string>((close) => (
    <>
      <h2>{options.title}</h2>
      {options.body && <div className="sub">{options.body}</div>}
      <div className="flex" style={{ justifyContent: 'flex-end', marginTop: 6 }}>
        <Btn variant="outline" onClick={() => close()}>
          Cancel
        </Btn>
        {options.actions.map((a, i) => (
          <Btn
            key={a.value}
            autoFocus={i === options.actions.length - 1}
            variant={a.primary ? 'primary' : a.danger ? 'outline danger' : 'outline'}
            onClick={() => close(a.value)}
          >
            {a.label}
          </Btn>
        ))}
      </div>
    </>
  ));
}

function PromptBody({
  close,
  title,
  label,
  value = '',
  placeholder,
  ok = 'Save',
  validate,
  extra,
}: {
  close: (value?: string) => void;
  title: string;
  label?: string;
  value?: string;
  placeholder?: string;
  ok?: string;
  validate?: (value: string) => string;
  extra?: ReactNode;
}) {
  const [text, setText] = useState(value);
  const [error, setError] = useState('');
  const submit = () => {
    const problem = validate?.(text.trim()) ?? (text.trim() ? '' : 'Enter a value.');
    if (problem) return setError(problem);
    close(text.trim());
  };
  return (
    <form
      className="col"
      onSubmit={(e) => {
        e.preventDefault();
        submit();
      }}
    >
      <h2>{title}</h2>
      <label className="stack">
        {label}
        <div className="field">
          <input autoFocus value={text} placeholder={placeholder} onChange={(e) => setText(e.target.value)} />
        </div>
      </label>
      {extra}
      {error && <div className="tiny warning">{error}</div>}
      <div className="flex" style={{ justifyContent: 'flex-end' }}>
        <Btn variant="outline" onClick={() => close()}>
          Cancel
        </Btn>
        <button type="submit" className="btn primary">
          {ok}
        </button>
      </div>
    </form>
  );
}

export function prompt(options: Omit<Parameters<typeof PromptBody>[0], 'close'>) {
  return showModal<string>((close) => <PromptBody close={close} {...options} />);
}

export function Toasts() {
  const toasts = useApp((s) => s.toasts);
  return (
    <div className="toasts" role="status">
      {toasts.map((t) => (
        <div key={t.id} className="toast">
          <span>{t.text}</span>
          {t.action && (
            <Btn
              onClick={() => {
                t.action!.run();
                store.set((s) => ({ toasts: s.toasts.filter((x) => x.id !== t.id) }));
              }}
            >
              {t.action.label}
            </Btn>
          )}
        </div>
      ))}
    </div>
  );
}

// Debounced writes that are queued or still running; the window awaits them before it closes.
const pendingWrites = new Set<() => unknown>();
const runningWrites = new Set<Promise<unknown>>();

export function flushPendingWrites() {
  return Promise.allSettled([...[...pendingWrites].map((write) => write()), ...runningWrites]);
}

export function useDebounced<T extends (...args: any[]) => unknown>(fn: T, ms: number) {
  const ref = useRef(fn);
  ref.current = fn;
  const timer = useRef(0);
  const pending = useRef<any[] | null>(null);
  const debounced = useRef<(T & { flush(): Promise<unknown>; cancel(): void }) | null>(null);
  const last = useRef<Promise<unknown>>(Promise.resolve());
  if (!debounced.current) {
    const run = () => {
      clearTimeout(timer.current);
      pendingWrites.delete(run);
      const args = pending.current;
      pending.current = null;
      if (args) {
        const write = last.current.then(() => ref.current(...args));
        runningWrites.add(write);
        last.current = write.finally(() => runningWrites.delete(write)).catch(() => {});
      }
      return last.current;
    };
    debounced.current = Object.assign(
      (...args: any[]) => {
        pending.current = args;
        pendingWrites.add(run);
        clearTimeout(timer.current);
        timer.current = window.setTimeout(run, ms);
      },
      {
        flush: run,
        cancel() {
          clearTimeout(timer.current);
          pending.current = null;
          pendingWrites.delete(run);
        },
      },
    ) as T & { flush(): Promise<unknown>; cancel(): void };
  }
  useEffect(() => () => void debounced.current!.flush(), []);
  return debounced.current;
}

export function relativeTime(seconds: number) {
  const delta = Date.now() / 1000 - seconds;
  if (delta < 60) return 'just now';
  if (delta < 3600) return `${Math.floor(delta / 60)} min ago`;
  if (delta < 86400) return `${Math.floor(delta / 3600)} h ago`;
  if (delta < 86400 * 7) return `${Math.floor(delta / 86400)} d ago`;
  return new Date(seconds * 1000).toLocaleDateString(undefined, { day: 'numeric', month: 'short' });
}
