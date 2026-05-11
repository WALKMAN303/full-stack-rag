# Jest Tests — RAG Chatbot

The same test coverage as the Playwright suite, rewritten for **Jest + Puppeteer**.

---

## Directory structure

```
jest-tests/
├── package.json               # Jest config + npm scripts
├── src/
│   ├── helpers.js             # Shared API fetch + Puppeteer utilities
│   ├── globalSetup.js         # Server reachability check (runs once)
│   ├── globalTeardown.js      # Post-run cleanup hook
│   └── __tests__/
│       ├── 01-auth.test.js    # Signup, login, JWT, UI auth flow
│       ├── 02-chat.test.js    # Chat API, threads, chat UI
│       ├── 03-documents.test.js  # Upload, sources, history, tokens
│       ├── 04-admin-rbac.test.js # Admin panel, parent/child RBAC
│       └── 05-smoke.test.js   # Page loading, assets, overlay UX
└── README.md
```

---

## Key differences vs Playwright

| Playwright | Jest equivalent |
|---|---|
| `test(...)` | `it(...)` |
| `test.describe(...)` | `describe(...)` |
| `test.beforeAll(...)` | `beforeAll(...)` |
| `test.beforeEach(...)` | `beforeEach(...)` |
| `expect(locator).toBeVisible()` | `expect(await isVisible(page, selector)).toBe(true)` |
| `page.locator(sel).click()` | `page.click(sel)` |
| `expect(page).toHaveTitle(...)` | `expect(await page.title()).toMatch(...)` |
| `{ page }` fixture auto-injected | `openBrowser()` called manually in `beforeAll` |
| Browser managed by Playwright | Browser managed by Puppeteer |

---

## Prerequisites

| Requirement | Version |
|---|---|
| Node.js | ≥ 18 |
| RAG Chatbot server | Running on `http://localhost:8000` |
| MySQL / Chroma / Ollama | Optional — tests degrade gracefully |

---

## Quick start

### 1. Install dependencies

```bash
cd jest-tests
npm install
```

Puppeteer will automatically download a compatible Chromium binary during `npm install`.

### 2. Start the RAG Chatbot server

```bash
# From your project root (with .env configured)
pip install -r requirements.txt
uvicorn api:app --host 0.0.0.0 --port 8000 --reload
```

### 3. Run all tests

```bash
npm test
```

---

## Run individual suites

```bash
npm run test:auth      # 01-auth.test.js
npm run test:chat      # 02-chat.test.js
npm run test:docs      # 03-documents.test.js
npm run test:admin     # 04-admin-rbac.test.js
npm run test:smoke     # 05-smoke.test.js
```

## Run with verbose output

```bash
npm run test:verbose
```

## Run only API tests (no browser)

```bash
npm run test:api       # matches files with 'api' in the path — use describe name filter instead:
npx jest --runInBand -t "Auth API|Chat API|Sources"
```

## Generate a coverage report

```bash
npm run test:coverage
# Then open coverage/lcov-report/index.html
```

---

## Environment variables

| Variable | Default | Description |
|---|---|---|
| `API_BASE` | `http://localhost:8000` | Base URL of the FastAPI server |
| `ADMIN_EMAIL` | `admin@admin.com` | Admin account email |
| `ADMIN_PASSWORD` | `admin123` | Admin account password |

```bash
API_BASE=http://staging.example.com ADMIN_EMAIL=admin@me.com npm test
```

---

## What each suite tests

### `01-auth.test.js`
- `POST /api/auth/signup` — creates account, rejects duplicates
- `POST /api/auth/login` — returns JWT, rejects wrong password
- Protected endpoints reject missing/invalid token
- UI: overlay visible on load, toggle login ↔ sign-up, error on bad creds, successful login

### `02-chat.test.js`
- `POST /api/chat` — auth guard, empty question, answer shape
- `POST /api/chat/stream` and `/api/chat/agent` — routes exist
- Thread CRUD: list, create, get messages, rename, delete
- UI: chat input present, page title, admin link visible

### `03-documents.test.js`
- `GET /api/sources` — auth guard, returns array
- `POST /api/sources` — upload validation, minimal PDF upload
- `DELETE /api/sources/{name}` — 4xx on missing file
- `GET/DELETE /api/history` and `GET /api/tokens`

### `04-admin-rbac.test.js`
- Admin endpoints reject non-admin users
- Admin page renders HTML
- Parent creates/lists child accounts
- Parent toggles `can_upload`; child cannot access parent endpoints

### `05-smoke.test.js`
- All pages return 200, no 404 assets
- No JS console errors on load
- Auth overlay UX: branding, toggle login ↔ sign-up
- Authenticated shell: main-app visible, no broken images

---

## CI / GitHub Actions example

```yaml
name: Jest Tests
on: [push, pull_request]

jobs:
  test:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4

      - uses: actions/setup-python@v5
        with: { python-version: "3.11" }

      - name: Install Python deps & start server
        run: |
          pip install -r requirements.txt
          uvicorn api:app --port 8000 &
          sleep 3

      - uses: actions/setup-node@v4
        with: { node-version: "20" }

      - name: Install Jest + Puppeteer
        run: cd jest-tests && npm ci

      - name: Run Jest tests
        run: cd jest-tests && npm test

      - name: Upload coverage
        if: always()
        uses: actions/upload-artifact@v4
        with:
          name: jest-coverage
          path: jest-tests/coverage/
```
