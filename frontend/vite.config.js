// vite.config.ts (or .js)
import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

export default defineConfig({
  plugins: [react()],
  server: {
    proxy: {
      // DRF + geocode + /api/routes/suggest etc.
      '/api':  { target: 'http://localhost:8000', changeOrigin: true },

      // Custom POIs app endpoints: /pois/near and /pois/along-route
      '/pois': { target: 'http://localhost:8000', changeOrigin: true },

      // OPTIONAL safety shim: if any old code still hits /routes/suggest,
      // rewrite it to /api/routes/suggest so you don't 404 while refactoring.
      // Comment this out once everything calls /api/routes/suggest.
      '/routes/suggest': {
        target: 'http://localhost:8000',
        changeOrigin: true,
        rewrite: (p) => p.replace(/^\/routes\/suggest/, '/api/routes/suggest'),
      },
    },
  },
})