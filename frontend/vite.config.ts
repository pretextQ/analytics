import { defineConfig, loadEnv } from 'vite'

export default defineConfig(({ mode }) => {
  const { LANSHU_API_PORT = '8000' } = loadEnv(mode, '.', 'LANSHU_')
  const proxy = { '/api': `http://127.0.0.1:${LANSHU_API_PORT}` }
  return {
    server: { host: '127.0.0.1', port: 5173, strictPort: true, proxy },
    preview: { host: '127.0.0.1', port: 4173, strictPort: true, proxy },
    build: {
      rollupOptions: {
        output: {
          manualChunks(id) {
            if (id.includes('/node_modules/echarts/') || id.includes('/node_modules/zrender/')) return 'charts'
          },
        },
      },
    },
  }
})
