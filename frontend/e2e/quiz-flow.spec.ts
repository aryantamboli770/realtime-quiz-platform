import { expect, test } from "@playwright/test";
import { execFileSync, spawn, type ChildProcess } from "node:child_process";
import crypto from "node:crypto";
import path from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const FRONTEND_DIR = path.resolve(__dirname, "..");
const BACKEND_DIR = path.resolve(FRONTEND_DIR, "..", "backend");

async function waitForHttpOk(url: string, timeoutMs = 15_000): Promise<void> {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    try {
      const res = await fetch(url);
      if (res.ok) return;
    } catch {
      // retry
    }
    await new Promise((r) => setTimeout(r, 150));
  }
  throw new Error(`Timed out waiting for ${url}`);
}

test("1 host and 3 players play a full quiz in separate browser contexts", async ({ browser }) => {
  const e2eBaseUrl = process.env.E2E_BASE_URL?.replace(/\/+$/, "") || null;
  const e2ePrefix =
    process.env.E2E_VALKEY_PREFIX ?? `quiz_test:e2e_${crypto.randomUUID().slice(0, 8)}:`;
  const valkeyTestUrl = process.env.VALKEY_TEST_URL ?? "redis://127.0.0.1:6380/1";
  const backendPort = 18001;
  const frontendPort = 4173;
  const appBaseUrl = e2eBaseUrl ?? `http://127.0.0.1:${frontendPort}`;

  const backendEnv: NodeJS.ProcessEnv = {
    ...process.env,
    TOKEN_HASH_SECRET: "e2e-test-secret-key-at-least-32-characters-long",
    IP_HASH_SECRET: "e2e-ip-hash-secret-at-least-32-characters-long",
    VALKEY_URL: valkeyTestUrl,
    VALKEY_TEST_URL: valkeyTestUrl,
    VALKEY_KEY_PREFIX: e2ePrefix,
    CORS_ORIGINS: `["http://127.0.0.1:${frontendPort}","http://localhost:${frontendPort}"]`,
  };

  let backendProc: ChildProcess | null = null;
  let frontendProc: ChildProcess | null = null;

  const hostCtx = await browser.newContext();
  const p1Ctx = await browser.newContext();
  const p2Ctx = await browser.newContext();
  const p3Ctx = await browser.newContext();

  try {
    if (!e2eBaseUrl) {
      backendProc = spawn(
        path.join(BACKEND_DIR, ".venv", "bin", "uvicorn"),
        [
          "app.main:app",
          "--host",
          "127.0.0.1",
          "--port",
          String(backendPort),
          "--workers",
          "1",
          "--no-proxy-headers",
        ],
        { cwd: BACKEND_DIR, env: backendEnv, stdio: "ignore" }
      );
      await waitForHttpOk(`http://127.0.0.1:${backendPort}/api/health`);

      // Vite preview/dev server proxying /api and /ws to backendPort
      frontendProc = spawn(
        "npx",
        ["vite", "--host", "127.0.0.1", "--port", String(frontendPort), "--strictPort"],
        {
          cwd: FRONTEND_DIR,
          env: { ...process.env, VITE_API_PROXY_TARGET: `http://127.0.0.1:${backendPort}` },
          stdio: "ignore",
        }
      );
      await waitForHttpOk(`${appBaseUrl}/`);
    } else {
      await waitForHttpOk(`${appBaseUrl}/api/health`);
    }

    const hostPage = await hostCtx.newPage();
    const p1Page = await p1Ctx.newPage();
    const p2Page = await p2Ctx.newPage();
    const p3Page = await p3Ctx.newPage();

    // 1. Host builds a 2-question quiz
    await hostPage.goto(`${appBaseUrl}/host`);
    await hostPage.getByLabel(/Quiz Title/i).fill("Playwright E2E Quiz");
    await hostPage.getByLabel(/Question Text/i).fill("Capital of Japan?");
    await hostPage.getByLabel(/^Question 1 option 1$/i).fill("Osaka");
    await hostPage.getByLabel(/^Question 1 option 2$/i).fill("Tokyo");
    await hostPage.getByLabel(/Mark question 1 option 2 as correct/i).check();

    await hostPage.getByRole("button", { name: /Add Question/i }).click();
    const qTexts = await hostPage.getByLabel(/Question Text/i).all();
    await qTexts[1].fill("2 + 3 = ?");
    await hostPage.getByLabel(/^Question 2 option 1$/i).fill("5");
    await hostPage.getByLabel(/^Question 2 option 2$/i).fill("6");
    await hostPage.getByLabel(/Mark question 2 option 1 as correct/i).check();

    await hostPage.getByRole("button", { name: /Create Room/i }).click();
    const codeEl = hostPage.getByTestId("room-code-display");
    await expect(codeEl).toBeVisible();
    const roomCode = (await codeEl.textContent())?.trim() ?? "";
    expect(roomCode).toHaveLength(6);

    // 2. 3 players join in separate browser contexts
    for (const [page, nick] of [
      [p1Page, "Alice"],
      [p2Page, "Bob"],
      [p3Page, "Charlie"],
    ] as const) {
      await page.goto(`${appBaseUrl}/join?code=${roomCode}`);
      await page.getByLabel(/Nickname/i).fill(nick);
      await page.getByRole("button", { name: /Join Game/i }).click();
      await expect(page.getByText(/You're in!/i)).toBeVisible();
    }

    await expect(hostPage.getByText(/Players Joined \(3\)/i)).toBeVisible();

    // 3. Host starts Question 1 -> players answer (Alice & Charlie right, Bob wrong)
    await hostPage.getByRole("button", { name: /Start Game/i }).click();
    await expect(hostPage.getByText("Capital of Japan?")).toBeVisible();

    for (const page of [p1Page, p2Page, p3Page]) {
      await expect(page.getByText("Capital of Japan?")).toBeVisible();
      await expect(page.getByText(/Correct answer:/i)).toHaveCount(0);
    }

    await p1Page.getByRole("button", { name: /Tokyo/i }).click();
    await expect(p1Page.getByText(/Answer locked in!/i)).toBeVisible();
    await expect(hostPage.getByTestId("host-answer-count")).toContainText("1 / 3 answered");

    await p2Page.getByRole("button", { name: /Osaka/i }).click();
    await p3Page.getByRole("button", { name: /Tokyo/i }).click();

    // Auto-close triggers reveal on all 4 pages
    await expect(hostPage.getByText(/Question 1 Reveal/i)).toBeVisible();
    await expect(p1Page.getByText(/Correct answer: B — Tokyo/i)).toBeVisible();

    // 4. Question 2 -> Host advances, players answer, final podium
    await hostPage.getByRole("button", { name: /Next Question/i }).click();
    await expect(hostPage.getByText("2 + 3 = ?")).toBeVisible();
    await p1Page.getByRole("button", { name: /5/i }).click();
    await p2Page.getByRole("button", { name: /5/i }).click();
    await p3Page.getByRole("button", { name: /6/i }).click();

    await expect(hostPage.getByText(/Question 2 Reveal/i)).toBeVisible();
    await hostPage.getByRole("button", { name: /Show Final Podium/i }).click();

    await expect(hostPage.getByText(/Final Results/i)).toBeVisible();
    await expect(hostPage.getByLabel("Top 3 Podium")).toBeVisible();
    for (const page of [p1Page, p2Page, p3Page]) {
      await expect(page.getByText(/Game Over/i)).toBeVisible();
      await expect(page.getByText(/Final Rank: #/i)).toBeVisible();
    }
  } finally {
    await Promise.all([hostCtx.close(), p1Ctx.close(), p2Ctx.close(), p3Ctx.close()]);
    if (frontendProc) frontendProc.kill("SIGTERM");
    if (backendProc) backendProc.kill("SIGTERM");
    if (process.env.VALKEY_TEST_URL || !e2eBaseUrl) {
      try {
        execFileSync(
          path.join(BACKEND_DIR, ".venv", "bin", "python"),
          [
            "-c",
            `import asyncio; from tests.conftest import cleanup_prefix; asyncio.run(cleanup_prefix(${JSON.stringify(
              valkeyTestUrl
            )}, ${JSON.stringify(e2ePrefix)}))`,
          ],
          { cwd: BACKEND_DIR }
        );
      } catch {
        // Best-effort cleanup
      }
    }
  }
});
