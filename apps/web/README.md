# apps/web

Next.js 16 · React 19 · TypeScript (strict) · Tailwind CSS 4 · TanStack Query. The RAGZentro AI workspace UI in the Midnight Liquid Glass style.

```bash
npm ci
npm run dev                 # http://localhost:3000 (expects the api-gateway at RAGZ_API_URL, default http://localhost:8080)
npm run lint && npm run typecheck && npm test
npm run build && npm start  # production (standalone) server
npm run test:e2e            # Playwright; set PW_CHANNEL=chrome to use an installed Chrome
```
The browser talks only to this app's `/api/*` routes (backend-for-frontend); the gateway URL stays server-side.
See `AGENTS.md`: this Next.js version has APIs that differ from older docs.
