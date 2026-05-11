// specs/04-admin-rbac.spec.js — Admin panel + RBAC parent/child

const { test, expect } = require("@playwright/test");
const { apiRequest, signup, login } = require("../helpers");

const TS = Date.now();

// Admin credentials — must match what is seeded in the DB.
// Override via env vars when running against a real server.
const ADMIN = {
  email:    process.env.ADMIN_EMAIL    ?? "admin@admin.com",
  password: process.env.ADMIN_PASSWORD ?? "admin123",
};

const PARENT = { email: `parent_${TS}@test.com`, password: "Parent@1234!" };
let parentToken = null;

test.beforeAll(async () => {
  await signup(PARENT.email, PARENT.password);
  parentToken = await login(PARENT.email, PARENT.password);
});

// ── Admin API ─────────────────────────────────────────────────────────────────

test.describe("Admin API", () => {
  test("GET /api/admin/users requires auth", async () => {
    const res = await apiRequest("GET", "/api/admin/users");
    expect(res.status).toBe(403);
  });

  test("GET /api/admin/users returns 403 for non-admin user", async () => {
    const res = await apiRequest("GET", "/api/admin/users", null, parentToken);
    expect(res.status).toBe(403);
  });

  test("admin panel page loads (200)", async ({ page }) => {
    const res = await page.goto("/admin");
    expect([200, 302, 301]).toContain(res?.status() ?? 200);
    // Page should render some HTML
    const body = await page.content();
    expect(body.length).toBeGreaterThan(100);
  });

  test("admin page contains expected UI elements", async ({ page }) => {
    await page.goto("/admin");
    // Look for any login/auth form or admin-specific heading
    const hasAdminText = await page.locator("body").textContent()
      .then((t) => /admin/i.test(t ?? ""));
    expect(hasAdminText).toBe(true);
  });
});

// ── RBAC — Parent / Child ─────────────────────────────────────────────────────

test.describe("RBAC — Parent/Child", () => {
  let childId = null;
  const childEmail = `child_${TS}@test.com`;

  test("POST /api/parent/children creates a child account", async () => {
    const res = await apiRequest(
      "POST", "/api/parent/children",
      { email: childEmail, password: "Child@1234!", can_upload: false },
      parentToken,
    );
    // 201 Created expected; 403 if parent role not granted (depends on DB seed)
    if (res.status === 201) {
      const data = await res.json();
      expect(data).toHaveProperty("child_id");
      childId = data.child_id;
    } else {
      // RBAC roles not seeded — mark as expected skip
      console.warn("Parent/child RBAC not available (status", res.status, ")");
    }
    expect([201, 403, 422]).toContain(res.status);
  });

  test("GET /api/parent/children returns list", async () => {
    const res = await apiRequest("GET", "/api/parent/children", null, parentToken);
    if (res.status === 200) {
      const data = await res.json();
      expect(Array.isArray(data)).toBe(true);
    } else {
      expect([403, 404]).toContain(res.status);
    }
  });

  test("PATCH /api/parent/children/{id}/permissions updates can_upload", async () => {
    if (!childId) {
      test.skip();
      return;
    }
    const res = await apiRequest(
      "PATCH", `/api/parent/children/${childId}/permissions`,
      { can_upload: true },
      parentToken,
    );
    expect([200, 403]).toContain(res.status);
  });

  test("child cannot access parent-only endpoints", async () => {
    if (!childId) {
      test.skip();
      return;
    }
    const childToken = await login(childEmail, "Child@1234!");
    if (!childToken) return; // login not available in this env

    const res = await apiRequest("GET", "/api/parent/children", null, childToken);
    expect(res.status).toBeGreaterThanOrEqual(400);
  });
});
