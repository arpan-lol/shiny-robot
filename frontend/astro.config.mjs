import react from '@astrojs/react';
import { defineConfig } from 'astro/config';

// Match the local Uvicorn server when BACKEND_ORIGIN is unset.
const backendOrigin = process.env.BACKEND_ORIGIN ?? 'http://127.0.0.1:8000';
const apiProxy = { '/api/': backendOrigin };

function rewriteRunPage(server) {
  server.middlewares.use((request, _response, next) => {
    const url = new URL(request.url ?? '/', 'http://localhost');
    if (/^\/runs\/[\da-f]{8}(?:-[\da-f]{4}){3}-[\da-f]{12}\/?$/i.test(url.pathname)) {
      request.url = '/runs/detail/' + url.search;
    }
    next();
  });
}

export default defineConfig({
  integrations: [react()],
  vite: {
    ssr: { noExternal: ['maplibre-gl'] },
    plugins: [{
      name: 'scout-run-page',
      configureServer: rewriteRunPage,
      configurePreviewServer: rewriteRunPage,
    }],
    server: { proxy: apiProxy },
    preview: { proxy: apiProxy },
  },
});
