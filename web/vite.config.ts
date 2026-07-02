/// <reference types="vitest/config" />
import react from '@vitejs/plugin-react';
import { defineConfig } from 'vite';

// Same-origin API: both the dev server and the static preview proxy the read
// api paths, so the app can fetch('/projects') in every mode. In compose the
// target is http://api:8000; local `npm run dev` falls back to localhost:8000.
const apiTarget = process.env.BRAIN_API_PROXY ?? 'http://localhost:8000';
const proxy = {
  '/projects': apiTarget,
  '/project': apiTarget,
};

export default defineConfig({
  plugins: [react()],
  server: { host: true, port: 3000, proxy },
  preview: { host: true, port: 3000, proxy },
  test: {
    environment: 'jsdom',
    globals: true,
    setupFiles: ['src/test/setup.ts'],
  },
});
