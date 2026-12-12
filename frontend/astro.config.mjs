import react from '@astrojs/react';
import { defineConfig } from 'astro/config';

// Match the local Uvicorn server when BACKEND_ORIGIN is unset.
const backendOrigin = process.env.BACKEND_ORIGIN ?? 'http://127.0.0.1:8000';

export default defineConfig({
  integrations: [react()],
  vite: {
    ssr: { noExternal: ['maplibre-gl'] },
    server: {
      proxy: { '/api/': backendOrigin },
    },
  },
});
