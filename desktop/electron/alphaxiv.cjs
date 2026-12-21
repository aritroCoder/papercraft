// Preload for alphaXiv's page in the alphaXiv tab and Papercraft's alphaXiv sign-in window. It disables alphaXiv's own AI assistant
// and selection composer so AI features go through Papercraft, and reports the user's
// selection and reader position to the Papercraft window that hosts the <webview>.
const { ipcRenderer } = require('electron');

const send = (channel, data) => ipcRenderer.sendToHost(channel, data);
const pageOf = (node) => (node?.nodeType === 1 ? node : node?.parentElement)?.closest?.('.page[data-page-number]');
const elementOf = (node) => (node?.nodeType === 1 ? node : node?.parentElement);

const paperIdOf = (pathname) => {
  const m = /^\/(?:pdf|abs|overview)\/(\d{4}\.\d{4,5}|[a-z-]+(?:\.[a-z]{2})?\/\d{7})(?:v\d+)?\/?$/i.exec(pathname);
  return m ? m[1].toLowerCase() : '';
};
const isAuthPath = (pathname) => /^\/(?:signin|signup|login|logout|auth|oauth|sso|callback|api\/auth)(?:\/|$)/i.test(pathname);
const expectedId = paperIdOf(location.pathname);

// Intercept SPA links to other papers or site pages so this tab stays bound to the linked paper.
addEventListener(
  'click',
  (e) => {
    if (!expectedId || e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
    const anchor = elementOf(e.target)?.closest?.('a[href]');
    if (!anchor) return;
    let url;
    try {
      url = new URL(anchor.getAttribute('href'), location.href);
    } catch {
      return;
    }
    if (!/^https?:$/.test(url.protocol)) return;
    const isAlphaxiv = url.hostname === 'alphaxiv.org' || url.hostname.endsWith('.alphaxiv.org');
    if (isAlphaxiv && (paperIdOf(url.pathname) === expectedId || isAuthPath(url.pathname))) return;
    e.preventDefault();
    e.stopImmediatePropagation();
    send('open-external', url.href);
  },
  true,
);

const HIDE_STYLE_ID = 'papercraft-alphaxiv-style';
const HIDE_CSS = `
button[data-pc-provider],
form > div:has(> button[data-pc-provider]) + div:has(> div + span + div),
#workspace-panel:not([data-pc-allowed]),
#workspace-panel:not([data-pc-allowed]) + .pointer-events-none.fixed,
button[aria-label="Ask the assistant"],
[aria-label="Assistant"],
[data-selection-composer],
[aria-label="Selection draft"] {
  display: none !important;
  visibility: hidden !important;
  pointer-events: none !important;
}
[data-pc-email-hint] {
  border-inline-start: 3px solid currentColor;
  padding-inline-start: 12px;
  font-size: 14px;
  line-height: 1.5;
}
`;

function ensureStyle() {
  const host = document.head || document.documentElement;
  if (!host || document.getElementById(HIDE_STYLE_ID)) return;
  const style = document.createElement('style');
  style.id = HIDE_STYLE_ID;
  style.textContent = HIDE_CSS;
  host.appendChild(style);
}

// Browser sign-in can't authenticate this tab. alphaXiv offers providers both on
// the email form and alongside the one-time code option for existing accounts.
function syncSignIn() {
  if (!/^\/(?:signin|signup|login)\/?$/i.test(location.pathname)) return;
  for (const button of document.querySelectorAll('main button[type="button"]')) {
    const provider = /Google|Apple|Hugging Face/i.test(button.textContent) && button.querySelector('img, svg');
    button.toggleAttribute('data-pc-provider', Boolean(provider));
  }
  const group = document.querySelector('main form:has(input[type="email"]) > div:has(> button[data-pc-provider])');
  if (!group) return;
  let hint = group.querySelector('[data-pc-email-hint]');
  if (!hint) {
    hint = document.createElement('p');
    hint.setAttribute('data-pc-email-hint', '');
    hint.setAttribute('role', 'note');
    group.appendChild(hint);
  }
  const message = /^\/signup/i.test(location.pathname)
    ? 'Sign up with email to use your alphaXiv account in Papercraft.'
    : 'Sign in with email to use your alphaXiv account in Papercraft. If you normally sign in with Google, Apple or Hugging Face, enter the same address and request a one-time code.';
  if (hint.textContent !== message) hint.textContent = message;
}

let closeTimer = 0;
function syncWorkspace() {
  ensureStyle();
  const panel = document.getElementById('workspace-panel');
  if (!panel) return;
  const open = panel.getAttribute('aria-label') === 'Paper workspace';
  const title = document.getElementById('workspace-title')?.textContent?.trim() ?? '';
  const isAssistant = !title || /^assistant$/i.test(title);
  if (open && !isAssistant) {
    panel.dataset.pcAllowed = '1';
    clearTimeout(closeTimer);
    closeTimer = 0;
    return;
  }
  delete panel.dataset.pcAllowed;
  if (open && isAssistant) {
    panel.querySelector('button[aria-label="Close"]')?.click();
    // SSR renders #workspace-panel before React hydrates; retry briefly until the click is handled.
    if (!closeTimer) {
      let tries = 0;
      const retry = () => {
        closeTimer = 0;
        const p = document.getElementById('workspace-panel');
        const stillOpen = p?.getAttribute('aria-label') === 'Paper workspace';
        const t = document.getElementById('workspace-title')?.textContent?.trim() ?? '';
        if (!stillOpen || (t && !/^assistant$/i.test(t)) || ++tries > 30) return;
        p.querySelector('button[aria-label="Close"]')?.click();
        closeTimer = setTimeout(retry, 200);
      };
      closeTimer = setTimeout(retry, 200);
    }
  }
}

let current = 0;
function updatePage() {
  const pages = document.querySelectorAll('.page[data-page-number]');
  if (!pages.length) {
    if (current) send('page', (current = 0));
    return;
  }
  const line = innerHeight / 3;
  for (const page of pages) {
    const r = page.getBoundingClientRect();
    if (r.top <= line && r.bottom > line) {
      const number = Number(page.dataset.pageNumber);
      if (number && number !== current) send('page', (current = number));
      return;
    }
  }
}

let syncScheduled = false;
function scheduleSync() {
  if (syncScheduled) return;
  syncScheduled = true;
  queueMicrotask(() => {
    syncScheduled = false;
    syncSignIn();
    syncWorkspace();
    if (!current || !document.querySelector('.page[data-page-number]')) updatePage();
  });
}

let observing = false;
function startObserver() {
  ensureStyle();
  syncSignIn();
  syncWorkspace();
  updatePage();
  const root = document.documentElement;
  if (!root || observing) return;
  observing = true;
  new MutationObserver(scheduleSync).observe(root, {
    childList: true,
    subtree: true,
    attributes: true,
    attributeFilter: ['aria-label'],
  });
}

if (document.documentElement) startObserver();
addEventListener('DOMContentLoaded', startObserver, { once: true });
addEventListener('load', () => {
  syncWorkspace();
  updatePage();
});

function selected() {
  const sel = getSelection();
  if (!sel || sel.isCollapsed) return null;
  const anchor = elementOf(sel.anchorNode);
  if (anchor?.closest?.('input, textarea, [contenteditable], button, nav')) return null;
  const page = pageOf(sel.anchorNode);
  const text = sel.toString().trim();
  if (!text) return null;
  return { sel, page: page ? Number(page.dataset.pageNumber) : 0, text };
}

function report(kind, event) {
  const currentSel = selected();
  if (!currentSel) return send('selection', null);
  const r = currentSel.sel.getRangeAt(0).getBoundingClientRect();
  if (!r.width && !r.height) return send('selection', null);
  send('selection', {
    kind,
    text: currentSel.text,
    page: currentSel.page,
    rect: { left: r.left, top: r.top, right: r.right, bottom: r.bottom },
    x: event?.clientX ?? r.left,
    y: event?.clientY ?? r.bottom,
  });
}

addEventListener('mousedown', (e) => e.button === 0 && send('pointer'), true);
addEventListener('mouseup', (e) => e.button === 0 && setTimeout(() => report('select', e), 0), true);
addEventListener('contextmenu', (e) => selected() && report('menu', e), true);
document.addEventListener('selectionchange', () => getSelection()?.isCollapsed && send('selection', null));

let frame = 0;
addEventListener(
  'scroll',
  () => {
    if (frame) return;
    frame = requestAnimationFrame(() => {
      frame = 0;
      if (selected()) report('move');
      updatePage();
    });
  },
  true,
);

// Papercraft's window shortcuts keep working while alphaXiv has focus, except in its editors.
addEventListener(
  'keydown',
  (e) => {
    const key = e.key.toLowerCase();
    if (!(e.ctrlKey || e.metaKey) || e.target.closest?.('input, textarea, [contenteditable]')) return;
    if (key === 'b' || key === ',' || (e.shiftKey && key === 'a')) {
      e.preventDefault();
      send('key', { key: e.key, ctrlKey: e.ctrlKey, metaKey: e.metaKey, shiftKey: e.shiftKey, altKey: e.altKey });
    }
  },
  true,
);

// alphaXiv renders page placeholders shortly after load, so a jump waits briefly for them.
let gotoTimer = 0;
let gotoSeq = 0;
ipcRenderer.on('goto', (_event, payload) => {
  const number = typeof payload === 'object' && payload ? Number(payload.page) : Number(payload);
  const token = typeof payload === 'object' && payload ? payload.token : 0;
  clearTimeout(gotoTimer);
  const seq = ++gotoSeq;
  const started = Date.now();
  const attempt = () => {
    if (seq !== gotoSeq) return;
    const page = document.querySelector(`.page[data-page-number="${number}"]`);
    if (page) {
      page.scrollIntoView({ block: 'start' });
      updatePage();
      requestAnimationFrame(updatePage);
      return send('goto', { page: number, token, ok: true });
    }
    if (Date.now() - started > 8000) return send('goto', { page: number, token, ok: false });
    gotoTimer = setTimeout(attempt, 250);
  };
  attempt();
});
