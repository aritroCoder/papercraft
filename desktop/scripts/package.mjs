// Build an installer for this operating system: frozen Python service, window bundle, Electron.
import { spawnSync } from 'node:child_process';
import { readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const desktop = join(dirname(fileURLToPath(import.meta.url)), '..');
const repo = join(desktop, '..');
const windows = process.platform === 'win32';

function run(command, args, cwd) {
  console.log(`\n> ${command} ${args.join(' ')}`);
  const result = spawnSync(command, args, { cwd, stdio: 'inherit', shell: windows });
  if (result.status !== 0) process.exit(result.status ?? 1);
}

const version = /^version\s*=\s*"([^"]+)"/m.exec(readFileSync(join(repo, 'pyproject.toml'), 'utf8'))[1];
run('uv', ['sync', '--group', 'build'], repo);
run('uv', ['run', '--group', 'build', 'python', 'scripts/build_service.py'], repo);
run(windows ? 'npm.cmd' : 'npm', ['run', 'build'], desktop);
run(windows ? 'npx.cmd' : 'npx', ['electron-builder', '--publish', 'never', `-c.extraMetadata.version=${version}`, ...process.argv.slice(2)], desktop);
console.log(`\nInstallers are in ${join(desktop, 'release')}`);
