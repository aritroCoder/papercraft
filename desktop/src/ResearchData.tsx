import { useEffect, useState } from 'react';
import { Download, FolderOpen, Trash2 } from 'lucide-react';
import { bridge, call, on } from './api';
import { fail, toast } from './actions';
import { store } from './store';
import { ask, Btn } from './ui';

interface Item {
  id: string;
  episode: string;
  started: number;
  summary: string;
  kind: string;
  state: string;
  rating: number | null;
}
interface Status {
  enabled: boolean;
  sideChats: boolean;
  documents: boolean;
  activity: boolean;
  days: number;
  limitMB: number;
  path: string;
  folder: string;
  defaultFolder: string;
  count: number;
  bytes: number;
  items: Item[];
  error: string;
}
interface RecordData {
  trajectory_id: string;
  feedback: { rating: number | null; correction: string | null };
}

function Review({ record, enabled, saved }: { record: RecordData; enabled: boolean; saved: () => void }) {
  const [rating, setRating] = useState(record.feedback.rating);
  const [correction, setCorrection] = useState(record.feedback.correction ?? '');
  return (
    <>
      <pre className="selectable research-json">{JSON.stringify(record, null, 2)}</pre>
      {enabled && (
        <div className="col">
          <label className="stack">
            Correction or feedback
            <div className="field">
              <textarea rows={3} value={correction} onChange={(e) => setCorrection(e.target.value)} />
            </div>
          </label>
          <div className="flex wrap">
            <select className="select" aria-label="Response rating" value={rating ?? ''}
              onChange={(e) => setRating(Number(e.target.value) || null)}>
              <option value="">Unrated</option>
              <option value="1">Helpful</option>
              <option value="-1">Unhelpful</option>
            </select>
            <Btn variant="outline" onClick={() =>
              call('research.feedback', { id: record.trajectory_id, rating, correction }).then(saved, fail)
            }>Save feedback</Btn>
          </div>
        </div>
      )}
    </>
  );
}

function Limits({ data, save }: { data: Status; save: (changes: Partial<Status>) => void }) {
  const [days, setDays] = useState(String(data.days));
  const [limit, setLimit] = useState(String(data.limitMB));
  return (
    <form className="col" onSubmit={async (event) => {
      event.preventDefault();
      if ((Number(days) || Number(limit)) && !(await ask({
        title: 'Apply automatic deletion?',
        body: 'When new data is saved, older records beyond these limits will be permanently deleted.',
        actions: [{ label: 'Apply limits', value: 'apply', danger: true }],
      }))) return;
      save({ days: Number(days), limitMB: Number(limit) });
    }}>
      <div className="form">
        <label className="stack">Keep for (days)
          <div className="field"><input type="number" required min={0} max={1000000} value={days} onChange={(e) => setDays(e.target.value)} /></div>
        </label>
        <label className="stack">Compressed data limit (MiB)
          <div className="field"><input type="number" required min={0} max={1000000} value={limit} onChange={(e) => setLimit(e.target.value)} /></div>
        </label>
      </div>
      <div className="row">
        <span className="tiny">Zero means unlimited. Limits apply on the next write, excluding database overhead.</span>
        <button className="btn outline" disabled={Number(days) === data.days && Number(limit) === data.limitMB}>Apply limits</button>
      </div>
    </form>
  );
}

export function ResearchData() {
  const [data, setData] = useState<Status>();
  const [offset, setOffset] = useState(0);
  const [busy, setBusy] = useState(false);
  const [record, setRecord] = useState<RecordData>();
  const refresh = () => call<Status>('research.status', { offset }).then(setData, fail);
  useEffect(() => {
    refresh();
    const changed = on('research.changed', refresh);
    const error = on('research.error', refresh);
    return () => { changed(); error(); };
  }, [offset]);
  if (!data) return <p className="sub">Loading collection settings…</p>;

  async function update(method: string, params: object) {
    setBusy(true);
    try {
      const status = await call<Status>(method, params);
      store.set({ collectSideChats: status.enabled && status.sideChats });
      setData(status);
      setRecord(undefined);
      setOffset(0);
    } catch (error) {
      fail(error);
    } finally {
      setBusy(false);
    }
  }
  const save = (changes: Partial<Status>) => update('research.configure', { changes });
  const remove = async (episode?: string) => {
    if (await ask({
      title: episode ? 'Delete this research episode?' : 'Delete all collected data in this folder?',
      body: (episode ? 'All collected turns and feedback for this episode will be removed. ' : '') +
        'This cannot be undone. Your chats, papers and exported files will stay in place.',
      actions: [{ label: episode ? 'Delete episode' : 'Delete all', value: 'delete', danger: true }],
    })) await update('research.delete', { episode });
  };
  const choose = async () => {
    const folder = await bridge.chooseFolder(data.folder, 'Choose AI research data folder');
    if (folder && folder !== data.folder) await save({ folder });
  };
  const download = async () => {
    const path = await bridge.saveFile({
      title: 'Export research data', defaultPath: 'papercraft-research.jsonl', extension: 'jsonl', name: 'JSON Lines',
    });
    if (!path) return;
    setBusy(true);
    try {
      await call('research.export', { path });
      toast('Research data exported', { label: 'Show file', run: () => bridge.showItem(path) });
    } finally {
      setBusy(false);
    }
  };
  return (
    <>
      <div className="card">
        <h3>AI research data collection</h3>
        <label className="check">
          <input type="checkbox" disabled={busy} checked={data.enabled} onChange={(e) => save({ enabled: e.target.checked })} />
          Collect AI usage data on this device
        </label>
        <p className="sub">
          Save new AI requests and responses, model settings, available reasoning and token counts, tool calls and results.
          Requests can include earlier messages, paper text and web results. This also covers chat titles, tag suggestions and connection tests.
        </p>
        <p className="tiny">Off by default. Papercraft never uploads this dataset. Turning collection off keeps existing records.
          Saved API keys and PDF passwords are excluded, but anything you type or paste into a chat is recorded.</p>
        <b className="tiny">Optional data when collection is on</b>
        {([
          ['sideChats', 'Temporary side chats, even after the pane closes'],
          ['documents', 'All extracted pages of papers read by tools, excluding encrypted PDFs'],
          ['activity', 'Reading positions and saved PDF annotations outside chat'],
        ] as const).map(([key, label]) => (
          <label key={key} className="check">
            <input type="checkbox" disabled={busy || !data.enabled} checked={data[key]}
              onChange={(e) => save({ [key]: e.target.checked })} />
            {label}
          </label>
        ))}
      </div>
      <div className="card">
        <h3>Storage folder</h3>
        <span className="sub selectable" style={{ overflowWrap: 'anywhere' }}>{data.folder}</span>
        <div className="flex wrap">
          <Btn variant="outline" disabled={busy} onClick={() => choose().catch(fail)}><FolderOpen size={15} />Choose folder…</Btn>
          {data.folder !== data.defaultFolder && <Btn disabled={busy} onClick={() => save({ folder: data.defaultFolder })}>Use default</Btn>}
          {!!data.bytes && <Btn onClick={() => bridge.showItem(data.path)}>Show database</Btn>}
        </div>
        <p className="tiny">Use a private, unsynced folder. The database and exports are unencrypted. Changing folders leaves previous data in place.</p>
        {data.error && <div role="alert" className="notice warn">{data.error}</div>}
        <Limits key={data.days + '-' + data.limitMB} data={data} save={save} />
      </div>
      <div className="card">
        <div className="row">
          <h3>Collected data</h3>
          <span className="tiny">{data.count} records · {(data.bytes / 1048576).toFixed(2)} MiB on disk</span>
        </div>
        {!!data.count && (
          <div className="flex wrap">
            <Btn variant="outline" disabled={busy} onClick={() => download().catch(fail)}><Download size={14} />Export JSONL…</Btn>
            <Btn variant="outline danger" disabled={busy} onClick={() => remove()}>Delete all…</Btn>
          </div>
        )}
        {data.items.map((item) => (
          <div className="col" key={item.id}>
            <div className="row">
              <button type="button" className="grow research-item" aria-expanded={record?.trajectory_id === item.id}
                onClick={() => record?.trajectory_id === item.id ? setRecord(undefined) : call<RecordData>('research.read', { id: item.id }).then(setRecord, fail)}>
                <div className="ellipsis">{item.summary || item.kind.replace('_', ' ')}</div>
                <span className="tiny">{new Date(item.started * 1000).toLocaleString()} · {item.kind} · {item.state}
                  {item.rating ? (item.rating === 1 ? ' · Helpful' : ' · Unhelpful') : ''}</span>
              </button>
              <Btn variant="icon" tip="Delete episode" disabled={busy} onClick={() => remove(item.episode)}><Trash2 size={15} /></Btn>
            </div>
            {record?.trajectory_id === item.id && (
              <Review record={record} enabled={data.enabled} saved={() => { setRecord(undefined); refresh(); toast('Feedback saved'); }} />
            )}
          </div>
        ))}
        {(offset > 0 || offset + 20 < data.count) && <div className="row">
          <Btn disabled={!offset} onClick={() => setOffset(offset - 20)}>Newer</Btn>
          <Btn disabled={offset + 20 >= data.count} onClick={() => setOffset(offset + 20)}>Older</Btn>
        </div>}
      </div>
    </>
  );
}
