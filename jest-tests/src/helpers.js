// src/helpers.js — Shared utilities for all Jest tests

const API_BASE = process.env.API_BASE ?? "http://localhost:8000";

// ── HTTP helpers ──────────────────────────────────────────────────────────────

async function apiRequest(method, path, body = null, token = null) {
  const headers = { "Content-Type": "application/json" };
  if (token) headers["Authorization"] = `Bearer ${token}`;

  const res = await fetch(`${API_BASE}${path}`, {
    method,
    headers,
    body: body ? JSON.stringify(body) : undefined,
  });
  return res;
}

async function signup(email, password) {
  return apiRequest("POST", "/api/auth/signup", { email, password });
}

async function login(email, password) {
  const res = await apiRequest("POST", "/api/auth/login", { email, password });
  if (!res.ok) return null;
  const data = await res.json();
  return data.access_token ?? null;
}

// ── Puppeteer browser helpers ─────────────────────────────────────────────────

/**
 * Launch a Puppeteer browser page pointed at the app.
 * Returns { browser, page } — caller must call browser.close() in afterAll/afterEach.
 */
async function openBrowser() {
  const puppeteer = require("puppeteer");
  const browser = await puppeteer.launch({
    headless: "new",
    args: ["--no-sandbox", "--disable-setuid-sandbox"],
  });
  const page = await browser.newPage();
  page.setDefaultTimeout(10_000);
  return { browser, page };
}

/**
 * Navigate to a URL and inject a JWT token into localStorage,
 * then reload so the app JS picks it up.
 */
async function injectTokenAndReload(page, token) {
  await page.goto(`${API_BASE}/`);
  await page.evaluate((t) => localStorage.setItem("auth_token", t), token);
  await page.reload({ waitUntil: "domcontentloaded" });
}

/**
 * Wait for a CSS selector to appear in the DOM (polls every 100ms).
 */
async function waitForSelector(page, selector, timeout = 8_000) {
  return page.waitForSelector(selector, { timeout, visible: true });
}

/**
 * Returns the visible text content of a selector, or null if not found.
 */
async function getText(page, selector) {
  try {
    return await page.$eval(selector, (el) => el.textContent?.trim() ?? "");
  } catch {
    return null;
  }
}

/**
 * Returns true if the selector exists and is visible on the page.
 */
async function isVisible(page, selector) {
  try {
    const el = await page.$(selector);
    if (!el) return false;
    return page.evaluate((e) => {
      const s = getComputedStyle(e);
      return s.display !== "none" && s.visibility !== "hidden" && s.opacity !== "0";
    }, el);
  } catch {
    return false;
  }
}

module.exports = {
  API_BASE,
  apiRequest,
  signup,
  login,
  openBrowser,
  injectTokenAndReload,
  waitForSelector,
  getText,
  isVisible,
};
