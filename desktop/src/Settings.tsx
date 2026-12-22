import { useEffect, useState } from 'react';
import { Check, Globe, HardDrive, Info, Loader, Palette, Pencil, Plug, Plus, RefreshCw, Tag as TagIcon, Trash2 } from 'lucide-react';
import { bridge, call, job } from './api';
import { applyTheme, checkUpdates, fail, savePref, toast } from './actions';
import { store, useApp } from './store';
import type { Connection, Tag } from './types';
import { THEMES, TAG_COLORS } from './themes';
import { ask, Btn, prompt, relativeTime } from './ui';
import { ResearchData } from './ResearchData';
import { createTag } from './App';

const TABS = [
  ['Appearance', Palette],
  ['Tags', TagIcon],
  ['AI connections', Plug],
  ['Connectors', Globe],
  ['Privacy & data', HardDrive],
  ['About', Info],
] as const;

function Appearance() {
  const theme = useApp((s) => s.theme);
  return (
    <>
      <p className="sub">Choose a theme for your workspace. The reader, chat and map follow it.</p>
      <div className="themes">
        {Object.entries(THEMES).map(([name, t]) => (
          <button
            type="button"
            key={name}
            className={`theme-card ${theme === name ? 'picked' : ''}`}
            style={{ '--swatch': t.swatch } as React.CSSProperties}
            onClick={() => {
              applyTheme(name);
              savePref({ theme: name });
            }}
          >
            <div
              className="sample"
              style={{ background: `linear-gradient(to right, ${t.vars['--rail']} 27%, ${t.vars['--sheet']} 27%)` }}
            >
              <i style={{ background: t.swatch }} />
              <i style={{ background: t.vars['--line'] }} />
              <i style={{ background: t.vars['--line'], width: '78%' }} />
            </div>
            <div className="row">
              <b style={{ fontWeight: 580 }}>{name}</b>
              {theme === name && <Check size={16} />}
            </div>
          </button>
        ))}
      </div>
    </>
  );
}

function Tags() {
  const tags = useApp((s) => s.tags);
  const [ai, setAi] = useState<{ connections: Connection[]; tagConnection: string } | null>(null);
  useEffect(() => {
    call('ai.list').then(setAi, fail);
  }, []);
  const save = (tag: Tag, values: Partial<Tag>) =>
    call('tags.save', { id: tag.id, name: values.name ?? tag.name, color: values.color ?? tag.color }).catch(fail);
  return (
    <>
      <p className="sub">
        Tags group papers across folders. Filter the library by clicking a tag in the sidebar. A paper can have several
        tags. Mark tags that track your reading, such as “To read” or “Done”, as progress tags; the rest are topic tags.
      </p>
      <div>
        {tags.map((tag) => (
          <div key={tag.id} className="tag-row">
            <span className="dot" style={{ background: tag.color }} />
            <b className="grow" style={{ fontWeight: 560 }}>
              {tag.name} <small>· {tag.count} paper{tag.count === 1 ? '' : 's'}</small>
            </b>
            <label className="check" title="Progress tags are never suggested by AI">
              <input
                type="checkbox"
                checked={!!tag.progress}
                onChange={(e) => call('tags.setProgress', { id: tag.id, progress: e.target.checked }).catch(fail)}
              />
              Progress
            </label>
            <div className="color-dots">
              {TAG_COLORS.map((c) => (
                <button
                  type="button"
                  key={c}
                  aria-label={`Color ${c}`}
                  className={c === tag.color ? 'on' : ''}
                  style={{ background: c }}
                  onClick={() => save(tag, { color: c })}
                />
              ))}
            </div>
            <Btn
              variant="icon"
              tip="Rename"
              onClick={async () => {
                const name = await prompt({ title: 'Rename tag', value: tag.name, ok: 'Rename' });
                if (name) save(tag, { name });
              }}
            >
              <Pencil size={15} />
            </Btn>
            <Btn
              variant="icon"
              tip="Delete"
              onClick={async () => {
                const answer = await ask({
                  title: `Delete “${tag.name}”?`,
                  body: 'The tag is removed from its papers. Papers, notes and bookmarks are kept.',
                  actions: [{ label: 'Delete tag', value: 'delete', danger: true }],
                });
                if (answer) call('tags.delete', { id: tag.id }).catch(fail);
              }}
            >
              <Trash2 size={15} />
            </Btn>
          </div>
        ))}
        {!tags.length && <div className="notice">No tags yet.</div>}
      </div>
      <div>
        <Btn variant="outline" onClick={() => createTag()}>
          <Plus size={15} />
          Create tag
        </Btn>
      </div>
      {ai && ai.connections.length > 1 && (
        <div className="card">
          <h3>AI tag suggestions</h3>
          <span className="sub">Suggest tags in a paper’s tag menu proposes topic tags from its title, abstract and first pages.</span>
          <label className="stack">
            Connection
            <select
              className="select"
              value={ai.tagConnection}
              onChange={(e) => {
                const tagConnection = e.target.value;
                setAi({ ...ai, tagConnection });
                call('ai.setTagConnection', { connection: tagConnection }).then(() => toast('Tag suggestion connection saved'), fail);
              }}
            >
              <option value="">First connection ({ai.connections[0].name})</option>
              {ai.connections.map((c) => (
                <option key={c.id} value={c.id}>
                  {c.name}
                </option>
              ))}
            </select>
          </label>
        </div>
      )}
    </>
  );
}

const blank: Connection = {
  id: '',
  name: 'My Bedrock connection',
  region: 'us-east-1',
  auth: 'api_key',
  profile: '',
  model: '',
  temperature: null,
  max_tokens: null,
  max_iterations: 20,
  additional: '{}',
  session_only: false,
};

function Connections() {
  const [list, setList] = useState<Connection[]>([]);
  const [form, setForm] = useState<Connection>(blank);
  const [secrets, setSecrets] = useState<Record<string, string>>({});
  const [models, setModels] = useState<[string, string][]>([]);
  const [busy, setBusy] = useState('');
  const [message, setMessage] = useState('');
  const [advanced, setAdvanced] = useState(false);
  const [title, setTitle] = useState({ connection: '', model: '' });
  const refresh = async (select?: string) => {
    const result = await call<{ connections: Connection[]; titleConnection: string; titleModel: string }>('ai.list');
    setList(result.connections);
    setTitle({ connection: result.titleConnection, model: result.titleModel });
    const chosen = result.connections.find((c) => c.id === (select ?? form.id)) ?? result.connections[0];
    if (chosen) {
      setForm(chosen);
      setSecrets({});
    }
  };
  useEffect(() => {
    refresh().catch(fail);
  }, []); // eslint-disable-line react-hooks/exhaustive-deps
  const set = (patch: Partial<Connection>) => setForm((f) => ({ ...f, ...patch }));
  const hasSecrets = Object.values(secrets).some((v) => v.trim());
  const save = async (test = false) => {
    setBusy(test ? 'test' : 'save');
    setMessage('');
    try {
      const id = await call<string>('ai.save', {
        connection: form,
        secrets: form.auth === 'profile' || !hasSecrets ? null : secrets,
        sessionOnly: form.session_only,
      });
      await refresh(id);
      if (test) {
        await job('ai.test', { connection: { ...form, id } });
        setMessage('Connection works. The model replied.');
      } else toast('Connection saved');
    } catch (error) {
      setMessage((error as Error).message);
    } finally {
      setBusy('');
    }
  };
  const loadModels = async () => {
    setBusy('models');
    setMessage('');
    try {
      const result = await job<{ models: [string, string][]; warning: string }>('ai.models', {
        connection: form,
        secrets: hasSecrets ? secrets : null,
      });
      setModels(result.models);
      setMessage(result.warning || `${result.models.length} models and inference profiles found.`);
    } catch (error) {
      setMessage((error as Error).message);
    } finally {
      setBusy('');
    }
  };
  const secretField = (key: string, label: string) => (
    <label className="stack">
      {label}
      <div className="field">
        <input
          type="password"
          autoComplete="off"
          value={secrets[key] ?? ''}
          placeholder={form.id && form.hasSecrets ? '•••••••• saved — type to replace' : ''}
          onChange={(e) => setSecrets((s) => ({ ...s, [key]: e.target.value }))}
        />
      </div>
    </label>
  );
  return (
    <>
      <p className="sub">
        Ask Anything uses Amazon Bedrock’s Converse API with paper tools. Credentials are kept in your operating system’s
        credential store, or only for this session.
      </p>
      <div className="flex wrap">
        {list.map((c) => (
          <Btn key={c.id} variant={c.id === form.id ? 'selected' : 'outline'} onClick={() => (setForm(c), setSecrets({}), setMessage(''))}>
            {c.name}
          </Btn>
        ))}
        <Btn variant="outline" onClick={() => (setForm({ ...blank }), setSecrets({}), setMessage(''))}>
          <Plus size={15} />
          New connection
        </Btn>
      </div>
      <div className="card">
        <div className="form">
          <label className="stack">
            Connection name
            <div className="field">
              <input value={form.name} onChange={(e) => set({ name: e.target.value })} />
            </div>
          </label>
          <label className="stack">
            AWS region
            <div className="field">
              <input value={form.region} onChange={(e) => set({ region: e.target.value })} placeholder="us-east-1" />
            </div>
          </label>
          <label className="stack full">
            Authentication
            <select className="select" value={form.auth} onChange={(e) => set({ auth: e.target.value as Connection['auth'] })}>
              <option value="api_key">Bedrock API key</option>
              <option value="access_keys">AWS access keys</option>
              <option value="profile">AWS profile / credential chain</option>
            </select>
          </label>
          {form.auth === 'profile' && (
            <label className="stack full">
              Profile (empty uses the default chain)
              <div className="field">
                <input value={form.profile} onChange={(e) => set({ profile: e.target.value })} placeholder="default" />
              </div>
            </label>
          )}
          {form.auth === 'api_key' && <div className="full">{secretField('api_key', 'Bedrock API key')}</div>}
          {form.auth === 'access_keys' && (
            <>
              {secretField('access_key', 'Access key ID')}
              {secretField('secret_key', 'Secret access key')}
              <div className="full">{secretField('session_token', 'Session token (optional)')}</div>
            </>
          )}
          {form.auth !== 'profile' && (
            <label className="check full">
              <input type="checkbox" checked={form.session_only} onChange={(e) => set({ session_only: e.target.checked })} />
              Use credentials for this session only
            </label>
          )}
          <label className="stack full">
            Model or inference profile
            <div className="flex">
              <div className="field grow">
                <input
                  list="models"
                  value={form.model}
                  onChange={(e) => set({ model: e.target.value })}
                  placeholder="e.g. us.anthropic.claude-sonnet-4-5-20250929-v1:0"
                />
                <datalist id="models">
                  {models.map(([id, name]) => (
                    <option key={id} value={id}>
                      {name}
                    </option>
                  ))}
                </datalist>
              </div>
              <Btn variant="outline" disabled={!!busy} onClick={loadModels}>
                {busy === 'models' ? <Loader size={14} className="spin" /> : <RefreshCw size={14} />}
                Load models
              </Btn>
            </div>
          </label>
          <div className="full">
            <Btn variant="link" onClick={() => setAdvanced(!advanced)}>
              {advanced ? 'Hide' : 'Show'} advanced settings
            </Btn>
          </div>
          {advanced && (
            <>
              <label className="stack">
                Temperature (empty = model default)
                <div className="field">
                  <input
                    inputMode="decimal"
                    value={form.temperature ?? ''}
                    onChange={(e) => set({ temperature: e.target.value === '' ? null : (e.target.value as unknown as number) })}
                  />
                </div>
              </label>
              <label className="stack">
                Max output tokens
                <div className="field">
                  <input
                    inputMode="numeric"
                    value={form.max_tokens ?? ''}
                    onChange={(e) => set({ max_tokens: e.target.value === '' ? null : (e.target.value as unknown as number) })}
                  />
                </div>
              </label>
              <label className="stack">
                Max iterations per answer
                <div className="field">
                  <input inputMode="numeric" value={form.max_iterations} onChange={(e) => set({ max_iterations: Number(e.target.value) || 1 })} />
                </div>
              </label>
              <label className="stack full">
                Additional model request fields (JSON)
                <div className="field">
                  <textarea rows={3} value={form.additional} onChange={(e) => set({ additional: e.target.value })} />
                </div>
              </label>
            </>
          )}
        </div>
        {message && <div className="notice">{message}</div>}
        <div className="flex">
          <Btn variant="primary" disabled={!!busy} onClick={() => save(false)}>
            {busy === 'save' && <Loader size={14} className="spin" />}
            Save
          </Btn>
          <Btn variant="outline" disabled={!!busy || !form.model} onClick={() => save(true)}>
            {busy === 'test' && <Loader size={14} className="spin" />}
            Save &amp; test
          </Btn>
          <div className="grow" />
          {form.id && (
            <Btn
              variant="danger"
              onClick={async () => {
                const answer = await ask({
                  title: `Delete “${form.name}”?`,
                  body: 'Its stored credentials are removed too.',
                  actions: [{ label: 'Delete', value: 'delete', danger: true }],
                });
                if (!answer) return;
                await call('ai.delete', { id: form.id });
                setForm({ ...blank });
                refresh('');
              }}
            >
              <Trash2 size={15} />
              Delete
            </Btn>
          )}
        </div>
        <span className="tiny">Testing sends a tiny request without paper text and may incur charges.</span>
      </div>
      {list.length > 0 && (
        <div className="card">
          <h3>Automatic chat titles</h3>
          <div className="form">
            <label className="stack">
              Connection
              <select className="select" value={title.connection} onChange={(e) => setTitle((t) => ({ ...t, connection: e.target.value }))}>
                <option value="">Same as the chat</option>
                {list.map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.name}
                  </option>
                ))}
              </select>
            </label>
            <label className="stack">
              Model (empty uses the connection’s)
              <div className="field">
                <input value={title.model} onChange={(e) => setTitle((t) => ({ ...t, model: e.target.value }))} />
              </div>
            </label>
          </div>
          <div>
            <Btn variant="outline" onClick={() => call('ai.setTitle', title).then(() => toast('Title preferences saved'), fail)}>
              Save title preferences
            </Btn>
          </div>
        </div>
      )}
    </>
  );
}

function Connectors() {
  const [state, setState] = useState<{ enabled: boolean; session_only: boolean; hasKey: boolean } | null>(null);
  const [key, setKey] = useState('');
  const [enabled, setEnabled] = useState(false);
  const [session, setSession] = useState(false);
  useEffect(() => {
    call<{ enabled: boolean; session_only: boolean; hasKey: boolean }>('connectors.get').then((s) => {
      setState(s);
      setEnabled(s.enabled);
      setSession(s.session_only);
    }, fail);
  }, []);
  if (!state) return <Loader className="spin" size={18} />;
  return (
    <>
      <p className="sub">Give Ask Anything extra sources. Only model-written search queries are sent; your papers stay local.</p>
      <div className="card">
        <div className="row">
          <h3>Tavily web search</h3>
          <span className={`decision ${state.enabled ? 'Included' : ''}`}>{state.enabled ? 'Enabled' : 'Off'}</span>
        </div>
        <label className="stack">
          Tavily API key
          <div className="field">
            <input
              type="password"
              autoComplete="off"
              value={key}
              placeholder={state.hasKey ? '•••••••• saved — type to replace' : 'tvly-…'}
              onChange={(e) => setKey(e.target.value)}
            />
          </div>
        </label>
        <label className="check">
          <input type="checkbox" checked={enabled} onChange={(e) => setEnabled(e.target.checked)} />
          Let the assistant search the web
        </label>
        <label className="check">
          <input type="checkbox" checked={session} onChange={(e) => setSession(e.target.checked)} />
          Keep the key for this session only
        </label>
        <div className="flex">
          <Btn
            variant="primary"
            onClick={() =>
              call('connectors.save', { enabled, sessionOnly: session, apiKey: key }).then((s) => {
                setState(s);
                setKey('');
                toast('Connector saved');
              }, fail)
            }
          >
            Save
          </Btn>
          {state.hasKey && (
            <Btn variant="danger" onClick={() => call('connectors.forget').then((s) => (setState(s), setEnabled(false)), fail)}>
              Remove key
            </Btn>
          )}
        </div>
      </div>
    </>
  );
}

function Updates() {
  const version = useApp((s) => s.version);
  const update = useApp((s) => s.update);
  const checked = useApp((s) => s.updateChecked);
  const auto = useApp((s) => s.autoUpdates);
  const packaged = useApp((s) => s.packaged);
  const installed = useApp((s) => s.updateInstalled);
  const stage = useApp((s) => s.updateStage);
  const progress = useApp((s) => s.updateProgress);
  const updateError = useApp((s) => s.updateError);
  const working = stage === 'downloading' || stage === 'installing';
  const [busy, setBusy] = useState('');
  const [message, setMessage] = useState('');
  const check = async () => {
    setBusy('check');
    store.set({ updateError: '' });
    setMessage('');
    try {
      const found = await checkUpdates();
      if (!found) setMessage(`Papercraft ${version} is up to date. No newer release is published.`);
    } catch (error) {
      setMessage((error as Error).message);
    } finally {
      setBusy('');
    }
  };
  const updateDesktop = async () => {
    if (!update || working) return;
    const ready = stage === 'ready';
    setMessage('');
    store.set({ updateStage: ready ? 'installing' : 'downloading', updateProgress: 0, updateError: '' });
    try {
      await bridge.update(ready ? 'install' : 'download', update.version);
      if (!ready) store.set({ updateStage: 'ready' });
    } catch (error) {
      const reason = (error as Error).message.replace(/^Error invoking remote method 'pc:update': Error: /, '');
      store.set({ updateStage: 'idle', updateError: reason });
    }
  };
  const install = async () => {
    setBusy('install');
    setMessage('');
    try {
      await job('updates.install', { update });
      store.set({ updateInstalled: true, update });
      setMessage('Update installed. Restart to use it; Papercraft rebuilds the window first.');
    } catch (error) {
      setMessage((error as Error).message);
    } finally {
      setBusy('');
    }
  };
  return (
    <div className="card">
      <div className="row">
        <h3>Updates</h3>
        <span className="tiny">{checked ? `Last checked ${relativeTime(checked)}` : 'Not checked yet'}</span>
      </div>
      <span className="sub">
        Papercraft updates to published GitHub releases. Checks send no library, note or chat data.{' '}
        {packaged ? 'Download and verify the update here, then restart when you’re ready.' : 'Source checkouts fast-forward to the release tag with Git.'}
      </span>
      {update && (
        <>
          <div className="row">
            <b style={{ fontWeight: 580 }}>Papercraft {update.version} is available</b>
            <span className="tiny">
              {version} → {update.version}
            </span>
          </div>
          <div className="flex wrap">
            {update.installer ? (
              <Btn variant="primary" disabled={!!busy || working} onClick={updateDesktop}>
                {working && <Loader size={14} className="spin" />}
                {stage === 'downloading' && (progress ? `Downloading ${progress}%` : 'Downloading…')}
                {stage === 'installing' && 'Installing…'}
                {stage === 'idle' && 'Download update'}
                {stage === 'ready' && 'Install and restart'}
              </Btn>
            ) : installed ? (
              <Btn
                variant="primary"
                disabled={busy === 'restart'}
                onClick={() => {
                  setBusy('restart');
                  setMessage('Updating dependencies and rebuilding… Papercraft restarts when this finishes.');
                  bridge.relaunch({ rebuild: true }).catch((error) => {
                    setBusy('');
                    setMessage(`Rebuild failed: ${(error as Error).message}. Run npm run app in desktop/.`);
                  });
                }}
              >
                {busy === 'restart' && <Loader size={14} className="spin" />}
                Restart now
              </Btn>
            ) : (
              <Btn variant="primary" disabled={!!busy} onClick={install}>
                {busy === 'install' && <Loader size={14} className="spin" />}
                Install update
              </Btn>
            )}
            {!update.installer && (
              <>
                <Btn variant="outline" onClick={() => bridge.openExternal(update.url)}>
                  Release notes
                </Btn>
                <Btn variant="outline" onClick={() => bridge.openExternal(`https://github.com/aritroCoder/papercraft/compare/${update.current}...${update.target}`)}>
                  Review changes
                </Btn>
              </>
            )}
          </div>
        </>
      )}
      <div>
        <Btn variant="outline" disabled={!!busy || installed || stage !== 'idle'} onClick={check}>
          {busy === 'check' ? <Loader size={14} className="spin" /> : <RefreshCw size={14} />}
          Check for updates
        </Btn>
      </div>
      <label className="check">
        <input
          type="checkbox"
          checked={auto}
          onChange={(e) => {
            store.set({ autoUpdates: e.target.checked });
            savePref({ autoUpdates: e.target.checked });
          }}
        />
        Check automatically a few seconds after launch and every hour
      </label>
      {stage === 'ready' && <div className="notice">Download verified. Your system may ask for permission to install.</div>}
      {(message || updateError) && <div className="notice" role="status">{message || updateError}</div>}
    </div>
  );
}

function About() {
  const version = useApp((s) => s.version);
  const root = useApp((s) => s.root);
  const [paths, setPaths] = useState<{ dataDir: string }>({ dataDir: '' });
  useEffect(() => {
    call<{ dataDir: string }>('app.paths').then(setPaths);
  }, []);
  return (
    <>
      <div className="card">
        <h3>Papercraft</h3>
        <span className="sub">A quiet desktop library for research papers.</span>
        <div className="col" style={{ gap: 6, fontSize: 13 }}>
          <div>
            <b>Version</b> <span className="sub selectable">{version}</span>
          </div>
          <div>
            <b>Library folder</b> <span className="sub selectable">{root || 'None'}</span>
          </div>
          <div>
            <b>App data</b> <span className="sub selectable">{paths.dataDir}</span>
          </div>
        </div>
        <span className="tiny">Your PDFs stay where they are. Indexing and reading work offline.</span>
        <div>
          <Btn variant="outline" onClick={() => call('library.refresh', { force: true }).then(() => toast('Re-extracting all metadata…'), fail)}>
            Re-extract all metadata
          </Btn>
        </div>
      </div>
      <Updates />
    </>
  );
}

export function Settings() {
  const tab = useApp((s) => s.settingsTab);
  return (
    <>
      <div className="index" style={{ padding: '16px 8px' }}>
        {TABS.map(([name, Icon]) => (
          <Btn key={name} className={`nav ${tab === name ? 'active' : ''}`} onClick={() => store.set({ settingsTab: name })}>
            <Icon size={16} />
            {name}
          </Btn>
        ))}
      </div>
      <div className="scroll prefs">
        <div className="content col" style={{ gap: 18 }}>
          <h2>{tab}</h2>
          {tab === 'Appearance' && <Appearance />}
          {tab === 'Tags' && <Tags />}
          {tab === 'AI connections' && <Connections />}
          {tab === 'Connectors' && <Connectors />}
          {tab === 'Privacy & data' && <ResearchData />}
          {tab === 'About' && <About />}
        </div>
      </div>
    </>
  );
}
