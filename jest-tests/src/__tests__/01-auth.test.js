// src/__tests__/01-auth.test.js — Authentication flows (API + UI)

const { apiRequest, signup, login, openBrowser, waitForSelector, isVisible } = require("../helpers");

const TS   = Date.now();
const USER = { email: `user_${TS}@test.com`, password: "Test@1234!" };

// ── API-level auth ────────────────────────────────────────────────────────────

describe("Auth API", () => {
  it("signup returns 201 and a token", async () => {
    const res  = await signup(USER.email, USER.password);
    expect(res.status).toBe(201);
    const data = await res.json();
    expect(data).toHaveProperty("access_token");
    expect(typeof data.access_token).toBe("string");
  });

  it("duplicate signup returns 4xx", async () => {
    // User was created in the test above — repeat must fail
    const res = await signup(USER.email, USER.password);
    expect(res.status).toBeGreaterThanOrEqual(400);
  });

  it("login with correct credentials returns a token", async () => {
    const token = await login(USER.email, USER.password);
    expect(token).not.toBeNull();
    expect(typeof token).toBe("string");
  });

  it("login with wrong password returns 4xx", async () => {
    const res = await apiRequest("POST", "/api/auth/login", {
      email:    USER.email,
      password: "WrongPass!",
    });
    expect(res.status).toBeGreaterThanOrEqual(400);
  });

  it("protected endpoint rejects request with no token", async () => {
    const res = await apiRequest("GET", "/api/history");
    expect(res.status).toBe(403);
  });

  it("protected endpoint accepts a valid JWT", async () => {
    const token = await login(USER.email, USER.password);
    const res   = await apiRequest("GET", "/api/history", null, token);
    expect(res.status).toBe(200);
  });
});

// ── UI-level auth (Puppeteer) ─────────────────────────────────────────────────

describe("Auth UI", () => {
  let browser, page;

  beforeAll(async () => {
    ({ browser, page } = await openBrowser());
  });

  afterAll(async () => {
    await browser.close();
  });

  it("index page shows auth overlay on fresh visit", async () => {
    await page.goto(process.env.API_BASE ?? "http://localhost:8000");
    const visible = await isVisible(page, "#auth-overlay");
    expect(visible).toBe(true);
  });

  it("login form elements are present", async () => {
    expect(await isVisible(page, "#auth-email")).toBe(true);
    expect(await isVisible(page, "#auth-password")).toBe(true);
    expect(await isVisible(page, "#auth-submit-btn")).toBe(true);
  });

  it("RAG Chat Bot branding is visible", async () => {
    const text = await page.$eval(".ai-brand-pill", (el) => el.textContent).catch(() => "");
    expect(text).toMatch(/RAG Chat Bot/i);
  });

  it("clicking sign-up link changes button label", async () => {
    const switchLink = await page.$("#auth-switch-link");
    await switchLink.click();
    await page.waitForTimeout(300);
    const label = await page.$eval("#auth-submit-btn", (el) => el.textContent);
    expect(label).toMatch(/sign\s*up|register/i);
  });

  it("wrong credentials show an error message", async () => {
    // Make sure we're on login mode
    await page.goto(process.env.API_BASE ?? "http://localhost:8000");

    await page.$eval("#auth-email",    (el) => (el.value = ""));
    await page.type("#auth-email",    "nobody@nowhere.com");
    await page.$eval("#auth-password", (el) => (el.value = ""));
    await page.type("#auth-password", "badpassword");
    await page.click("#auth-submit-btn");

    // Wait for the error element to contain text
    await page.waitForFunction(
      () => document.querySelector("#auth-error")?.textContent?.trim().length > 0,
      { timeout: 6_000 },
    );
    const errorText = await page.$eval("#auth-error", (el) => el.textContent);
    expect(errorText.trim().length).toBeGreaterThan(0);
  });

  it("successful login hides overlay and shows main app", async () => {
    const uiEmail = `ui_auth_${TS}@test.com`;
    await signup(uiEmail, USER.password);

    await page.goto(process.env.API_BASE ?? "http://localhost:8000");
    await page.$eval("#auth-email",    (el) => (el.value = ""));
    await page.type("#auth-email",    uiEmail);
    await page.$eval("#auth-password", (el) => (el.value = ""));
    await page.type("#auth-password", USER.password);
    await page.click("#auth-submit-btn");

    await page.waitForSelector("#main-app",     { visible: true,  timeout: 10_000 });
    await page.waitForSelector("#auth-overlay", { hidden:  true,  timeout: 10_000 });
  });
});
