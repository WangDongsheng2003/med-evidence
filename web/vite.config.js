import { defineConfig } from 'vite'

export default defineConfig({
  esbuild: { jsx: 'automatic' },
  build: {
    outDir: '../med_evidence/_web',
    emptyOutDir: true,
    rollupOptions: { output: { manualChunks: { react: ['react','react-dom/client'] } } },
  },
  server: {
    host: '127.0.0.1',
    proxy: { '^/(health|search|evidence|ask|agent|assistant|sessions|measure|segment|reports|documents|qa|ultrasound|vision)(/|[?]|$)': 'http://127.0.0.1:8000' },
  },
})
