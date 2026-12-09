import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vitest/config'

// https://vite.dev/config/
export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    // `npm run dev` serves the page on port 5173; API calls are passed on to `mi serve`.
    proxy: { '/api': 'http://127.0.0.1:8000' },
  },
  build: {
    // The chart library (ECharts) is one chunk of about 510 kB, loaded only by pages with a chart.
    chunkSizeWarningLimit: 600,
  },
  test: {
    environment: 'jsdom',
    setupFiles: './src/test/setup.ts',
    css: false,
  },
})
