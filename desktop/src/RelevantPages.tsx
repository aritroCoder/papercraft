import { useEffect, useRef, useState } from 'react';
import { Copy, Eye, Loader } from 'lucide-react';
import { call } from './api';
import { toast } from './actions';
import type { Reference } from './types';
import { Btn, ModalHead } from './ui';

function readPages(text: string) {
  // Paper text can contain unescaped math. Extract the page wrappers without rendering any markup.
  const pages = [...text.matchAll(/<page\s+[^>]*num=["'](\d+)["'][^>]*>([\s\S]*?)<\/page>/gi)]
    .map((m) => ({ number: Number(m[1]), text: m[2].trim() }))
    .filter((p) => p.number > 0 && p.text);
  const notice = text.match(/<notice[^>]*>([\s\S]*?)<\/notice>/i)?.[1];
  if (!pages.length && !notice && !text.includes('<no_relevant_pages')) {
    throw new Error('alphaXiv did not return readable pages. Try opening the PDF directly.');
  }
  return { notice, pages };
}

export function RelevantPages({ paper, question, close }: { paper: Reference; question: string; close: () => void }) {
  const [query, setQuery] = useState(question);
  const [result, setResult] = useState<ReturnType<typeof readPages>>();
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const active = useRef(false);
  useEffect(() => () => { if (active.current) void call('alphaxiv.cancel'); }, []);
  async function find() {
    setBusy(true);
    active.current = true;
    setError('');
    setResult(undefined);
    try {
      const text = await call<string>('alphaxiv.pages', {
        paper: paper.landing_url,
        queries: query.split('\n').map((s) => s.trim()).filter(Boolean),
      });
      setResult(readPages(text));
    } catch (e) {
      if ((e as Error).message !== 'Cancelled') setError((e as Error).message);
    } finally {
      active.current = false;
      setBusy(false);
    }
  }
  return (
    <>
      <ModalHead title="Find relevant pages" close={close} />
      <h3>{paper.title}</h3>
      <label className="stack">Questions for this paper, one per line
        <div className="field">
          <textarea autoFocus rows={3} value={query} maxLength={1500} disabled={busy}
            placeholder={'What baselines were compared?\nWhich limitations did the authors report?'}
            onChange={(e) => { setQuery(e.target.value); setResult(undefined); }} />
        </div>
      </label>
      <div className="row">
        <small>Only the arXiv link and questions go to alphaXiv. Verify extracted text and page numbers against the PDF.</small>
        {busy ? <Btn variant="outline" onClick={() => call('alphaxiv.cancel')}><Loader size={15} className="spin" /> Cancel</Btn> :
          <Btn variant="primary" disabled={!query.trim()} onClick={find}>Find pages</Btn>}
      </div>
      {error && <div className="notice warn">{error}</div>}
      {result?.notice && <div className="notice warn">{result.notice}</div>}
      {result && !result.pages.length && <div className="notice">No relevant pages found.</div>}
      {result && <div className="scroll col" style={{ flex: 'auto', maxHeight: '45vh' }}>
        {result.pages.map((page) => (
          <section key={page.number}>
            <div className="flex wrap">
              <b className="grow">Page {page.number}</b>
              <Btn onClick={async () => {
                await navigator.clipboard.writeText(`${paper.title} · p. ${page.number}\n${paper.preview_url}#page=${page.number}\n\n${page.text}`);
                toast('Copied page with its source');
              }}><Copy size={14} /> Copy with source</Btn>
              <Btn variant="outline" onClick={() => import('./Preview').then((m) => m.openPreview(paper, page.number))}>
                <Eye size={14} /> Verify in PDF
              </Btn>
            </div>
            <p className="selectable" style={{ whiteSpace: 'pre-wrap', overflowWrap: 'anywhere', marginTop: 8 }}>{page.text}</p>
          </section>
        ))}
      </div>}
    </>
  );
}
