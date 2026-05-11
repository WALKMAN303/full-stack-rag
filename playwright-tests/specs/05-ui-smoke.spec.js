// specs/05-ui-smoke.spec.js — UI smoke tests: pages, static assets, navigation

const { test, expect } = require("@playwright/test");
const { signup, login } = require("../helpers");

const TS   = Date.now();
const USER = { email: `smoke_${TS}@test.com`, password: "Test@1234!" };

test.beforeAll(async () => {
  await signup(USER.email, USER.password);
});

// ── Page loading ──────────────────────────────────────────────────────────────

test.describe("Static pages", () => {
  test("/ returns 200", async ({ page }) => {
    const res = await page.goto("/");
    expect(res?.status()).toBe(200);
  });

  test("/admin returns 200", async ({ page }) => {
    const res = await page.goto("/admin");
    expect(res?.status()).toBe(200);
  });

  test("static CSS is loaded (no 404)", async ({ page }) => {
    const failed = [];
    page.on("response", (res) => {
      if (res.url().includes(".css") && res.status() === 404) {
        failed.push(res.url());
      }
    });
    await page.goto("/");
    expect(failed).toHaveLength(0);
  });

  test("static JS is loaded (no 404)", async ({ page }) => {
    const failed = [];
    page.on("response", (res) => {
      if (res.url().includes(".js") && res.status() === 404) {
        failed.push(res.url());
      }
    });
    await page.goto("/");
    expect(failed).toHaveLength(0);
  });

  test("no JavaScript console errors on load", async ({ page }) => {
    const errors = [];
    page.on("pageerror", (err) => errors.push(err.message));
    await page.goto("/");
    await page.waitForLoadState("domcontentloaded");
    // Filter known acceptable errors (e.g. network errors when LLM is offline)
    const serious = errors.filter((e) => !/fetch|network|Failed to fetch/i.test(e));
    expect(serious).toHaveLength(0);
  });
});

// ── Auth overlay UX ───────────────────────────────────────────────────────────

test.describe("Auth overlay UX", () => {
  test("overlay is displayed on fresh visit", async ({ page }) => {
    await page.goto("/");
    await expect(page.locator("#auth-overlay")).toBeVisible();
    await expect(page.locator("#main-app")).toBeHidden();
  });

  test("RAG Chat Bot branding is visible", async ({ page }) => {
    await page.goto("/");
    await expect(page.locator(".ai-brand-pill")).toContainText("RAG Chat Bot");
  });

  test("toggle between login and signup", async ({ page }) => {
    await page.goto("/");
    const switchLink = page.locator("#auth-switch-link");
    await expect(switchLink).toBeVisible();

    await switchLink.click();
    await expect(page.locator("#auth-title")).toHaveText(/sign\s*up|register/i, { timeout: 3_000 });

    await switchLink.click();
    await expect(page.locator("#auth-title")).toHaveText(/log\s*in|login/i, { timeout: 3_000 });
  });
});

// ── Authenticated UI ──────────────────────────────────────────────────────────

test.describe("Authenticated app shell", () => {
  test.beforeEach(async ({ page }) => {
    const token = await login(USER.email, USER.password);
    await page.goto("/");
    await page.evaluate((t) => localStorage.setItem("auth_token", t), token);
    await page.reload();
  });

  test("main app container is visible after injecting token", async ({ page }) => {
    const mainApp = page.locator("#main-app");
    // Give the app JS a moment to read localStorage and hide the overlay
    await expect(mainApp).toBeVisible({ timeout: 8_000 });
  });

  test("page has no broken images", async ({ page }) => {
    const brokenImages = await page.evaluate(() => {
      return Array.from(document.querySelectorAll("img"))
        .filter((img) => !img.complete || img.naturalWidth === 0)
        .map((img) => img.src);
    });
    expect(brokenImages).toHaveLength(0);
  });
});
