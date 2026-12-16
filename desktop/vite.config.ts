import { defineConfig, type Plugin } from 'vite';
import react from '@vitejs/plugin-react';

// The dev server needs inline scripts for hot reload, so the policy applies to builds only.
const csp: Plugin = {
  name: 'papercraft-csp',
  apply: 'build',
  transformIndexHtml: () => [
    {
      tag: 'meta',
      attrs: {
        'http-equiv': 'Content-Security-Policy',
        content:
          "default-src 'self'; img-src 'self' data: blob: pcthumb:; style-src 'self' 'unsafe-inline'; " +
          "font-src 'self' data:; script-src 'self' 'wasm-unsafe-eval'; worker-src 'self' blob:; " +
          "connect-src 'self' data: blob:",
      },
      injectTo: 'head-prepend',
    },
  ],
};

export default defineConfig({
  base: './',
  plugins: [react(), csp],
  build: {
    target: 'chrome140',
    outDir: 'dist',
    emptyOutDir: true,
    chunkSizeWarningLimit: 2000,
  },
  server: { port: 5199, strictPort: true },
  // The reader loads lazily; prebundle its dependencies so opening a PDF never reloads the page.
  optimizeDeps: { include: ['pdfjs-dist', 'pdfjs-dist/web/pdf_viewer.mjs', 'markdown-it', 'katex'] },
});
