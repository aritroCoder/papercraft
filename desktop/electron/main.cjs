// Electron main process: one window, one Python service, and a narrow IPC bridge.
const { app, BrowserWindow, ipcMain, dialog, shell, protocol, net, Menu, nativeTheme, session } = require('electron');
const { spawn } = require('node:child_process');
const fs = require('node:fs');
const path = require('node:path');
const readline = require('node:readline');
const { pathToFileURL } = require('node:url');

const updater = require('./update.cjs');

const repo = path.resolve(__dirname, '..', '..');
const devServer = process.env.PAPERCRAFT_DEV_SERVER;
const dataDirArg = process.argv.find((a) => a.startsWith('--data-dir='))?.slice(11) || process.env.PAPERCRAFT_DATA_DIR;
const folderArg = process.argv.find((a) => a.startsWith('--folder='))?.slice(9);

const dist = path.join(__dirname, '..', 'dist');
const appOrigin = 'app://papercraft';

protocol.registerSchemesAsPrivileged([
  { scheme: 'app', privileges: { standard: true, secure: true, supportFetchAPI: true, corsEnabled: true, stream: true } },
  { scheme: 'pcthumb', privileges: { standard: true, secure: true, supportFetchAPI: true, corsEnabled: true } },
]);

// alphaXiv runs in its own persistent session; it never shares cookies or storage with Papercraft.
const alphaxivPartition = 'persist:alphaxiv';
const alphaxivHost = (url) => {
  try {
    const { protocol: scheme, hostname } = new URL(url);
    return scheme === 'https:' && (hostname === 'alphaxiv.org' || hostname.endsWith('.alphaxiv.org'));
  } catch {
    return false;
  }
};
const alphaxivPaperId = (url) => {
  try {
    if (!alphaxivHost(url)) return '';
    const match = /^\/(?:pdf|abs|overview)\/(\d{4}\.\d{4,5}|[a-z-]+(?:\.[a-z]{2})?\/\d{7})(?:v\d+)?\/?$/i.exec(
      new URL(url).pathname,
    );
    return match ? match[1].toLowerCase() : '';
  } catch {
    return '';
  }
};
const alphaxivAuthPath = (url) => {
  try {
    return (
      alphaxivHost(url) &&
      /^\/(?:signin|signup|login|logout|auth|oauth|sso|callback|api\/auth)(?:\/|$)/i.test(new URL(url).pathname)
    );
  } catch {
    return false;
  }
};
const alphaxivSignInPage = (url) => {
  try {
    return alphaxivHost(url) && /^\/(?:signin|signup|login)\/?$/i.test(new URL(url).pathname);
  } catch {
    return false;
  }
};
const samePaperOrAuth = (url, expectedId) =>
  !alphaxivSignInPage(url) && ((Boolean(expectedId) && alphaxivPaperId(url) === expectedId) || alphaxivAuthPath(url));
// Sign-in providers offered by alphaXiv. Their pages never load inside Papercraft.
const signInHost = (url) => {
  try {
    const { protocol: scheme, hostname } = new URL(url);
    return scheme === 'https:' && ['accounts.google.com', 'appleid.apple.com', 'huggingface.co'].includes(hostname);
  } catch {
    return false;
  }
};
const alphaxivGuests = new Set();
let alphaxivDark = false;

function colorGuest(guest) {
  try {
    if (!guest.debugger.isAttached()) guest.debugger.attach('1.3');
    guest.debugger.sendCommand('Emulation.setEmulatedMedia', {
      features: [{ name: 'prefers-color-scheme', value: alphaxivDark ? 'dark' : 'light' }],
    });
  } catch {
    // An open DevTools session owns the debugger; alphaXiv then keeps its own theme.
  }
}

function openOutside(url) {
  if (/^https?:\/\//.test(url)) shell.openExternal(url);
}

function configureAlphaxiv(guest) {
  alphaxivGuests.add(guest);
  guest.once('destroyed', () => alphaxivGuests.delete(guest));
  colorGuest(guest);
  let expectedId = alphaxivPaperId(guest.getURL());
  guest.on('did-start-navigation', (_event, url, _inPlace, isMainFrame) => {
    if (isMainFrame && !expectedId) expectedId = alphaxivPaperId(url);
  });
  // Only this paper stays in the tab. Signing in goes through Papercraft's alphaXiv connection,
  // which shares this session; everything else opens in the browser.
  // Only a click or key press in the tab opens sign-in, once per input, so a page can't keep
  // reopening the window. Navigating away consumes the page's own user activation, so it can't be asked.
  let lastInput = 0;
  guest.on('input-event', (_event, input) => {
    if (['mouseDown', 'keyDown', 'rawKeyDown'].includes(input.type)) lastInput = Date.now();
  });
  const signIn = (back) => {
    if (Date.now() - lastInput > 5000) return;
    lastInput = 0;
    // goBack() skips history entries added without a user gesture; the page's own back does not.
    if (back) guest.executeJavaScript('history.back()').catch(() => {});
    connectShared().catch((error) => win?.webContents.send('pc:event', { event: 'alphaxiv.error', data: error.message }));
  };
  const route = (url) => {
    if (signInHost(url) || alphaxivSignInPage(url)) signIn(false);
    else if (samePaperOrAuth(url, expectedId)) guest.loadURL(url);
    else openOutside(url);
  };
  guest.on('did-navigate-in-page', (_event, url, isMainFrame) => {
    if (isMainFrame && alphaxivSignInPage(url)) signIn(true);
  });
  guest.setWindowOpenHandler(({ url }) => {
    // Pages that open a blank window and then point it somewhere get a hidden window that is routed on first navigation.
    if (url === 'about:blank') return { action: 'allow', overrideBrowserWindowOptions: { show: false } };
    route(url);
    return { action: 'deny' };
  });
  guest.on('did-create-window', (popup) => {
    const contents = popup.webContents;
    contents.setWindowOpenHandler(({ url }) => (route(url), { action: 'deny' }));
    const leave = (event, url, isMainFrame = true) => {
      if (!isMainFrame || popup.isDestroyed()) return;
      event.preventDefault();
      route(url);
      popup.destroy();
    };
    contents.on('will-navigate', (event, url) => leave(event, url));
    contents.on('will-redirect', (event, url, _isInPlace, isMainFrame) => leave(event, url, isMainFrame));
    contents.on('did-start-navigation', (event, url, _isInPlace, isMainFrame) => {
      if (url !== 'about:blank') leave(event, url, isMainFrame);
    });
    setTimeout(() => popup.isDestroyed() || popup.destroy(), 30000);
  });
  guest.on('will-navigate', (event, url) => {
    if (samePaperOrAuth(url, expectedId)) return;
    event.preventDefault();
    route(url);
  });
  guest.on('will-redirect', (event, url, _isInPlace, isMainFrame) => {
    if (!isMainFrame || samePaperOrAuth(url, expectedId)) return;
    event.preventDefault();
    route(url);
  });
}

function prepareAlphaxivSession() {
  const ses = session.fromPartition(alphaxivPartition);
  const own = new RegExp(`\\s(?:Electron|${app.getName().replace(/[^\w-]/g, '')})/\\S+`, 'g');
  // Sign-in providers refuse embedded-browser user agents.
  ses.setUserAgent(ses.getUserAgent().replace(own, ''));
  const allowed = new Set(['clipboard-sanitized-write', 'fullscreen']);
  ses.setPermissionRequestHandler((_contents, permission, callback) => callback(allowed.has(permission)));
  ses.setPermissionCheckHandler((_contents, permission) => allowed.has(permission));
}

let win = null;
let backend = null;
let thumbDir = '';
let nextId = 1;
const pending = new Map();
let restarts = 0;

function serviceCommand() {
  if (app.isPackaged) {
    const name = process.platform === 'win32' ? 'papercraft-service.exe' : 'papercraft-service';
    return [path.join(process.resourcesPath, 'service', name)];
  }
  const module = ['-m', 'papercraft.backend'];
  if (process.env.PAPERCRAFT_PYTHON) return [process.env.PAPERCRAFT_PYTHON, ...module];
  const venv =
    process.platform === 'win32'
      ? path.join(repo, '.venv', 'Scripts', 'python.exe')
      : path.join(repo, '.venv', 'bin', 'python');
  if (fs.existsSync(venv)) return [venv, ...module];
  return ['uv', 'run', '--project', repo, 'python', ...module];
}

function startBackend() {
  const [command, ...args] = serviceCommand();
  if (dataDirArg) args.push('--data-dir', dataDirArg);
  backend = spawn(command, args, {
    cwd: app.isPackaged ? process.resourcesPath : repo,
    env: {
      ...process.env,
      PYTHONPATH: [path.join(repo, 'src'), process.env.PYTHONPATH].filter(Boolean).join(path.delimiter),
      PYTHONUNBUFFERED: '1',
      PYTHONUTF8: '1',
    },
    stdio: ['pipe', 'pipe', 'pipe'],
    windowsHide: true,
  });
  const child = backend;
  readline.createInterface({ input: child.stdout }).on('line', (line) => {
    let message;
    try {
      message = JSON.parse(line);
    } catch {
      return;
    }
    if (message.id !== undefined && pending.has(message.id)) {
      const { resolve } = pending.get(message.id);
      pending.delete(message.id);
      resolve(message);
    } else if (message.event) {
      if (message.event === 'ready') restarts = 0;
      win?.webContents.send('pc:event', message);
    }
  });
  child.stderr.on('data', (chunk) => process.stderr.write(chunk));
  child.on('exit', (code) => {
    if (backend !== child) return;
    backend = null;
    for (const [, { resolve }] of pending) resolve({ error: 'The Papercraft service stopped. Retrying…' });
    pending.clear();
    if (app.isQuitting) return;
    win?.webContents.send('pc:event', { event: 'backend.exit', data: { code } });
    if (restarts++ < 3) setTimeout(startBackend, 400 * restarts);
  });
}

function call(method, params = {}) {
  return new Promise((resolve) => {
    if (!backend) return resolve({ error: 'The Papercraft service is starting. Try again.' });
    const id = nextId++;
    pending.set(id, { resolve });
    backend.stdin.write(JSON.stringify({ id, method, params }) + '\n');
  });
}

function createWindow() {
  const mac = process.platform === 'darwin';
  win = new BrowserWindow({
    width: 1440,
    height: 920,
    minWidth: 900,
    minHeight: 600,
    show: false,
    backgroundColor: '#ffffff',
    title: 'Papercraft',
    icon: app.isPackaged ? path.join(process.resourcesPath, 'icon.png') : path.join(repo, 'assets', 'icon.png'),
    titleBarStyle: 'hidden',
    ...(mac
      ? { trafficLightPosition: { x: 18, y: 20 } }
      : { titleBarOverlay: { color: '#00000000', symbolColor: '#59616d', height: 56 } }),
    webPreferences: {
      preload: path.join(__dirname, 'preload.cjs'),
      contextIsolation: true,
      sandbox: true,
      spellcheck: true,
      backgroundThrottling: false,
      webviewTag: true,
    },
  });
  // The renderer may only embed alphaXiv, always with Papercraft's preload in a locked-down guest.
  win.webContents.on('will-attach-webview', (event, webPreferences, params) => {
    if (!alphaxivPaperId(params.src)) return event.preventDefault();
    delete webPreferences.preloadURL;
    webPreferences.preload = path.join(__dirname, 'alphaxiv.cjs');
    webPreferences.nodeIntegration = false;
    webPreferences.nodeIntegrationInSubFrames = false;
    webPreferences.contextIsolation = true;
    webPreferences.sandbox = true;
    webPreferences.webSecurity = true;
    webPreferences.partition = alphaxivPartition;
  });
  win.webContents.on('did-attach-webview', (_event, guest) => configureAlphaxiv(guest));
  win.once('ready-to-show', () => win.show());
  // Debounced note, chat and annotation-draft writes finish before the window goes away.
  let flushed = false;
  let flushing = false;
  win.on('close', (event) => {
    if (installing) return event.preventDefault();
    if (flushed || win.webContents.isCrashed()) return;
    event.preventDefault();
    if (flushing) return;
    flushing = true;
    const finish = () => {
      if (flushed) return;
      flushed = true;
      clearTimeout(timer);
      if (app.isQuitting) app.quit();
      else win.close();
    };
    const timer = setTimeout(finish, 3000);
    ipcMain.once('pc:flushed', finish);
    win.webContents.send('pc:flush');
  });
  win.webContents.setWindowOpenHandler(({ url }) => {
    if (/^https?:/.test(url)) shell.openExternal(url);
    return { action: 'deny' };
  });
  win.webContents.on('will-navigate', (event, url) => {
    if (!url.startsWith(devServer || appOrigin)) {
      event.preventDefault();
      if (/^https?:/.test(url)) shell.openExternal(url);
    }
  });
  win.loadURL(devServer || `${appOrigin}/index.html`);
}

function pdfPath(file) {
  const resolved = path.resolve(String(file));
  if (path.extname(resolved).toLowerCase() !== '.pdf') throw new Error('Only PDF files can be opened.');
  return resolved;
}

// The sign-in window shares the tab's session, so one sign-in serves both. Only the sign-in flow
// stays here: alphaXiv's site navigation is hidden, other sites open in the browser, and a page
// that dropped the authorization request starts it again.
function openAuthorization(url, redirect, fail) {
  const popup = new BrowserWindow({
    parent: win, width: 580, height: 740, autoHideMenuBar: true, title: 'Sign in to alphaXiv for Papercraft',
    webPreferences: {
      partition: alphaxivPartition, preload: path.join(__dirname, 'alphaxiv.cjs'),
      sandbox: true, contextIsolation: true, nodeIntegration: false,
    },
  });
  const contents = popup.webContents;
  popup.on('page-title-updated', (event) => event.preventDefault());
  contents.on('dom-ready', () => contents.insertCSS('nav[aria-label="Main"] { display: none !important; }'));
  let restarts = 0;
  const restart = (target) => {
    if (!alphaxivHost(target) || new URL(target).searchParams.has('client_id')) return;
    if (++restarts > 3) fail(new Error('alphaXiv could not finish signing in. Try again.'));
    else contents.loadURL(url);
  };
  // The callback carries the authorization code, so it never leaves Papercraft. Google, Apple and
  // Hugging Face refuse sign-in inside apps, and the tab can't use a browser sign-in.
  const leave = (target) => target.startsWith(redirect) || signInHost(target) || openOutside(target);
  const guard = (event, target) => {
    if (alphaxivHost(target) || target.startsWith(redirect + '?')) return;
    event.preventDefault();
    leave(target);
  };
  contents.setWindowOpenHandler(({ url: target }) => (leave(target), { action: 'deny' }));
  contents.on('will-navigate', guard);
  contents.on('will-redirect', (event, target, _inPlace, main) => main && guard(event, target));
  contents.on('did-navigate', (_event, target) => restart(target));
  contents.on('did-navigate-in-page', (_event, target, main) => main && restart(target));
  // -3 is ERR_ABORTED: a newer navigation, such as a page redirect, replaced this one.
  contents.on('did-fail-load', (_event, code, _text, _url, main) => {
    if (main && code !== -3) fail(new Error('Could not load alphaXiv. Check your connection and try again.'));
  });
  popup.once('closed', () => fail(new Error('Cancelled')));
  popup.loadURL(url).catch(() => {});
  return () => { if (!popup.isDestroyed()) popup.destroy(); };
}

let discovery;
function alphaxiv(action, params = {}) {
  discovery ??= require('./discovery.cjs').createDiscovery(
    path.join(app.getPath('userData'), 'alphaxiv.oauth'), require('electron').safeStorage, openAuthorization,
  );
  return discovery(action, params);
}

// One sign-in in the alphaXiv session serves both the tab and Papercraft's connection.
let sharedSignIn = null;
function connectShared() {
  sharedSignIn ??= alphaxiv('connect')
    .then((result) => {
      alphaxivGuests.forEach((guest) => guest.reload());
      win?.webContents.send('pc:event', { event: 'alphaxiv.connected' });
      return result;
    })
    .finally(() => { sharedSignIn = null; });
  return sharedSignIn;
}

ipcMain.handle('pc:call', async (event, method, params) => {
  if (!method.startsWith('alphaxiv.')) return call(method, params);
  if (event.senderFrame !== win?.webContents.mainFrame) return { error: 'Unavailable' };
  try {
    const action = method.slice('alphaxiv.'.length);
    const result = action === 'connect' ? await connectShared() : await alphaxiv(action, params || {});
    if (action === 'disconnect') {
      await session.fromPartition(alphaxivPartition).clearStorageData({ storages: ['cookies'] });
      alphaxivGuests.forEach((guest) => guest.reload());
    }
    return { result };
  } catch (error) {
    return { error: error.message };
  }
});
ipcMain.handle('pc:readPdf', async (_event, file) => {
  const data = await fs.promises.readFile(pdfPath(file));
  return new Uint8Array(data.buffer, data.byteOffset, data.byteLength);
});
ipcMain.handle('pc:chooseFolder', async (_event, current, title = 'Choose your research papers folder') => {
  const result = await dialog.showOpenDialog(win, {
    title,
    defaultPath: current || app.getPath('documents'),
    properties: ['openDirectory', 'createDirectory'],
  });
  return result.canceled ? null : result.filePaths[0];
});
ipcMain.handle('pc:choosePdfs', async (_event, { multiple = true, title = 'Choose PDFs', defaultPath } = {}) => {
  const result = await dialog.showOpenDialog(win, {
    title,
    defaultPath,
    filters: [{ name: 'PDF documents', extensions: ['pdf'] }],
    properties: multiple ? ['openFile', 'multiSelections'] : ['openFile'],
  });
  return result.canceled ? [] : result.filePaths;
});
ipcMain.handle('pc:saveFile', async (_event, { title, defaultPath, extension, name }) => {
  const result = await dialog.showSaveDialog(win, {
    title,
    defaultPath,
    filters: [{ name, extensions: [extension] }],
  });
  return result.canceled ? null : result.filePath;
});
ipcMain.handle('pc:openExternal', (_event, url) => {
  if (/^https?:\/\//.test(url)) return shell.openExternal(url);
});
ipcMain.handle('pc:showItem', (_event, file) => shell.showItemInFolder(path.resolve(String(file))));
ipcMain.handle('pc:theme', (_event, { background, symbol, dark }) => {
  alphaxivDark = Boolean(dark);
  alphaxivGuests.forEach(colorGuest);
  if (!win || process.platform === 'darwin') return;
  try {
    win.setTitleBarOverlay({ color: background, symbolColor: symbol, height: 56 });
  } catch {
    // Older window managers may not support overlay updates.
  }
});
ipcMain.handle('pc:startFolder', () => folderArg || null);
ipcMain.handle('pc:printPdf', async (_event, { title, defaultPath }) => {
  const choice = await dialog.showSaveDialog(win, {
    title: 'Export note as PDF',
    defaultPath,
    filters: [{ name: 'PDF document', extensions: ['pdf'] }],
  });
  if (choice.canceled || !choice.filePath) return null;
  const pdf = await win.webContents.printToPDF({
    pageSize: 'A4',
    printBackground: true,
    margins: { top: 0.59, bottom: 0.59, left: 0.59, right: 0.59 },
    generateDocumentOutline: false,
  });
  await fs.promises.writeFile(choice.filePath, pdf);
  return choice.filePath;
});
ipcMain.handle('pc:appInfo', () => ({ packaged: app.isPackaged, version: app.getVersion() }));

let updateBusy = false;
let installing = false;
let stagedUpdate = null;
const updateDir = () => path.join(app.getPath('userData'), 'installer-cache');

ipcMain.handle('pc:update', async (event, action, version) => {
  if (!app.isPackaged || event.senderFrame !== win?.webContents.mainFrame || updateBusy || app.isQuitting) {
    throw new Error('The desktop updater is unavailable or already busy.');
  }
  updateBusy = true;
  try {
    if (action === 'download') {
      const { result, error } = await call('updates.offer');
      if (error) throw new Error(error);
      const target = updater.targetFor(process, result, version);
      await fs.promises.mkdir(updateDir(), { recursive: true, mode: 0o700 });
      const directory = await fs.promises.mkdtemp(path.join(updateDir(), 'download-'));
      stagedUpdate = await updater.download(target, directory, (percent) => {
        win?.webContents.send('pc:event', { event: 'updates.progress', data: percent });
      });
    } else if (action === 'install' && stagedUpdate && stagedUpdate.version === version) {
      installing = true;
      const options = await updater.install(stagedUpdate);
      if (stagedUpdate.kind === 'appimage') {
        app.once('will-quit', () => {
          app.releaseSingleInstanceLock();
          updater.restartAppImage(options).unref();
        });
      } else if (app.relaunch(options) === false) {
        throw new Error(stagedUpdate.kind === 'nsis'
          ? 'Could not start the Windows installer. Try again.'
          : 'Update installed. Close and reopen Papercraft to finish.');
      }
      installing = false;
      app.quit();
    } else {
      throw new Error('Download the update again before installing.');
    }
  } catch (error) {
    installing = false;
    stagedUpdate = null;
    await fs.promises.rm(updateDir(), { recursive: true, force: true }).catch(() => {});
    if (['EACCES', 'EPERM', 'EROFS'].includes(error.code)) {
      throw new Error('Papercraft needs write access to its installation folder to update.');
    }
    if (error.name === 'TimeoutError' || error.message === 'fetch failed') {
      throw new Error('Update download failed. Check your connection and try again.');
    }
    if (error.code === 'ENOSPC') throw new Error('Free up disk space and try the update again.');
    throw error;
  } finally {
    updateBusy = false;
  }
});

ipcMain.handle('pc:relaunch', async (_event, { rebuild }) => {
  // A source checkout that pulled new commits needs fresh dependencies and a fresh build.
  if (rebuild && !app.isPackaged) {
    const run = (command, args, cwd) =>
      new Promise((resolve, reject) => {
        const child = spawn(command, args, { cwd, stdio: 'inherit', shell: process.platform === 'win32' });
        child.on('exit', (code) => (code ? reject(new Error(`${command} ${args.join(' ')} failed`)) : resolve()));
        child.on('error', reject);
      });
    try {
      await run('uv', ['sync', '--locked'], repo);
    } catch {
      // Without uv, the existing environment is used.
    }
    const npm = process.platform === 'win32' ? 'npm.cmd' : 'npm';
    await run(npm, ['install', '--no-audit', '--no-fund'], path.join(repo, 'desktop'));
    await run(npm, ['run', 'build'], path.join(repo, 'desktop'));
  }
  app.relaunch();
  app.quit();
});

app.on('second-instance', () => {
  if (win) {
    if (win.isMinimized()) win.restore();
    win.focus();
  }
});

if (!app.requestSingleInstanceLock() && !dataDirArg) {
  app.quit();
} else {
  app.whenReady().then(async () => {
    // Includes interrupted downloads and the previous Windows setup executable.
    if (app.isPackaged) await fs.promises.rm(updateDir(), { recursive: true, force: true }).catch(() => {});
    nativeTheme.themeSource = 'light';
    Menu.setApplicationMenu(
      process.platform === 'darwin'
        ? Menu.buildFromTemplate([{ role: 'appMenu' }, { role: 'editMenu' }, { role: 'windowMenu' }])
        : null,
    );
    startBackend();
    prepareAlphaxivSession();
    protocol.handle('app', (request) => {
      const { host, pathname } = new URL(request.url);
      const file = path.normalize(path.join(dist, decodeURIComponent(pathname)));
      if (host !== 'papercraft' || !file.startsWith(dist + path.sep)) return new Response('', { status: 404 });
      return net.fetch(pathToFileURL(file).toString());
    });
    protocol.handle('pcthumb', (request) => {
      const name = path.basename(new URL(request.url).pathname);
      if (!thumbDir || !/^[0-9a-f]{20}\.jpg$/.test(name)) return new Response('', { status: 404 });
      return net.fetch(pathToFileURL(path.join(thumbDir, name)).toString());
    });
    call('app.paths').then((reply) => {
      thumbDir = reply.result?.thumbDir || '';
    });
    createWindow();
    if (devServer) win.webContents.on('before-input-event', (_e, input) => {
      if (input.type === 'keyDown' && input.key === 'F12') win.webContents.toggleDevTools();
    });
  });
}

app.on('before-quit', (event) => {
  if (installing) return event.preventDefault();
  app.isQuitting = true;
});
app.on('will-quit', () => {
  if (backend) {
    backend.stdin.end();
    const child = backend;
    setTimeout(() => child.kill(), 1500).unref();
  }
});
app.on('window-all-closed', () => app.quit());
