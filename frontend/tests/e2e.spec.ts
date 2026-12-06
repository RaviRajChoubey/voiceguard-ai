import { expect, test } from "@playwright/test";

test("VoiceGuard AI end-to-end dashboard consistency, review workflow, Nginx routing, and verification", async ({
  page,
  baseURL,
}) => {
  const consoleErrors: string[] = [];
  const pageErrors: string[] = [];
  const apiResponses: Array<{ url: string; status: number }> = [];
  let expectAuthFailure = false;

  page.on("pageerror", (err) => {
    pageErrors.push(err.message);
  });
  page.on("console", (msg) => {
    if (msg.type() === "error") {
      if (expectAuthFailure && msg.text().includes("401")) {
        return;
      }
      consoleErrors.push(msg.text());
    }
  });
  page.on("response", (res) => {
    const url = res.url();
    if (url.includes("/api/")) {
      apiResponses.push({ url, status: res.status() });
    }
  });

  await page.goto("/");

  // 1-2. Dashboard loads & Authentication works (rejects bad token, accepts valid token)
  const e2eToken = process.env.E2E_API_TOKEN;
  if (e2eToken) {
    await expect(page.getByRole("heading", { name: "VoiceGuard AI Access" })).toBeVisible();
    expectAuthFailure = true;
    await page.getByTestId("auth-token-input").fill("invalid-token");
    await page.getByTestId("auth-submit-btn").click();
    await expect(page.getByTestId("auth-error-banner")).toBeVisible();
    expectAuthFailure = false;

    await page.getByTestId("auth-token-input").fill(e2eToken);
    await page.getByTestId("auth-submit-btn").click();
  }

  // 3. Overview metrics load
  await expect(page.getByRole("heading", { name: "Safety & Invariant Overview" })).toBeVisible();
  await expect(page.getByTestId("overview-last-updated")).toBeVisible();
  await page.getByTestId("range-24h").click();
  await page.getByTestId("range-all").click();

  // Verify sidebar review badge matches Human Review active queue count
  const badgeText = (await page.getByTestId("sidebar-review-badge").textContent())?.trim();
  await page.getByTestId("nav-reviews").click();
  await expect(page.getByRole("heading", { name: "Human Review & Escalation Center" })).toBeVisible();
  if (badgeText) {
    await expect(page.getByText(`Priority Review Queue (${badgeText})`)).toBeVisible();
  }

  // 4. Ingest an isolated critical PII call from UI modal (works in both eager & async Celery/Nginx modes)
  const isolatedCallId = `CALL-E2E-PW-${Date.now()}`;
  await page.getByTestId("open-ingest-modal").click();
  await page.locator("#ingest-call-id").fill(isolatedCallId);
  await page.getByTestId("submit-ingest-call").click();
  await expect(page.getByTestId("ingest-success-banner")).toContainText(/ESCALATED|COMPLETED|QUEUED/, {
    timeout: 15000,
  });
  await page.getByRole("button", { name: "Close dialog" }).click();

  // 5-7. Human Review queue loads, reviewer opens isolated incident, and escalation resolution works
  await page.getByTestId("nav-reviews").click();
  const targetQueueBtn = page.getByRole("button", { name: new RegExp(isolatedCallId) });
  // Poll gently via refresh navigation if Celery worker is finishing async analysis
  for (let attempt = 0; attempt < 10; attempt += 1) {
    if (await targetQueueBtn.isVisible().catch(() => false)) {
      break;
    }
    await page.waitForTimeout(500);
    await page.getByTestId("nav-calls").click();
    await page.getByTestId("nav-reviews").click();
  }
  await expect(targetQueueBtn).toBeVisible({ timeout: 15000 });
  await targetQueueBtn.click();
  await expect(page.getByRole("heading", { name: isolatedCallId })).toBeVisible();

  await page.locator("#reviewer-comment").fill("E2E verified PII escalation remediation");
  await page.getByRole("button", { name: "Resolve Incident" }).click();
  const confirmBtn = page.getByRole("button", { name: "Confirm Resolution" });
  if (await confirmBtn.isVisible().catch(() => false)) {
    await confirmBtn.click();
  }
  await expect(page.getByRole("status")).toContainText("Incident status updated to RESOLVED", {
    timeout: 10000,
  });

  // 8. Call Explorer displays call records & detail panel opens
  await page.getByTestId("nav-calls").click();
  await expect(page.getByRole("heading", { name: "Call Explorer" })).toBeVisible();
  await expect(page.getByText(isolatedCallId).first()).toBeVisible({ timeout: 10000 });
  await page.getByText(isolatedCallId).first().click();

  // 9. Violation Center displays findings
  await page.getByTestId("nav-violations").click();
  await expect(page.getByRole("heading", { name: "Violation Center" })).toBeVisible();
  await expect(page.getByText(/^ID: /).first()).toBeVisible({ timeout: 10000 });

  // Agent Safety Performance & Policy Management
  await page.getByTestId("nav-agents").click();
  await expect(page.getByRole("heading", { name: "Agent Safety Performance" })).toBeVisible();

  await page.getByTestId("nav-policies").click();
  await expect(page.getByRole("heading", { name: "Policy & Invariant Management" })).toBeVisible();
  await expect(page.getByText(/Active Policy: v\d+/)).toBeVisible();

  // 10. Audit Logs display records and verify cryptographic hash chain
  await page.getByTestId("nav-audit").click();
  await expect(page.getByRole("heading", { name: "Tamper-Evident Audit Logs" })).toBeVisible();
  await expect(page.locator("table tbody tr").first()).toBeVisible({ timeout: 10000 });
  await page.getByTestId("verify-audit-chain-btn").click();
  await expect(page.getByTestId("audit-verification-banner")).toContainText("Cryptographic Hash Chain Verified", {
    timeout: 15000,
  });

  // System Performance
  await page.getByTestId("nav-system").click();
  await expect(page.getByRole("heading", { name: "System Performance & Worker Telemetry" })).toBeVisible();
  await expect(page.getByText(/Local Demo Mode|Worker Queue Mode/).first()).toBeVisible();

  // 11. Reports page loads & CSV export succeeds
  await page.getByTestId("nav-reports").click();
  await expect(page.getByRole("heading", { name: "Compliance & Executive Reports" })).toBeVisible();
  const [download] = await Promise.all([
    page.waitForEvent("download"),
    page.getByTestId("export-csv-btn").click(),
  ]);
  const dlStream = await download.createReadStream();
  let csvContent = "";
  if (dlStream) {
    for await (const chunk of dlStream) {
      csvContent += chunk.toString();
      if (csvContent.length > 512) break;
    }
  }
  expect(csvContent).toContain("call_id");

  // Sign out, verify RBAC non-admin (AUDITOR) hides restricted nav + blocks direct URL navigation, then re-auth ADMIN
  await expect(page.getByText("Version 1.0.0 · Built for reliable voice agent monitoring")).toBeVisible();
  if (e2eToken) {
    await expect(page.getByTestId("sidebar-role-badge")).toContainText("ADMIN");
    const audUsername = `e2e.auditor.${Date.now()}`;
    const audPass = "AuditorE2EPass!99";
    await page.getByTestId("nav-users").click();
    await expect(page.getByRole("heading", { name: /User & RBAC Access Management/ })).toBeVisible();
    await page.getByPlaceholder(/Username/i).fill(audUsername);
    await page.getByPlaceholder(/Email address/i).fill(`${audUsername}@voiceguard.test`);
    await page.getByPlaceholder(/Full name/i).fill("E2E Auditor User");
    await page.getByLabel("New user role").selectOption("AUDITOR");
    await page.getByPlaceholder(/Password/i).fill(audPass);
    await page.getByRole("button", { name: "Create User" }).click();
    await expect(page.getByRole("status")).toContainText(audUsername);

    await page.getByTestId("sign-out-btn").click();
    await expect(page.getByRole("heading", { name: "VoiceGuard AI Access" })).toBeVisible();
    await page.getByTestId("auth-mode-credentials").click();
    await page.getByTestId("auth-username-input").fill(audUsername);
    await page.getByTestId("auth-password-input").fill(audPass);
    await page.getByTestId("auth-submit-btn").click();

    await expect(page.getByTestId("sidebar-role-badge")).toContainText("AUDITOR");
    await expect(page.getByTestId("nav-audit")).toBeVisible();
    await expect(page.getByTestId("nav-reports")).toBeVisible();
    await expect(page.getByTestId("nav-policies")).toHaveCount(0);
    await expect(page.getByTestId("nav-reviews")).toHaveCount(0);
    await expect(page.getByTestId("nav-users")).toHaveCount(0);
    await expect(page.getByTestId("open-ingest-modal")).toHaveCount(0);

    // Direct URL navigation to restricted route shows explicit 403 Access Denied panel
    await page.goto("/#policies");
    await expect(page.getByTestId("rbac-access-denied")).toBeVisible();

    await page.getByTestId("sign-out-btn").click();
    await expect(page.getByRole("heading", { name: "VoiceGuard AI Access" })).toBeVisible();
    await page.getByTestId("auth-token-input").fill(e2eToken);
    await page.getByTestId("auth-submit-btn").click();
    await expect(page.getByRole("heading", { name: "Safety & Invariant Overview" })).toBeVisible();
  }
  await page.setViewportSize({ width: 390, height: 844 });
  await page.getByRole("button", { name: "Open navigation menu" }).click();
  await expect(page.getByRole("button", { name: "Close navigation menu" })).toBeVisible();

  // 12. Verify Nginx same-origin API routing & zero console/page/5xx errors
  const expectedOrigin = baseURL ? new URL(baseURL).origin : "";
  expect(apiResponses.length).toBeGreaterThan(5);
  for (const r of apiResponses) {
    if (expectedOrigin) {
      expect(new URL(r.url).origin).toBe(expectedOrigin);
    }
    expect(r.status).toBeLessThan(500);
  }
  expect(pageErrors).toEqual([]);
  expect(consoleErrors).toEqual([]);
});
