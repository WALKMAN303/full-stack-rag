// src/__tests__/02-chat.test.js — Chat API, threads, and chat UI

const { apiRequest, signup, login, openBrowser, isVisible, injectTokenAndReload } = require("../helpers");

const TS   = Date.now();
const USER = { email: `chat_${TS}@test.com`, password: "Test@1234!" };
let   token = null;

beforeAll(async () => {
  await signup(USER.email, USER.password);
  token = await login(USER.email, USER.password);
});

// ── Chat API ──────────────────────────────────────────────────────────────────

describe("Chat API", () => {
  it("POST /api/chat requires authentication", async () => {
    const res = await apiRequest("POST", "/api/chat", {
      question:  "Hello",
      thread_id: "test-thread",
    });
    expect(res.status).toBe(403);
  });

  it("POST /api/chat with empty question returns 4xx", async () => {
    const res = await apiRequest(
      "POST", "/api/chat",
      { question: "", thread_id: "t1" },
      token,
    );
    expect(res.status).toBeGreaterThanOrEqual(400);
  });

  it("POST /api/chat with a valid question returns answer or graceful 5xx", async () => {
    const res = await apiRequest(
      "POST", "/api/chat",
      { question: "What is this system about?", thread_id: `thread_${TS}` },
      token,
    );
    if (res.status === 200) {
      const data = await res.json();
      expect(data).toHaveProperty("answer");
      expect(typeof data.answer).toBe("string");
    } else {
      // LLM / DB offline in CI — not an auth failure
      expect(res.status).not.toBe(401);
      expect(res.status).not.toBe(403);
    }
  });

  it("POST /api/chat/stream endpoint exists (not 404)", async () => {
    const res = await apiRequest(
      "POST", "/api/chat/stream",
      { question: "Hello", thread_id: `stream_${TS}` },
      token,
    );
    expect(res.status).not.toBe(404);
  });

  it("POST /api/chat/agent endpoint exists (not 404)", async () => {
    const res = await apiRequest(
      "POST", "/api/chat/agent",
      { question: "Hello", thread_id: `agent_${TS}` },
      token,
    );
    expect(res.status).not.toBe(404);
  });
});

// ── Thread API ────────────────────────────────────────────────────────────────

describe("Thread API", () => {
  let threadId;

  it("GET /api/threads returns an array", async () => {
    const res  = await apiRequest("GET", "/api/threads", null, token);
    expect(res.status).toBe(200);
    const data = await res.json();
    expect(Array.isArray(data)).toBe(true);
  });

  it("POST /api/threads creates a new thread", async () => {
    const res  = await apiRequest("POST", "/api/threads", { title: "Jest Test Thread" }, token);
    expect(res.status).toBe(200);
    const data = await res.json();
    expect(data).toHaveProperty("thread_id");
    threadId = data.thread_id;
  });

  it("GET /api/threads/{id}/messages returns an array", async () => {
    if (!threadId) return;
    const res  = await apiRequest("GET", `/api/threads/${threadId}/messages`, null, token);
    expect(res.status).toBe(200);
    const data = await res.json();
    expect(Array.isArray(data)).toBe(true);
  });

  it("PATCH /api/threads/{id} renames the thread", async () => {
    if (!threadId) return;
    const res = await apiRequest("PATCH", `/api/threads/${threadId}`, { title: "Renamed by Jest" }, token);
    expect(res.status).toBe(200);
  });

  it("DELETE /api/threads/{id} removes the thread", async () => {
    if (!threadId) return;
    const res = await apiRequest("DELETE", `/api/threads/${threadId}`, null, token);
    expect(res.status).toBe(200);
  });

  it("GET /api/threads requires authentication", async () => {
    const res = await apiRequest("GET", "/api/threads");
    expect(res.status).toBe(403);
  });
});

// ── Chat UI (Puppeteer) ───────────────────────────────────────────────────────

describe("Chat UI", () => {
  let browser, page;

  beforeAll(async () => {
    ({ browser, page } = await require("../helpers").openBrowser());
    await injectTokenAndReload(page, token);
  });

  afterAll(async () => {
    await browser.close();
  });

  it("page title includes expected branding", async () => {
    const title = await page.title();
    expect(title).toMatch(/RAG|AI Workspace|Chatbot/i);
  });

  it("main app container is visible after token injection", async () => {
    const visible = await isVisible(page, "#main-app");
    expect(visible).toBe(true);
  });

  it("chat input is visible in the authenticated app shell", async () => {
    // Try common selectors for the chat input
    const selectors = ["textarea", "#chat-input", ".chat-input", "input[type='text']"];
    let found = false;
    for (const sel of selectors) {
      if (await isVisible(page, sel)) { found = true; break; }
    }
    // Only assert if main-app rendered; if it's gated by DB connection, skip
    const appVisible = await isVisible(page, "#main-app");
    if (appVisible) expect(found).toBe(true);
  });

  it("admin link is present on the auth overlay", async () => {
    await page.goto(process.env.API_BASE ?? "http://localhost:8000");
    const href = await page.$eval("a[href='/admin']", (el) => el.getAttribute("href")).catch(() => null);
    expect(href).toBe("/admin");
  });
});
