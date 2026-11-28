import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// https://vite.dev/config/
// /api (REST and the voice WebSocket) is proxied to the Lazarus API (backend/).
const apiTarget = process.env.LAZARUS_API_URL ?? 'http://127.0.0.1:8000'

export default defineConfig({
  plugins: [react()],
  server: {
    proxy: {
      '/api': { target: apiTarget, ws: true },
    },
    // Bind-mounted sources (Docker on Windows/macOS) need polling for hot reload.
    watch: process.env.VITE_USE_POLLING ? { usePolling: true, interval: 300 } : undefined,
  },
})
