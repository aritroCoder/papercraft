// Packaged updates use the same release assets and SHA256SUMS.txt as manual installs.
const { createHash } = require('node:crypto');
const { createReadStream, createWriteStream, promises: fs } = require(process.versions.electron ? 'original-fs' : 'node:fs');
const path = require('node:path');
const { pipeline } = require('node:stream/promises');
const { execFile, spawn } = require('node:child_process');
const run = require('node:util').promisify(execFile);

const releases = 'https://github.com/aritroCoder/papercraft/releases/download';

function targetFor({ platform, arch, execPath, env }, offer, version) {
  // The service checks the release channel and version order. Never take a URL or path from IPC.
  if (
    !offer?.installer ||
    offer.version !== version ||
    !/^\d+\.\d+\.\d+(?:-rc\d+)?$/.test(version) ||
    offer.tag !== 'v' + version
  ) {
    throw new Error('The available update changed. Check for updates again.');
  }
  const target = (kind, suffix, destination) => ({
    kind,
    version,
    destination,
    name: `Papercraft-${version}-${suffix}`,
    base: `${releases}/${offer.tag}/`,
  });
  if (platform === 'win32' && arch === 'x64') return target('nsis', 'windows-x64-setup.exe');
  if (platform === 'darwin' && ['arm64', 'x64'].includes(arch)) {
    const bundle = path.posix.resolve(execPath, '../../..');
    if (!bundle.endsWith('.app') || bundle.includes('/AppTranslocation/') || bundle.startsWith('/Volumes/')) {
      throw new Error('Move Papercraft to Applications and launch it there before updating.');
    }
    return { ...target('dmg', `${arch}.dmg`, bundle), executable: path.posix.basename(execPath) };
  }
  if (platform === 'linux' && arch === 'x64') {
    if (env.APPIMAGE && env.APPDIR && execPath.startsWith(env.APPDIR + '/')) {
      return target('appimage', 'linux-x86_64.AppImage', env.APPIMAGE);
    }
    // electron-builder installs the .deb here. Extracted archives can live anywhere else.
    if (execPath === '/opt/Papercraft/papercraft') return target('deb', 'linux-amd64.deb');
    return target('tar', 'linux-x64.tar.gz', path.posix.dirname(execPath));
  }
  throw new Error('No Papercraft installer is published for this platform.');
}

async function asset(url, signal) {
  for (let redirects = 0; redirects <= 4; redirects++) {
    const response = await fetch(url, { redirect: 'manual', signal });
    if (response.status === 200 && response.body) return response;
    await response.body?.cancel();
    if (response.status === 404) throw new Error('The release files are not available yet. Try again later.');
    const location = response.headers.get('location');
    if (response.status < 300 || response.status >= 400 || !location) {
      throw new Error(`GitHub could not provide the update (HTTP ${response.status}).`);
    }
    const next = new URL(location, url);
    if (next.protocol !== 'https:' || !(next.hostname === 'github.com' || next.hostname.endsWith('.githubusercontent.com'))) {
      throw new Error('Unexpected release download location.');
    }
    url = next.href;
  }
  throw new Error('Too many redirects downloading the update.');
}

async function download(target, directory, progress) {
  const { base, name } = target;
  const manifest = await asset(base + 'SHA256SUMS.txt', AbortSignal.timeout(30000));
  const matches = (await manifest.text()).split(/\r?\n/)
    .map((line) => /^([a-f0-9]{64}) [ *](.+)$/.exec(line))
    .filter((match) => match?.[2] === name);
  if (matches.length !== 1) throw new Error('The release is missing a unique checksum for this installer.');
  const digest = matches[0][1];
  const response = await asset(base + name, AbortSignal.timeout(30 * 60 * 1000));
  const file = path.join(directory, name);
  const size = Number(response.headers.get('content-length'));
  const hash = createHash('sha256');
  let received = 0;
  let last = -1;
  await pipeline(response.body, async function* (chunks) {
    for await (const chunk of chunks) {
      hash.update(chunk);
      received += chunk.length;
      const percent = size ? Math.min(100, Math.floor(100 * received / size)) : 0;
      if (percent !== last) progress(percent);
      last = percent;
      yield chunk;
    }
  }, createWriteStream(file, { flags: 'wx', mode: 0o600 }));
  if (!received || hash.digest('hex') !== digest) throw new Error('Update checksum mismatch. Download the update again.');
  return { ...target, digest, file };
}

// Rename only after staging on the destination volume. For archives replace the shipped
// entries, never the whole extraction directory, which might also contain user files.
async function replaceEntries(staging, destination, names) {
  const backup = path.join(staging, '.previous');
  await fs.mkdir(backup);
  const changes = [];
  try {
    for (const name of names) {
      const current = path.join(destination, name);
      const previous = path.join(backup, name);
      let exists = true;
      try {
        await fs.rename(current, previous);
      } catch (error) {
        if (error.code !== 'ENOENT') throw error;
        exists = false;
      }
      changes.push({ current, previous, exists, name });
      await fs.rename(path.join(staging, name), current);
    }
  } catch (error) {
    for (const { current, previous, exists, name } of changes.reverse()) {
      await fs.rename(current, path.join(staging, name)).catch((e) => { if (e.code !== 'ENOENT') throw e; });
      if (exists) await fs.rename(previous, current);
    }
    throw error;
  }
}

async function installBundle({ destination, executable, file }, staging, command) {
  const mount = path.join(staging, 'volume');
  const name = path.basename(destination);
  const bundle = path.join(staging, name);
  await command('/usr/bin/hdiutil', ['attach', '-readonly', '-nobrowse', '-mountpoint', mount, file]);
  try {
    await command('/usr/bin/ditto', [path.join(mount, 'Papercraft.app'), bundle]);
    await fs.access(path.join(bundle, 'Contents', 'Resources', 'app.asar'));
    await fs.access(path.join(bundle, 'Contents', 'MacOS', executable), fs.constants.X_OK);
  } finally {
    await command('/usr/bin/hdiutil', ['detach', mount]);
  }
  await replaceEntries(staging, path.dirname(destination), [name]);
}

async function install(staged, command = run) {
  const { kind, destination, file, digest } = staged;
  // The download may have sat on disk while the user continued working.
  const hash = createHash('sha256');
  for await (const chunk of createReadStream(file)) hash.update(chunk);
  if (hash.digest('hex') !== digest) throw new Error('The downloaded update changed. Download it again.');

  // Electron runs the NSIS installer after shutdown. It remembers the original install path.
  if (kind === 'nsis') return { execPath: file, args: ['/S', '--updated', '--force-run'] };
  if (kind === 'deb') {
    try {
      await command('/usr/bin/pkexec', ['/usr/bin/dpkg', '--install', file]);
    } catch (error) {
      if (error.code === 'ENOENT') throw new Error('Install polkit (pkexec) to authorize Debian package updates.');
      throw new Error('Could not install the Debian package. Check administrator approval and package manager availability.');
    }
    return {};
  }

  const root = kind === 'tar' ? destination : path.dirname(destination);
  const staging = await fs.mkdtemp(path.join(root, '.papercraft-update-'));
  let cleanup = true;
  try {
    if (kind === 'appimage') {
      const next = path.join(staging, 'Papercraft.AppImage');
      await fs.copyFile(file, next);
      await fs.chmod(next, 0o755);
      await fs.rename(next, destination);
      return { execPath: destination, args: process.argv.slice(1) };
    }
    if (kind === 'dmg') {
      await installBundle(staged, staging, command);
    } else if (kind === 'tar') {
      await command('/usr/bin/tar', ['-xzf', file, '--strip-components=1', '--no-same-owner', '-C', staging]);
      await fs.access(path.join(staging, 'papercraft'), fs.constants.X_OK);
      await fs.access(path.join(staging, 'resources', 'app.asar'));
      await fs.access(path.join(staging, 'resources', 'service', 'papercraft-service'), fs.constants.X_OK);
      await replaceEntries(staging, destination, await fs.readdir(staging));
    }
    return {};
  } catch (error) {
    // A failed rollback or detach must never cause removal of the backup or a mounted volume.
    if (await fs.stat(path.join(staging, 'volume')).catch(() => null)) cleanup = false;
    const previous = await fs.readdir(path.join(staging, '.previous')).catch((e) => e.code === 'ENOENT' ? [] : null);
    if (!previous || previous.length) {
      cleanup = false;
      throw new Error(`Could not restore the previous installation. Its backup is in ${staging}.`);
    }
    throw error;
  } finally {
    if (cleanup) await fs.rm(staging, { recursive: true, force: true }).catch(() => {});
  }
}

// Electron's relaunch helper lives on the outgoing FUSE mount. Bash is already
// required by AppRun. Close inherited Chromium descriptors so that the old
// mount and sockets are released. Paths and arguments are passed as data.
function restartAppImage({ execPath, args }) {
  const script = `
    unset APPDIR APPIMAGE
    for file in /proc/self/fd/*; do
      fd=\${file##*/}
      if (( fd > 2 )); then exec {fd}>&-; fi
    done
    exec "$@"
  `;
  const child = spawn('/bin/bash', ['-c', script, 'papercraft', execPath, ...args], {
    detached: true,
    stdio: 'ignore',
  });
  child.on('error', (error) => console.error('Could not reopen the AppImage', error));
  return child;
}

module.exports = { targetFor, download, install, restartAppImage };
