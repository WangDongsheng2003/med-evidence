import { defineConfig } from 'vite'

export default defineConfig({
  esbuild: { jsx: 'automatic' },
  build: { outDir: '../med_evidence/_web', emptyOutDir: true },
  server: {
    host: '127.0.0.1',
    proxy: { '^/(health|search|evidence|ask|agent|sessions|measure|segment|reports|documents|qa)(/|$)': 'http://127.0.0.1:8000' },
  },
})
