import { defineConfig, devices } from '@playwright/test'
import { existsSync } from 'node:fs'
import { resolve } from 'node:path'
import { e2eWebServerCommand } from './src/config/e2ePreview'

function environmentPort(name: string, fallback: number): number {
  const raw = process.env[name]
  if (raw === undefined) return fallback
  const port = Number(raw)
  if (!Number.isInteger(port) || port < 1 || port > 65_535) {
    throw new Error(`${name} must be an integer TCP port`)
  }
  return port
}

const apiPort = environmentPort('GASTROMAS_E2E_API_PORT', 8000)
const webPort = environmentPort('GASTROMAS_E2E_WEB_PORT', 4173)

const projectPython = resolve('../backend/.venv/bin/python')
const environmentPython = process.env.VIRTUAL_ENV
  ? resolve(process.env.VIRTUAL_ENV, 'bin/python')
  : ''
let e2ePython = process.env.GASTROMAS_E2E_PYTHON
if (!e2ePython) {
  if (existsSync(projectPython)) e2ePython = projectPython
  else if (environmentPython && existsSync(environmentPython)) e2ePython = environmentPython
  else e2ePython = 'python3'
}

export default defineConfig({
  testDir: './e2e',
  timeout: 60_000,
  expect: { timeout: 8_000 },
  fullyParallel: false,
  reporter: [['line']],
  use: {
    baseURL: `http://127.0.0.1:${webPort}`,
    screenshot: 'only-on-failure',
    trace: 'retain-on-failure',
  },
  webServer: [
    {
      command: `${JSON.stringify(e2ePython)} e2e/run_api.py`,
      port: apiPort,
      reuseExistingServer: false,
      timeout: 120_000,
    },
    {
      command: e2eWebServerCommand(webPort),
      env: { VITE_GASTROMAS_REQUEST_TIMEOUT_MS: '2000' },
      port: webPort,
      reuseExistingServer: false,
      timeout: 120_000,
    },
  ],
  projects: [
    {
      name: 'api-desktop',
      testMatch: /.*(api-patient-doctor-flow|auth-and-field-isolation|concurrency-and-recovery)\.spec\.ts/,
      use: { ...devices['Desktop Chrome'], viewport: { width: 1440, height: 900 } },
    },
    {
      name: 'patient-mobile',
      testMatch: /.*responsive-visual\.spec\.ts/,
      use: { ...devices['Desktop Chrome'], viewport: { width: 375, height: 812 } },
    },
    {
      name: 'patient-tablet',
      testMatch: /.*responsive-visual\.spec\.ts/,
      use: { ...devices['Desktop Chrome'], viewport: { width: 768, height: 1024 } },
    },
    {
      name: 'patient-desktop',
      testMatch: /.*responsive-visual\.spec\.ts/,
      use: { ...devices['Desktop Chrome'], viewport: { width: 1440, height: 900 } },
    },
    {
      name: 'doctor-desktop',
      testMatch: /.*responsive-visual\.spec\.ts/,
      use: { ...devices['Desktop Chrome'], viewport: { width: 1440, height: 900 } },
    },
    {
      name: 'doctor-narrow',
      testMatch: /.*responsive-visual\.spec\.ts/,
      use: { ...devices['Desktop Chrome'], viewport: { width: 1024, height: 768 } },
    },
  ],
})
