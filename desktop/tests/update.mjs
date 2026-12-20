import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import fs, { chmod, mkdir, mkdtemp, readFile, readdir, rm, stat, writeFile } from 'node:fs/promises';
import { once } from 'node:events';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import test from 'node:test';
import { download, install, restartAppImage, targetFor } from '../electron/update.cjs';

const version = '0.0.1-rc24';
const offer = { installer: true, tag: 'v' + version, version, url: 'https://example.org/ignore' };
const linux = { platform: 'linux', arch: 'x64', execPath: '/home/me/app/papercraft', env: {} };
const windows = { platform: 'win32', arch: 'x64' };
const mac = { platform: 'darwin', arch: 'arm64', execPath: '/Applications/Papercraft.app/Contents/MacOS/papercraft' };
const sha = (bytes) => createHash('sha256').update(bytes).digest('hex');

async function scratch(t) {
  const dir = await mkdtemp(join(tmpdir(), 'papercraft update-'));
  t.after(() => rm(dir, { recursive: true, force: true }));
  return dir;
}

test('selects the asset published by release.yml for each installation', () => {
  for (const [runtime, kind, suffix] of [
    [windows, 'nsis', 'windows-x64-setup.exe'],
    [mac, 'dmg', 'arm64.dmg'],
    [{ ...mac, arch: 'x64' }, 'dmg', 'x64.dmg'],
    [linux, 'tar', 'linux-x64.tar.gz'],
    [{ ...linux, execPath: '/opt/Papercraft/papercraft' }, 'deb', 'linux-amd64.deb'],
    [{ ...linux, env: { APPIMAGE: '/home/me/Paper.AppImage', APPDIR: '/home/me/app' } }, 'appimage', 'linux-x86_64.AppImage'],
  ]) {
    const target = targetFor(runtime, offer, version);
    assert.equal(target.kind, kind);
    assert.equal(target.name, `Papercraft-${version}-${suffix}`);
    assert.equal(target.base, `https://github.com/aritroCoder/papercraft/releases/download/v${version}/`);
  }
  assert.equal(targetFor(mac, offer, version).destination, '/Applications/Papercraft.app');
  assert.throws(() => targetFor({ ...mac, execPath: '/Volumes/Disk' + mac.execPath }, offer, version), /Applications/);
  assert.throws(() => targetFor({ ...linux, arch: 'arm64' }, offer, version), /platform/);
  assert.throws(() => targetFor(linux, null, version), /changed/);
  assert.throws(() => targetFor(linux, { ...offer, installer: false }, version), /changed/);
  assert.throws(() => targetFor(linux, offer, '1.0.0'), /changed/);
  assert.throws(() => targetFor(linux, { ...offer, tag: '../other' }, version), /changed/);
});

test('download follows GitHub redirects, reports progress and verifies again before running NSIS', async (t) => {
  const dir = await scratch(t);
  const target = targetFor(windows, offer, version);
  const bytes = 'installer';
  const redirect = 'https://release-assets.githubusercontent.com/file';
  t.mock.method(globalThis, 'fetch', async (url, options) => {
    assert.equal(options.redirect, 'manual');
    if (url === target.base + 'SHA256SUMS.txt') return new Response(`${sha(bytes)}  ${target.name}\n`);
    if (url === target.base + target.name) return Response.redirect(redirect);
    assert.equal(url, redirect);
    return new Response(bytes, { headers: { 'content-length': String(bytes.length) } });
  });
  const progress = [];
  const staged = await download(target, dir, (n) => progress.push(n));
  assert.equal(progress.at(-1), 100);
  assert.deepEqual(await install(staged), { execPath: staged.file, args: ['/S', '--updated', '--force-run'] });
  await writeFile(staged.file, 'changed');
  await assert.rejects(install(staged), /changed/);
});

test('rejects unexpected redirects, missing assets, ambiguous manifests and corrupt downloads', async (t) => {
  const target = targetFor(linux, offer, version);
  const dir = await scratch(t);
  const line = `${sha('original')}  ${target.name}\n`;
  let reply = Response.redirect('https://github.com.example.org/file');
  t.mock.method(globalThis, 'fetch', async (url) => url.endsWith('.txt') ? reply : new Response('wrong'));
  const attempt = () => download(target, dir, () => {});
  await assert.rejects(attempt(), /location/);
  reply = new Response(null, { status: 404 });
  await assert.rejects(attempt(), /not available/);
  reply = new Response(line + line);
  await assert.rejects(attempt(), /unique checksum/);
  reply = new Response(line.replace(target.name, target.name + '.other'));
  await assert.rejects(attempt(), /unique checksum/);
  reply = new Response(line);
  await assert.rejects(attempt(), /checksum mismatch/);
});

const linuxTest = process.platform === 'linux' ? test : test.skip;

linuxTest('AppImage keeps its filename, executable bit and restart arguments', async (t) => {
  const dir = await scratch(t);
  const file = join(dir, 'update');
  const destination = join(dir, 'Renamed.AppImage');
  await writeFile(destination, 'old');
  await writeFile(file, 'new');
  const options = await install({ kind: 'appimage', file, destination, digest: sha('new') });
  assert.equal(await readFile(destination, 'utf8'), 'new');
  assert.ok((await stat(destination)).mode & 0o100);
  assert.deepEqual(options, { execPath: destination, args: process.argv.slice(1) });
});

linuxTest('AppImage restart passes paths and arguments literally', async (t) => {
  const dir = await scratch(t);
  const execPath = join(dir, 'Papercraft (local).AppImage');
  const output = join(dir, 'saved args');
  const argument = '--data-dir=/tmp/a & b $HOME';
  await writeFile(execPath, '#!/bin/bash\nprintf %s "$2" > "$1"\n', { mode: 0o755 });
  const child = restartAppImage({ execPath, args: [output, argument] });
  const [status] = await once(child, 'exit');
  assert.equal(status, 0);
  assert.equal(await readFile(output, 'utf8'), argument);
});

test('Debian uses the system authorization prompt and reports cancellation', async (t) => {
  const file = join(await scratch(t), 'package.deb');
  await writeFile(file, 'deb');
  const staged = { kind: 'deb', file, digest: sha('deb') };
  const command = t.mock.fn();
  assert.deepEqual(await install(staged, command), {});
  assert.deepEqual(command.mock.calls[0].arguments, ['/usr/bin/pkexec', ['/usr/bin/dpkg', '--install', file]]);
  await assert.rejects(install(staged, () => { throw new Error('declined'); }), /administrator approval/);
});

test('macOS detaches the image on copy failure and replaces only a complete app', async (t) => {
  const dir = await scratch(t);
  const destination = join(dir, 'Papercraft.app');
  const file = join(dir, 'update.dmg');
  await mkdir(destination);
  await writeFile(join(destination, 'original'), 'old');
  await writeFile(file, 'dmg');
  const staged = { ...targetFor(mac, offer, version), file, destination, digest: sha('dmg') };
  const commands = [];
  let fail = true;
  const command = async (executable, args) => {
    commands.push(executable);
    if (executable.endsWith('/ditto')) {
      if (fail) throw new Error('copy failed');
      const resources = join(args[1], 'Contents', 'Resources');
      await mkdir(resources, { recursive: true });
      await writeFile(join(resources, 'app.asar'), 'new');
      await mkdir(join(args[1], 'Contents', 'MacOS'));
      await writeFile(join(args[1], 'Contents', 'MacOS', staged.executable), 'app', { mode: 0o755 });
    }
  };
  await assert.rejects(install(staged, command), /copy failed/);
  assert.deepEqual(commands, ['/usr/bin/hdiutil', '/usr/bin/ditto', '/usr/bin/hdiutil']);
  assert.equal(await readFile(join(destination, 'original'), 'utf8'), 'old');
  fail = false;
  await install(staged, command);
  assert.equal(await readFile(join(destination, 'Contents/Resources/app.asar'), 'utf8'), 'new');
});

test('installs from a real read-only disk image on macOS', { skip: process.platform !== 'darwin' }, async (t) => {
  const dir = await scratch(t);
  const destination = join(dir, 'Installed.app');
  const contents = join(dir, 'image', 'Papercraft.app', 'Contents');
  const file = join(dir, 'Papercraft.dmg');
  await mkdir(destination);
  await mkdir(join(contents, 'MacOS'), { recursive: true });
  await mkdir(join(contents, 'Resources'));
  await writeFile(join(contents, 'MacOS', 'papercraft'), '#!/bin/sh\n', { mode: 0o755 });
  await writeFile(join(contents, 'Resources', 'app.asar'), 'new');
  execFileSync('/usr/bin/hdiutil', ['create', '-srcfolder', join(dir, 'image'), '-format', 'UDZO', file]);
  await install({ ...targetFor(mac, offer, version), file, destination, digest: sha(await readFile(file)) });
  assert.equal(await readFile(join(destination, 'Contents/Resources/app.asar'), 'utf8'), 'new');
});

linuxTest('Linux archive preserves unrelated files and leaves a working installation on bad input', async (t) => {
  const dir = await scratch(t);
  const destination = join(dir, 'app');
  const file = join(dir, 'release.tar.gz');
  await mkdir(destination);
  await writeFile(join(destination, 'paper.pdf'), 'mine');
  await writeFile(join(destination, 'papercraft'), 'old');
  await mkdir(join(dir, 'package', 'resources'), { recursive: true });
  await writeFile(join(dir, 'package', 'papercraft'), 'new');
  await chmod(join(dir, 'package', 'papercraft'), 0o755);
  const apply = async () => {
    execFileSync('tar', ['-czf', file, '-C', dir, 'package']);
    return install({ kind: 'tar', file, destination, digest: sha(await readFile(file)) });
  };
  await assert.rejects(apply(), /app.asar/);
  assert.equal(await readFile(join(destination, 'papercraft'), 'utf8'), 'old');
  await writeFile(join(dir, 'package', 'resources', 'app.asar'), 'bundle');
  await mkdir(join(dir, 'package', 'resources', 'service'));
  await writeFile(join(dir, 'package', 'resources', 'service', 'papercraft-service'), 'service', { mode: 0o755 });
  // Fail midway through the swap, after the original executable has been moved.
  const rename = fs.rename;
  const fault = t.mock.method(fs, 'rename', async (from, to) => {
    if (to === join(destination, 'resources')) throw new Error('swap failed');
    return rename(from, to);
  });
  await assert.rejects(apply(), /swap failed/);
  fault.mock.restore();
  assert.equal(await readFile(join(destination, 'papercraft'), 'utf8'), 'old');
  await apply();
  assert.deepEqual((await readdir(destination)).sort(), ['paper.pdf', 'papercraft', 'resources']);
  assert.equal(await readFile(join(destination, 'papercraft'), 'utf8'), 'new');
  assert.equal(await readFile(join(destination, 'paper.pdf'), 'utf8'), 'mine');
});
