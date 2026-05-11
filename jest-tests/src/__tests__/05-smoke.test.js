// src/__tests__/05-smoke.test.js — UI smoke tests: pages, assets, auth overlay

const { signup, login, openBrowser, isVisible, injectTokenAndReload } = require("../helpers");

const BASE = process.env.API_BASE ?? "http://localhost:8000";
const TS   = Date.now();
const USER = { email: `smoke_${TS}@test.com`, password: "Test@1234!" };

beforeAll(async () => {
  await signup(USER.email, USER.password);
});

// ── Page loading ──────────────────────────────────────────────────────────────

describe("Static pages", () => {
  let browser, page;

  beforeAll(async () => {
    ({ browser, page } = await openBrowser());
  });

  afterAll(async () => {
    await browser.close();
  });

  it("GET / returns HTTP 200", async () => {
    const res = await page.goto(`${BASE}/`);
    expect(res.status()).toBe(200);
  });

  it("GET /admin returns HTTP 200", async () => {
    const res = await page.goto(`${BASE}/admin`);
    expect(res.status()).toBe(200);
  });

  it("no CSS files return 404", async () => {
    const broken = [];
    const handler = (res) => {
      if (res.url().includes(".css") && res.status() === 404) broken.push(res.url());
    };
    page.on("response", handler);
    await page.goto(`${BASE}/`);
    page.off("response", handler);
    expect(broken).toHaveLength(0);
  });

  it("no JS files return 404", async () => {
    const broken = [];
    const handler = (res) => {
      if (res.url().includes(".js") && res.status() === 404) broken.push(res.url());
    };
    page.on("response", handler);
    await page.goto(`${BASE}/`);
    page.off("response", handler);
    expect(broken).toHaveLength(0);
  });

  it("no JavaScript console errors on page load", async () => {
    const errors = [];
    const handler = (msg) => {
      if (msg.type() === "error") errors.push(msg.text());
    };
    page.on("console", handler);
    await page.goto(`${BASE}/`);
    await page.waitForNetworkIdle({ timeout: 5_000 }).catch(() => {});
    page.off("console", handler);

    const serious = errors.filter((e) => !/fetch|network|Failed to fetch/i.test(e));
    expect(serious).toHaveLength(0);
  });
});

// ── Auth overlay UX ───────────────────────────────────────────────────────────

describe("Auth overlay UX", () => {
  let browser, page;

  beforeAll(async () => {
    ({ browser, page } = await openBrowser());
    await page.goto(`${BASE}/`);
  });

  afterAll(async () => {
    await browser.close();
  });

  it("auth overlay is visible on fresh visit", async () => {
    expect(await isVisible(page, "#auth-overlay")).toBe(true);
  });

  it("main-app is hidden before login", async () => {
    const visible = await isVisible(page, "#main-app");
    expect(visible).toBe(false);
  });

  it("RAG Chat Bot branding pill is present", async () => {
    const text = await page.$eval(".ai-brand-pill", (el) => el.textContent).catch(() => "");
    expect(text).toMatch(/RAG Chat Bot/i);
  });

  it("toggle to sign-up mode changes title and button text", async () => {
    await page.click("#auth-switch-link");
    await page.waitForTimeout(300);
    const title = await page.$eval("#auth-title",     (el) => el.textContent);
    const btn   = await page.$eval("#auth-submit-btn", (el) => el.textContent);
    expect(`${title} ${btn}`).toMatch(/sign\s*up|register/i);
  });

  it("toggle back to login mode", async () => {
    await page.click("#auth-switch-link");
    await page.waitForTimeout(300);
    const title = await page.$eval("#auth-title", (el) => el.textContent);
    expect(title).toMatch(/log\s*in|login/i);
  });
});

// ── Authenticated app shell ───────────────────────────────────────────────────

describe("Authenticated app shell", () => {
  let browser, page;

  beforeAll(async () => {
    const token = await login(USER.email, USER.password);
    ({ browser, page } = await openBrowser());
    await injectTokenAndReload(page, token);
  });

  afterAll(async () => {
    await browser.close();
  });

  it("main-app container is visible after injecting a valid token", async () => {
    // Give the app JS time to read localStorage and toggle visibility
    await page.waitForSelector("#main-app", { visible: true, timeout: 8_000 }).catch(() => {});
    expect(await isVisible(page, "#main-app")).toBe(true);
  });

  it("page has no broken images", async () => {
    const broken = await page.evaluate(() =>
      Array.from(document.querySelectorAll("img"))
        .filter((img) => !img.complete || img.naturalWidth === 0)
        .map((img) => img.src),
    );
    expect(broken).toHaveLength(0);
  });

  it("page title still includes expected branding", async () => {
    const title = await page.title();
    expect(title).toMatch(/RAG|AI Workspace|Chatbot/i);
  });
});
