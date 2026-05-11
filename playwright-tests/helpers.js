// helpers.js — Reusable utilities for all Playwright specs
// Usage: const { apiBase, signup, login, getToken } = require("../helpers");

const API_BASE = process.env.API_BASE ?? "http://localhost:8000";

// ── HTTP helpers (no browser needed) ─────────────────────────────────────────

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
  const res = await apiRequest("POST", "/api/auth/signup", { email, password });
  return res;
}

async function login(email, password) {
  const res = await apiRequest("POST", "/api/auth/login", { email, password });
  if (!res.ok) return null;
  const data = await res.json();
  return data.access_token ?? null;
}

// ── Page-level helpers (Playwright Page object) ───────────────────────────────

/**
 * Fill and submit the auth form visible on the page.
 * @param {import('@playwright/test').Page} page
 * @param {"login"|"register"} mode
 */
async function fillAuthForm(page, mode, email, password) {
  // Switch to register mode if needed
  if (mode === "register") {
    const switchLink = page.locator("#auth-switch-link");
    if (await switchLink.isVisible()) {
      const currentText = await page.locator("#auth-switch-text").textContent();
      if (currentText && currentText.toLowerCase().includes("account")) {
        await switchLink.click();
        await page.waitForTimeout(300);
      }
    }
  }

  await page.locator("#auth-email").fill(email);
  await page.locator("#auth-password").fill(password);
  await page.locator("#auth-submit-btn").click();
}

module.exports = { API_BASE, apiRequest, signup, login, fillAuthForm };
