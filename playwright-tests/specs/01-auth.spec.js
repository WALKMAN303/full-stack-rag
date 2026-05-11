// specs/01-auth.spec.js — Authentication flows

const { test, expect } = require("@playwright/test");
const { apiRequest, signup, login } = require("../helpers");

// Unique email per test run so tests are idempotent
const TS = Date.now();
const USER = { email: `user_${TS}@test.com`, password: "Test@1234!" };
const BAD  = { email: `user_${TS}@test.com`, password: "WrongPass" };

// ── API-level auth ────────────────────────────────────────────────────────────

test.describe("Auth API", () => {
  test("signup returns 201 and a token", async () => {
    const res = await signup(USER.email, USER.password);
    expect(res.status).toBe(201);
    const data = await res.json();
    expect(data).toHaveProperty("access_token");
    expect(typeof data.access_token).toBe("string");
  });

  test("duplicate signup returns 4xx", async () => {
    // First signup was done in the previous test — duplicate should fail
    const res = await signup(USER.email, USER.password);
    expect(res.status).toBeGreaterThanOrEqual(400);
  });

  test("login with correct credentials returns token", async () => {
    const token = await login(USER.email, USER.password);
    expect(token).not.toBeNull();
  });

  test("login with wrong password returns 4xx", async () => {
    const res = await apiRequest("POST", "/api/auth/login", BAD);
    expect(res.status).toBeGreaterThanOrEqual(400);
  });

  test("protected endpoint rejects missing token", async () => {
    const res = await apiRequest("GET", "/api/history");
    expect(res.status).toBe(403);
  });

  test("protected endpoint accepts valid token", async () => {
    const token = await login(USER.email, USER.password);
    const res   = await apiRequest("GET", "/api/history", null, token);
    expect(res.status).toBe(200);
  });
});

// ── UI-level auth ─────────────────────────────────────────────────────────────

test.describe("Auth UI", () => {
  test("index page shows auth overlay", async ({ page }) => {
    await page.goto("/");
    const overlay = page.locator("#auth-overlay");
    await expect(overlay).toBeVisible();
  });

  test("login form is present", async ({ page }) => {
    await page.goto("/");
    await expect(page.locator("#auth-email")).toBeVisible();
    await expect(page.locator("#auth-password")).toBeVisible();
    await expect(page.locator("#auth-submit-btn")).toBeVisible();
  });

  test("switching to sign-up changes button label", async ({ page }) => {
    await page.goto("/");
    const switchLink = page.locator("#auth-switch-link");
    await switchLink.click();
    await expect(page.locator("#auth-submit-btn")).toContainText(/sign\s*up|register/i);
  });

  test("wrong credentials shows error message", async ({ page }) => {
    await page.goto("/");
    await page.locator("#auth-email").fill("nobody@nowhere.com");
    await page.locator("#auth-password").fill("badpassword");
    await page.locator("#auth-submit-btn").click();
    const errorEl = page.locator("#auth-error");
    await expect(errorEl).not.toBeEmpty({ timeout: 5_000 });
  });

  test("successful login hides overlay and shows main app", async ({ page }) => {
    // Register a fresh UI user
    const uiUser = `ui_${TS}@test.com`;
    await signup(uiUser, USER.password);

    await page.goto("/");
    await page.locator("#auth-email").fill(uiUser);
    await page.locator("#auth-password").fill(USER.password);
    await page.locator("#auth-submit-btn").click();

    // Main app becomes visible; overlay disappears
    await expect(page.locator("#main-app")).toBeVisible({ timeout: 8_000 });
    await expect(page.locator("#auth-overlay")).toBeHidden({ timeout: 8_000 });
  });
});
