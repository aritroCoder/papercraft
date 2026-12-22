interface Bridge {
  platform: string;
  call(method: string, params?: object): Promise<{ result?: unknown; error?: string }>;
  onEvent(listener: (message: { event: string; data: any }) => void): () => void;
  readPdf(path: string): Promise<Uint8Array>;
  chooseFolder(current?: string, title?: string): Promise<string | null>;
  choosePdfs(options?: { multiple?: boolean; title?: string; defaultPath?: string }): Promise<string[]>;
  saveFile(options: { title: string; defaultPath: string; extension: string; name: string }): Promise<string | null>;
  openExternal(url: string): Promise<void>;
  showItem(path: string): Promise<void>;
  setTheme(colors: { background: string; symbol: string; dark: boolean }): Promise<void>;
  startFolder(): Promise<string | null>;
  printPdf(options: { title: string; defaultPath: string }): Promise<string | null>;
  update(action: 'download' | 'install', version: string): Promise<void>;
  appInfo(): Promise<{ packaged: boolean; version: string }>;
  relaunch(options: { rebuild: boolean }): Promise<void>;
  onFlush(flush: () => Promise<unknown>): void;
  pathForFile(file: File): string;
}

declare global {
  interface Window {
    papercraft: Bridge;
  }
}

export const bridge = window.papercraft;

export async function call<T = any>(method: string, params: object = {}): Promise<T> {
  const reply = await bridge.call(method, params);
  if (reply.error) throw new Error(reply.error);
  return reply.result as T;
}

type Listener = (data: any) => void;
const listeners = new Map<string, Set<Listener>>();

export function on(event: string, listener: Listener) {
  if (!listeners.has(event)) listeners.set(event, new Set());
  listeners.get(event)!.add(listener);
  return () => void listeners.get(event)?.delete(listener);
}

interface JobWaiter {
  resolve: (value: any) => void;
  reject: (error: Error) => void;
  progress?: (data: any) => void;
}

const waiters = new Map<string, JobWaiter>();
// A fast job can finish before its start reply arrives; keep its result until claimed.
const finished = new Map<string, { result: any; error: string }>();

bridge.onEvent(({ event, data }) => {
  if (event === 'job.progress') waiters.get(data.id)?.progress?.(data.data);
  if (event === 'job.done') {
    const waiter = waiters.get(data.id);
    if (waiter) {
      waiters.delete(data.id);
      if (data.error) waiter.reject(Object.assign(new Error(data.error), { cancelled: data.error === 'Cancelled' }));
      else waiter.resolve(data.result);
    } else {
      finished.set(data.id, data);
      if (finished.size > 50) finished.delete(finished.keys().next().value!);
    }
  }
  listeners.get(event)?.forEach((listener) => listener(data));
});

export interface Running<T> {
  id: string;
  done: Promise<T>;
  reply: any;
  cancel(): void;
}

export async function start<T = any>(
  method: string,
  params: object = {},
  progress?: (data: any) => void,
): Promise<Running<T>> {
  const reply = await call<{ job: string }>(method, params);
  if (!reply) throw new Error('Already up to date.');
  const id = reply.job;
  const done = new Promise<T>((resolve, reject) => {
    const early = finished.get(id);
    if (early) {
      finished.delete(id);
      if (early.error) reject(Object.assign(new Error(early.error), { cancelled: early.error === 'Cancelled' }));
      else resolve(early.result);
    } else waiters.set(id, { resolve, reject, progress });
  });
  done.catch(() => {});
  return { id, done, reply, cancel: () => void call('job.cancel', { id }) };
}

export async function job<T = any>(method: string, params: object = {}, progress?: (data: any) => void) {
  return (await start<T>(method, params, progress)).done;
}

export const finishedEarly = (id: string) => finished.has(id);

export const isCancelled = (error: unknown) => Boolean((error as { cancelled?: boolean })?.cancelled);
