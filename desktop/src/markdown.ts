import MarkdownIt from 'markdown-it';
import katex from 'katex';
import 'katex/dist/katex.min.css';

const md = new MarkdownIt({ html: false, linkify: true, breaks: false, typographer: false });

// Links open outside the app; page links are handled by the caller.
const defaultLink = md.renderer.rules.link_open ?? ((tokens, i, options, _env, self) => self.renderToken(tokens, i, options));
md.renderer.rules.link_open = (tokens, i, options, env, self) => {
  tokens[i].attrSet('rel', 'noreferrer');
  return defaultLink(tokens, i, options, env, self);
};
md.validateLink = (url) => /^(https?:|mailto:|file:|#)/i.test(url.trim());

// Remote images are never fetched; keep their alt text.
md.renderer.rules.image = (tokens, i) => `<span class="tiny">[${md.utils.escapeHtml(tokens[i].content || 'image')}]</span>`;

const MATH = /\$\$([\s\S]+?)\$\$|\\\[([\s\S]+?)\\\]|\\\(([\s\S]+?)\\\)|(?<![\\$\w])\$(?!\s)((?:\\\$|[^$\n])+?)(?<!\s)\$(?![\w$])/g;
const ENV = /^\\begin\{(equation|align|gather|multline)\*?\}[\s\S]*?\\end\{\1\*?\}$/gm;

const cache = new Map<string, string>();

function typeset(tex: string, display: boolean) {
  const key = (display ? 'D' : 'I') + tex;
  let html = cache.get(key);
  if (html === undefined) {
    try {
      html = katex.renderToString(tex, { displayMode: display, throwOnError: true, strict: 'ignore', output: 'html' });
    } catch {
      html = `<code>${md.utils.escapeHtml(display ? `$$${tex}$$` : `$${tex}$`)}</code>`;
    }
    if (cache.size > 2000) cache.clear();
    cache.set(key, html);
  }
  return html;
}

export function renderMarkdown(source: string, { tasks = false } = {}) {
  const math: string[] = [];
  const hold = (html: string) => `\uE000${math.push(html) - 1}\uE000`;
  // Code spans and blocks keep their dollar signs.
  const code: string[] = [];
  let text = source.replace(/(```[\s\S]*?```|`[^`\n]+`)/g, (m) => `\uE001${code.push(m) - 1}\uE001`);
  text = text.replace(ENV, (m) => hold(typeset(m, true)));
  text = text.replace(MATH, (_m, a, b, c, d) => (a ?? b ? hold(typeset(a ?? b, true)) : hold(typeset(c ?? d, false))));
  text = text.replace(/\uE001(\d+)\uE001/g, (_m, i) => code[+i]);
  let html = md.render(text);
  html = html.replace(/\uE000(\d+)\uE000/g, (_m, i) => math[+i]);
  if (tasks) {
    let index = 0;
    html = html.replace(/<li>\[( |x|X)\] /g, (_m, mark) => {
      const i = index++;
      return `<li><input type="checkbox" data-task="${i}" ${mark.trim() ? 'checked' : ''}> `;
    });
  }
  return html;
}

// Percent-encode every path segment, parentheses included, so the URL survives Markdown link
// syntax and decodes back to the same file. Windows drive letters stay as QUrl writes them.
export function pageLink(path: string, page: number) {
  const segments = path
    .replace(/\\/g, '/')
    .split('/')
    .map((part) => (/^[A-Za-z]:$/.test(part) ? part : encodeURIComponent(part).replace(/[()]/g, (c) => `%${c.charCodeAt(0).toString(16).toUpperCase()}`)));
  const joined = segments.join('/');
  return `file://${joined.startsWith('/') ? '' : '/'}${joined}#page=${page}`;
}

// \[ would read as display math here, so brackets in labels become parentheses.
export const linkLabel = (text: string) => text.replace(/\[/g, '(').replace(/\]/g, ')');

export function parsePageLink(href: string): { path: string; page: number } | null {
  try {
    const url = new URL(href);
    const match = /^#page=(\d+)$/.exec(url.hash);
    if (url.protocol !== 'file:' || !match) return null;
    let path = decodeURIComponent(url.pathname);
    if (/^\/[A-Za-z]:/.test(path)) path = path.slice(1).replace(/\//g, '\\');
    return { path, page: Number(match[1]) };
  } catch {
    return null;
  }
}
