export function e2eWebServerCommand(webPort: number): string {
  return `npm run build -- --outDir .e2e-dist && npm run preview -- --outDir .e2e-dist --host 127.0.0.1 --port ${webPort}`
}
