import { defineConfig } from 'vitest/config'
import react from '@vitejs/plugin-react'

const configuredApiPort = Number(process.env.GASTROMAS_E2E_API_PORT ?? 8000)
const apiPort = Number.isInteger(configuredApiPort) && configuredApiPort >= 1 && configuredApiPort <= 65_535
  ? configuredApiPort
  : 8000
const apiTarget = `http://127.0.0.1:${apiPort}`

export default defineConfig({
  plugins: [react()],
  server: {
    proxy: {
      '/api': {
        target: apiTarget,
      },
    },
  },
  preview: {
    proxy: {
      '/api': {
        target: apiTarget,
      },
    },
  },
  test: {
    environment: 'jsdom',
    setupFiles: './src/test/setup.ts',
    css: true,
    include: ['src/**/*.test.{ts,tsx}'],
  },
})
