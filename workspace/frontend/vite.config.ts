import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// https://vite.dev/config/
export default defineConfig({
  plugins: [react()],
  server: {
    // dev 代理：前端 fetch('/api/...') 全部转发到本地 FastAPI，
    // 生产同域部署时无需代理、免 CORS（frontend-design.md §6）
    proxy: {
      '/api': {
        target: 'http://127.0.0.1:8000',
        changeOrigin: true,
      },
    },
  },
})
