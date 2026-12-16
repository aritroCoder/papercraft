// Vite with hot reload for the window, Electron pointed at it.
import { spawn } from 'node:child_process';
import { createServer } from 'vite';
import electron from 'electron';

const server = await createServer({ configFile: new URL('../vite.config.ts', import.meta.url).pathname });
await server.listen();
const url = server.resolvedUrls.local[0];
const child = spawn(electron, ['.', ...process.argv.slice(2)], {
  stdio: 'inherit',
  env: { ...process.env, PAPERCRAFT_DEV_SERVER: url },
});
child.on('exit', async (code) => {
  await server.close();
  process.exit(code ?? 0);
});
