import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import path from 'path'

// The server serves the built files from server/web, so the build goes there. In development the API and agent socket are proxied.
export default defineConfig({
  plugins: [react()],
  resolve: {
    alias: {
    // Ensure react and react-dom share the same ReactSharedInternals instance.
    // Without this, Vite 8 bundles react twice (once for react, once transitively via react-dom),
    // creating two separate ReactSharedInternals objects so d.H stays null and useState crashes.
    'react': path.resolve(__dirname, 'node_modules/react'),
    'react-dom': path.resolve(__dirname, 'node_modules/react-dom'),
    // Same hazard for dnd-kit: without these, Vite 8 bundles @dnd-kit/core twice (once for the app,
    // once transitively via @dnd-kit/sortable), so useSortable reads a different DndContext instance
    // than the one the page renders and the drag handles never get their activation listeners.
    '@dnd-kit/core': path.resolve(__dirname, 'node_modules/@dnd-kit/core'),
    '@dnd-kit/sortable': path.resolve(__dirname, 'node_modules/@dnd-kit/sortable'),
    '@dnd-kit/utilities': path.resolve(__dirname, 'node_modules/@dnd-kit/utilities'),
    '@dnd-kit/accessibility': path.resolve(__dirname, 'node_modules/@dnd-kit/accessibility'),
    },
  },
  build: { outDir: '../server/web', emptyOutDir: true },
  server: { proxy: { '/api': 'http://127.0.0.1:8000', '/ws': { target: 'ws://127.0.0.1:8000', ws: true }, '/mcp': 'http://127.0.0.1:8000' } },
  test: { environment: 'node' },
})
