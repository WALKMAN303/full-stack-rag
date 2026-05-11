// src/globalSetup.js
// Runs ONCE before all test suites.
// Verifies the server is reachable so tests fail fast with a clear message.

module.exports = async function globalSetup() {
  const API_BASE = process.env.API_BASE ?? "http://localhost:8000";
  const MAX_RETRIES = 5;
  const DELAY_MS = 2_000;

  for (let i = 1; i <= MAX_RETRIES; i++) {
    try {
      const res = await fetch(`${API_BASE}/`);
      if (res.status < 500) {
        console.log(`\n✅  Server reachable at ${API_BASE}\n`);
        return;
      }
    } catch {
      // not up yet
    }
    if (i < MAX_RETRIES) {
      console.log(`⏳  Waiting for server... (attempt ${i}/${MAX_RETRIES})`);
      await new Promise((r) => setTimeout(r, DELAY_MS));
    }
  }

  throw new Error(
    `\n❌  Cannot reach ${API_BASE} after ${MAX_RETRIES} attempts.\n` +
    `    Start the server first:  uvicorn api:app --port 8000 --reload\n`,
  );
};
