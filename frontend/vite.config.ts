import { defineConfig } from 'vitest/config'
import vue from '@vitejs/plugin-vue'

const apiTarget = process.env.SOFF_API_TARGET ?? 'http://127.0.0.1:8088'

export default defineConfig({
  plugins: [vue()],
  server: {
    host: '127.0.0.1',
    port: 5173,
    proxy: { '/api/v1': { target: apiTarget } },
  },
  preview: { proxy: { '/api/v1': { target: apiTarget } } },
  test: {
    environment: 'jsdom',
    include: ['src/**/*.test.ts'],
    setupFiles: ['src/__tests__/setup.ts'],
    coverage: {
      provider: 'v8',
      include: ['src/domain/**/*.ts', 'src/api/**/*.ts', 'src/composables/**/*.ts', 'src/features/**/*.ts'],
      exclude: ['src/**/*.test.ts', 'src/api/port.ts'],
      reporter: ['text', 'json-summary'],
    },
  },
})
