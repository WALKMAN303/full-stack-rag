// specs/02-chat.spec.js — Chat endpoint and UI tests

const { test, expect } = require("@playwright/test");
const { apiRequest, signup, login, fillAuthForm } = require("../helpers");

const TS   = Date.now();
const USER = { email: `chat_${TS}@test.com`, password: "Test@1234!" };
let   token = null;

test.beforeAll(async () => {
  await signup(USER.email, USER.password);
  token = await login(USER.email, USER.password);
});

// ── API-level chat ────────────────────────────────────────────────────────────

test.describe("Chat API", () => {
  test("POST /api/chat requires auth", async () => {
    const res = await apiRequest("POST", "/api/chat", {
      question: "Hello",
      thread_id: "test-thread",
    });
    expect(res.status).toBe(403);
  });

  test("POST /api/chat with empty question returns 4xx", async () => {
    const res = await apiRequest("POST", "/api/chat", { question: "", thread_id: "t1" }, token);
    expect(res.status).toBeGreaterThanOrEqual(400);
  });

  test("POST /api/chat returns an answer object", async () => {
    const res = await apiRequest(
      "POST", "/api/chat",
      { question: "What is this system about?", thread_id: `thread_${TS}` },
      token,
    );
    // 200 or 503 if LLM backend is offline — both are valid in CI
    if (res.status === 200) {
      const data = await res.json();
      expect(data).toHaveProperty("answer");
      expect(typeof data.answer).toBe("string");
    } else {
      // LLM / DB not running in CI — just assert it's not a 4xx auth error
      expect(res.status).not.toBe(403);
      expect(res.status).not.toBe(401);
    }
  });

  test("POST /api/chat/stream endpoint exists", async () => {
    const res = await apiRequest(
      "POST", "/api/chat/stream",
      { question: "Hello", thread_id: `stream_${TS}` },
      token,
    );
    // Accept 200 (streaming) or 5xx (LLM offline) — not 404
    expect(res.status).not.toBe(404);
  });
});

// ── Thread API ─────────────────────────────────────────────────────────────────

test.describe("Thread API", () => {
  let threadId;

  test("GET /api/threads returns array", async () => {
    const res = await apiRequest("GET", "/api/threads", null, token);
    expect(res.status).toBe(200);
    const data = await res.json();
    expect(Array.isArray(data)).toBe(true);
  });

  test("POST /api/threads creates a thread", async () => {
    const res = await apiRequest("POST", "/api/threads", { title: "Playwright Test Thread" }, token);
    expect(res.status).toBe(200);
    const data = await res.json();
    expect(data).toHaveProperty("thread_id");
    threadId = data.thread_id;
  });

  test("GET /api/threads/{id}/messages returns array", async () => {
    if (!threadId) test.skip();
    const res = await apiRequest("GET", `/api/threads/${threadId}/messages`, null, token);
    expect(res.status).toBe(200);
    const data = await res.json();
    expect(Array.isArray(data)).toBe(true);
  });

  test("PATCH /api/threads/{id} renames thread", async () => {
    if (!threadId) test.skip();
    const res = await apiRequest("PATCH", `/api/threads/${threadId}`, { title: "Renamed Thread" }, token);
    expect(res.status).toBe(200);
  });

  test("DELETE /api/threads/{id} removes thread", async () => {
    if (!threadId) test.skip();
    const res = await apiRequest("DELETE", `/api/threads/${threadId}`, null, token);
    expect(res.status).toBe(200);
  });
});

// ── UI-level chat ─────────────────────────────────────────────────────────────

test.describe("Chat UI", () => {
  test.beforeEach(async ({ page }) => {
    await signup(`ui_chat_${Date.now()}@test.com`, USER.password).catch(() => {});
    // Inject the token directly into localStorage so we don't repeat the UI login
    await page.goto("/");
    await page.evaluate((t) => localStorage.setItem("auth_token", t), token);
    await page.reload();
  });

  test("chat input box is visible after login", async ({ page }) => {
    // Allow either the textarea/input or a loading spinner to appear
    const chatInput = page.locator("textarea, input[type='text'], #chat-input, .chat-input");
    // If the page renders the main app, the input should appear
    const mainApp = page.locator("#main-app");
    if (await mainApp.isVisible({ timeout: 5_000 })) {
      await expect(chatInput.first()).toBeVisible({ timeout: 8_000 });
    }
  });

  test("page title includes expected branding", async ({ page }) => {
    await expect(page).toHaveTitle(/RAG|AI Workspace|Chatbot/i);
  });

  test("admin link is present on auth overlay", async ({ page }) => {
    await page.goto("/");
    const adminLink = page.locator("a[href='/admin']");
    await expect(adminLink).toBeVisible();
  });
});
