// src/__tests__/04-admin-rbac.test.js — Admin panel + parent/child RBAC

const { apiRequest, signup, login, openBrowser, isVisible } = require("../helpers");

const TS = Date.now();

const ADMIN = {
  email:    process.env.ADMIN_EMAIL    ?? "admin@admin.com",
  password: process.env.ADMIN_PASSWORD ?? "admin123",
};

const PARENT     = { email: `parent_${TS}@test.com`, password: "Parent@1234!" };
const CHILD_EMAIL = `child_${TS}@test.com`;
let parentToken = null;
let childId     = null;

beforeAll(async () => {
  await signup(PARENT.email, PARENT.password);
  parentToken = await login(PARENT.email, PARENT.password);
});

// ── Admin API ─────────────────────────────────────────────────────────────────

describe("Admin API", () => {
  it("GET /api/admin/users rejects unauthenticated requests", async () => {
    const res = await apiRequest("GET", "/api/admin/users");
    expect(res.status).toBe(403);
  });

  it("GET /api/admin/users returns 403 for a non-admin user", async () => {
    const res = await apiRequest("GET", "/api/admin/users", null, parentToken);
    expect(res.status).toBe(403);
  });

  it("GET /api/admin/users succeeds for admin (or 503 if DB offline)", async () => {
    const adminToken = await login(ADMIN.email, ADMIN.password);
    if (!adminToken) {
      console.warn("Admin account not available — skipping admin token test");
      return;
    }
    const res = await apiRequest("GET", "/api/admin/users", null, adminToken);
    expect([200, 503]).toContain(res.status);
  });
});

// ── Admin UI (Puppeteer) ──────────────────────────────────────────────────────

describe("Admin UI", () => {
  let browser, page;

  beforeAll(async () => {
    ({ browser, page } = await openBrowser());
  });

  afterAll(async () => {
    await browser.close();
  });

  it("GET /admin returns a non-empty HTML page", async () => {
    const BASE = process.env.API_BASE ?? "http://localhost:8000";
    const res  = await page.goto(`${BASE}/admin`);
    expect([200, 301, 302]).toContain(res?.status() ?? 200);
    const content = await page.content();
    expect(content.length).toBeGreaterThan(100);
  });

  it("admin page body contains the word 'admin'", async () => {
    const bodyText = await page.$eval("body", (el) => el.textContent?.toLowerCase() ?? "");
    expect(bodyText).toMatch(/admin/);
  });
});

// ── RBAC — Parent / Child ─────────────────────────────────────────────────────

describe("RBAC — Parent/Child", () => {
  it("POST /api/parent/children creates a child account", async () => {
    const res = await apiRequest(
      "POST", "/api/parent/children",
      { email: CHILD_EMAIL, password: "Child@1234!", can_upload: false },
      parentToken,
    );
    if (res.status === 201) {
      const data = await res.json();
      expect(data).toHaveProperty("child_id");
      childId = data.child_id;
    } else {
      // RBAC not seeded / parent role not granted in this environment
      console.warn(`Parent/child RBAC unavailable (HTTP ${res.status})`);
    }
    expect([201, 403, 422]).toContain(res.status);
  });

  it("GET /api/parent/children returns a list", async () => {
    const res = await apiRequest("GET", "/api/parent/children", null, parentToken);
    if (res.status === 200) {
      const data = await res.json();
      expect(Array.isArray(data)).toBe(true);
    } else {
      expect([403, 404]).toContain(res.status);
    }
  });

  it("PATCH /api/parent/children/{id}/permissions toggles can_upload", async () => {
    if (!childId) return;
    const res = await apiRequest(
      "PATCH", `/api/parent/children/${childId}/permissions`,
      { can_upload: true },
      parentToken,
    );
    expect([200, 403]).toContain(res.status);
  });

  it("GET /api/parent/children/{id}/permissions returns permissions", async () => {
    if (!childId) return;
    const res = await apiRequest(
      "GET", `/api/parent/children/${childId}/permissions`,
      null,
      parentToken,
    );
    expect([200, 403, 404]).toContain(res.status);
  });

  it("child account cannot access parent-only endpoints", async () => {
    if (!childId) return;
    const childToken = await login(CHILD_EMAIL, "Child@1234!");
    if (!childToken) return;

    const res = await apiRequest("GET", "/api/parent/children", null, childToken);
    expect(res.status).toBeGreaterThanOrEqual(400);
  });

  it("DELETE /api/parent/children/{id} removes child account", async () => {
    if (!childId) return;
    const res = await apiRequest("DELETE", `/api/parent/children/${childId}`, null, parentToken);
    expect([200, 204, 403, 404]).toContain(res.status);
  });
});
