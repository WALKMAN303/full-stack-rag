# Playwright Tests — RAG Chatbot

End-to-end tests covering authentication, chat, documents, admin, RBAC, and UI smoke testing.

---

## Directory structure

```
tests/playwright/
├── playwright.config.js        # Playwright configuration
├── helpers.js                  # Shared API/UI utilities
├── package.json
├── specs/
│   ├── 01-auth.spec.js         # Signup, login, JWT, UI auth flow
│   ├── 02-chat.spec.js         # Chat API, thread management, chat UI
│   ├── 03-documents.spec.js    # Document upload, sources API, history
│   ├── 04-admin-rbac.spec.js   # Admin panel, parent/child RBAC
│   └── 05-ui-smoke.spec.js     # Page loading, static assets, UI shell
└── README.md
```

---

## Prerequisites

| Requirement | Version |
|---|---|
| Node.js | ≥ 18 |
| RAG Chatbot server | Running on `http://localhost:8000` |
| MySQL / Chroma / Ollama | Running (optional — tests degrade gracefully without LLM) |

---

## Quick start

### 1. Install dependencies

```bash
cd tests/playwright
npm install
npx playwright install chromium
```

### 2. Start the RAG Chatbot server

In your project root (with your `.env` configured):

```bash
# Install Python deps
pip install -r requirements.txt

# Start FastAPI server
uvicorn api:app --host 0.0.0.0 --port 8000 --reload
```

### 3. Run all tests

```bash
npm test
```

---

## Run individual suites

```bash
npm run test:auth     # Authentication tests only
npm run test:chat     # Chat + thread tests only
npm run test:docs     # Document upload tests only
npm run test:admin    # Admin panel + RBAC tests only
npm run test:smoke    # UI smoke tests only
```

## Run a single spec file

```bash
npx playwright test specs/01-auth.spec.js
```

## Run headed (see the browser)

```bash
npm run test:headed
```

## Open the interactive UI

```bash
npm run test:ui
```

## View the HTML report after a run

```bash
npm run test:report
```

---

## Environment variables

| Variable | Default | Description |
|---|---|---|
| `API_BASE` | `http://localhost:8000` | Base URL of the API server |
| `ADMIN_EMAIL` | `admin@admin.com` | Admin account email |
| `ADMIN_PASSWORD` | `admin123` | Admin account password |

Set them inline or in a `.env` file:

```bash
API_BASE=http://localhost:8000 ADMIN_EMAIL=admin@admin.com npm test
```

---

## What each suite tests

### `01-auth.spec.js`
- `POST /api/auth/signup` — creates account, rejects duplicates
- `POST /api/auth/login` — returns JWT, rejects wrong password
- Protected endpoints reject missing/invalid token
- UI: overlay visible on load, toggle login ↔ sign-up, error on bad creds, successful login hides overlay

### `02-chat.spec.js`
- `POST /api/chat` — auth guard, empty question validation, answer shape
- `POST /api/chat/stream` — route exists
- Thread CRUD: create, list, get messages, rename, delete
- UI: chat input visible, page title, admin link

### `03-documents.spec.js`
- `GET /api/sources` — auth guard, returns list
- `POST /api/sources` — upload validation, PDF upload flow
- `DELETE /api/sources/{name}` — 4xx on missing file
- `GET/DELETE /api/history` and `GET /api/tokens`

### `04-admin-rbac.spec.js`
- Admin endpoints reject non-admin users
- Admin page renders
- Parent creates/lists child accounts
- Parent can toggle `can_upload` permission
- Child cannot access parent endpoints

### `05-ui-smoke.spec.js`
- All pages return 200
- No broken CSS/JS assets
- No JavaScript console errors
- Auth overlay UX (branding, toggle)
- Authenticated app shell renders correctly

---

## CI / GitHub Actions example

```yaml
# .github/workflows/playwright.yml
name: Playwright Tests
on: [push, pull_request]
jobs:
  test:
    runs-on: ubuntu-latest
    services:
      mysql:
        image: mysql:8
        env:
          MYSQL_ROOT_PASSWORD: root
          MYSQL_DATABASE: ragdb
        ports: ["3306:3306"]
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with: { python-version: "3.11" }
      - run: pip install -r requirements.txt
      - run: uvicorn api:app --port 8000 &
      - uses: actions/setup-node@v4
        with: { node-version: "20" }
      - run: cd tests/playwright && npm ci && npx playwright install --with-deps chromium
      - run: cd tests/playwright && npm test
      - uses: actions/upload-artifact@v4
        if: always()
        with:
          name: playwright-report
          path: tests/playwright/playwright-report/
```

---

## Notes

- Tests are **stateless** — each suite creates its own unique users using `Date.now()` suffixes.
- Tests **degrade gracefully** when Ollama / MySQL is offline: they assert on HTTP status ranges, not exact LLM responses.
- The `04-admin-rbac` suite requires an admin account seeded in the database. Adjust `ADMIN_EMAIL` / `ADMIN_PASSWORD` to match your setup.
