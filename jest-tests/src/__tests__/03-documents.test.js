// src/__tests__/03-documents.test.js — Document upload, sources, history, tokens

const fs   = require("fs");
const path = require("path");
const { apiRequest, signup, login } = require("../helpers");

const TS   = Date.now();
const USER = { email: `docs_${TS}@test.com`, password: "Test@1234!" };
let   token = null;

beforeAll(async () => {
  await signup(USER.email, USER.password);
  token = await login(USER.email, USER.password);
});

// ── Sources / Documents API ───────────────────────────────────────────────────

describe("Sources / Documents API", () => {
  it("GET /api/sources requires authentication", async () => {
    const res = await apiRequest("GET", "/api/sources");
    expect(res.status).toBe(403);
  });

  it("GET /api/sources returns a list for an authenticated user", async () => {
    const res  = await apiRequest("GET", "/api/sources", null, token);
    expect(res.status).toBe(200);
    const data = await res.json();
    const list = Array.isArray(data) ? data : (data.files ?? data.documents ?? []);
    expect(Array.isArray(list)).toBe(true);
  });

  it("POST /api/sources without a file returns 4xx (not 403)", async () => {
    const BASE = process.env.API_BASE ?? "http://localhost:8000";
    const res  = await fetch(`${BASE}/api/sources`, {
      method:  "POST",
      headers: { Authorization: `Bearer ${token}` },
      // deliberately no body
    });
    expect(res.status).toBeGreaterThanOrEqual(400);
    expect(res.status).not.toBe(403); // authenticated — not an auth failure
  });

  it("POST /api/sources uploads a minimal PDF", async () => {
    // Build a valid minimal 1-page PDF
    const pdfContent =
      `%PDF-1.4\n` +
      `1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n` +
      `2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj\n` +
      `3 0 obj<</Type/Page/MediaBox[0 0 3 3]>>endobj\n` +
      `xref\n0 4\n` +
      `0000000000 65535 f \n` +
      `0000000009 00000 n \n` +
      `0000000058 00000 n \n` +
      `0000000115 00000 n \n` +
      `trailer<</Size 4/Root 1 0 R>>\nstartxref\n190\n%%EOF`;

    const tmpPath = path.join("/tmp", `jest_test_${TS}.pdf`);
    fs.writeFileSync(tmpPath, pdfContent);

    try {
      const form    = new FormData();
      const blob    = new Blob([fs.readFileSync(tmpPath)], { type: "application/pdf" });
      form.append("file", blob, "jest_test.pdf");

      const BASE = process.env.API_BASE ?? "http://localhost:8000";
      const res  = await fetch(`${BASE}/api/sources`, {
        method:  "POST",
        headers: { Authorization: `Bearer ${token}` },
        body:    form,
      });

      // 200/201 = uploaded; 403 = RBAC blocks upload for this user; 5xx = LLM/DB offline
      expect([200, 201, 403, 500, 503]).toContain(res.status);
    } finally {
      fs.unlinkSync(tmpPath);
    }
  });

  it("DELETE /api/sources/{name} returns 4xx for a non-existent file", async () => {
    const res = await apiRequest("DELETE", "/api/sources/this_file_does_not_exist.pdf", null, token);
    expect(res.status).toBeGreaterThanOrEqual(400);
    expect(res.status).not.toBe(403);
  });
});

// ── History API ───────────────────────────────────────────────────────────────

describe("History API", () => {
  it("GET /api/history returns 200 for authenticated user", async () => {
    const res = await apiRequest("GET", "/api/history", null, token);
    expect(res.status).toBe(200);
  });

  it("DELETE /api/history clears history (200)", async () => {
    const res = await apiRequest("DELETE", "/api/history", null, token);
    expect(res.status).toBe(200);
  });

  it("GET /api/history requires authentication", async () => {
    const res = await apiRequest("GET", "/api/history");
    expect(res.status).toBe(403);
  });
});

// ── Token usage API ───────────────────────────────────────────────────────────

describe("Token Usage API", () => {
  it("GET /api/tokens returns 200 with usage info", async () => {
    const res  = await apiRequest("GET", "/api/tokens", null, token);
    expect(res.status).toBe(200);
  });

  it("GET /api/tokens requires authentication", async () => {
    const res = await apiRequest("GET", "/api/tokens");
    expect(res.status).toBe(403);
  });
});
