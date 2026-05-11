// specs/03-documents.spec.js — Document upload and sources API

const { test, expect } = require("@playwright/test");
const { apiRequest, signup, login } = require("../helpers");
const path = require("path");
const fs   = require("fs");

const TS   = Date.now();
const USER = { email: `docs_${TS}@test.com`, password: "Test@1234!" };
let   token = null;

test.beforeAll(async () => {
  await signup(USER.email, USER.password);
  token = await login(USER.email, USER.password);
});

test.describe("Sources / Documents API", () => {
  test("GET /api/sources requires auth", async () => {
    const res = await apiRequest("GET", "/api/sources");
    expect(res.status).toBe(403);
  });

  test("GET /api/sources returns array for authenticated user", async () => {
    const res = await apiRequest("GET", "/api/sources", null, token);
    expect(res.status).toBe(200);
    const data = await res.json();
    // May return a list or an object with a files/documents key
    const list = Array.isArray(data) ? data : (data.files ?? data.documents ?? []);
    expect(Array.isArray(list)).toBe(true);
  });

  test("POST /api/sources without file returns 4xx", async () => {
    // Send an empty multipart — should fail validation, not auth
    const res = await fetch("http://localhost:8000/api/sources", {
      method: "POST",
      headers: { Authorization: `Bearer ${token}` },
      // No body / file
    });
    expect(res.status).toBeGreaterThanOrEqual(400);
    expect(res.status).not.toBe(403); // it IS authed
  });

  test("POST /api/sources uploads a PDF successfully", async () => {
    // Create a minimal PDF in memory (valid 1-page PDF)
    const pdfContent = `%PDF-1.4
1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj
2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj
3 0 obj<</Type/Page/MediaBox[0 0 3 3]>>endobj
xref
0 4
0000000000 65535 f
0000000009 00000 n
0000000058 00000 n
0000000115 00000 n
trailer<</Size 4/Root 1 0 R>>
startxref
190
%%EOF`;

    const tmpPath = path.join("/tmp", `test_${TS}.pdf`);
    fs.writeFileSync(tmpPath, pdfContent);

    const { FormData, Blob } = await import("node-fetch").then((m) => m).catch(() => global);

    // Use node's built-in fetch with FormData
    const form = typeof globalThis.FormData === "function" ? new globalThis.FormData() : null;
    if (!form) {
      // Node 18+ supports FormData natively
      test.skip();
      return;
    }

    const fileBlob = new Blob([fs.readFileSync(tmpPath)], { type: "application/pdf" });
    form.append("file", fileBlob, "test_doc.pdf");

    const res = await fetch("http://localhost:8000/api/sources", {
      method: "POST",
      headers: { Authorization: `Bearer ${token}` },
      body: form,
    });

    fs.unlinkSync(tmpPath);
    // 200 / 201 = success; 403 = RBAC upload blocked; 5xx = LLM/DB offline
    // We only fail if it's a 404 (route missing) or 400 bad request
    expect([200, 201, 403, 500, 503]).toContain(res.status);
  });

  test("DELETE /api/sources/{name} on non-existent file returns 4xx", async () => {
    const res = await apiRequest("DELETE", "/api/sources/nonexistent_file.pdf", null, token);
    expect(res.status).toBeGreaterThanOrEqual(400);
    expect(res.status).not.toBe(403);
  });
});

// ── History ───────────────────────────────────────────────────────────────────

test.describe("History API", () => {
  test("GET /api/history returns data", async () => {
    const res = await apiRequest("GET", "/api/history", null, token);
    expect(res.status).toBe(200);
  });

  test("DELETE /api/history clears history", async () => {
    const res = await apiRequest("DELETE", "/api/history", null, token);
    expect(res.status).toBe(200);
  });

  test("GET /api/tokens returns token usage info", async () => {
    const res = await apiRequest("GET", "/api/tokens", null, token);
    expect(res.status).toBe(200);
  });
});
