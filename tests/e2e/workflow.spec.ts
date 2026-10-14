import { expect, test } from "@playwright/test";
import path from "node:path";
import fs from "node:fs";
import os from "node:os";

/** Full research workflow from the project specification (section 22, steps 1–14). */
test("complete FinSight workflow persists across reloads", async ({ page }) => {
  const email = `e2e-${Date.now()}@finsight.example`;
  const password = "E2ePassword123";

  // 1. Register
  await page.goto("/register");
  await page.getByLabel("Full name (optional)").fill("E2E Tester");
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password", { exact: true }).fill(password);
  await page.getByLabel("Confirm password").fill(password);
  await page.getByRole("checkbox").check();
  await page.getByRole("button", { name: "Create account" }).click();

  // 2. Dashboard
  await page.waitForURL("**/app");
  await expect(page.getByRole("heading", { name: /Good (morning|afternoon|evening)/ })).toBeVisible();

  // 3./4. Data sources: honest status and demo data present (seeded) or loadable
  await page.goto("/app/data-sources");
  await expect(page.getByText("Synthetic demonstration dataset")).toBeVisible();
  await expect(page.getByText("needs credentials").first()).toBeVisible();

  // 5. Upload a CSV
  const csv = path.join(os.tmpdir(), `e2e-prices-${Date.now()}.csv`);
  fs.writeFileSync(csv, "Date,Symbol,Open,High,Low,Close,Volume\n" +
    ["2024-01-01", "2024-01-02", "2024-01-03", "2024-01-04", "2024-01-05", "2024-01-08", "2024-01-09", "2024-01-10"].map((d, i) =>
      `${d},TESTCO.NS,${100 + i},${102 + i},${99 + i},${i === 3 ? 600 : 101 + i},1000`).join("\n") + "\n2024-01-10,TESTCO.NS,107,109,106,108,1000\n");
  await page.goto("/app/data-quality");
  await page.locator('input[type="file"]').setInputFiles(csv);
  await expect(page.getByText(/Uploaded .* rows/)).toBeVisible();

  // 6. Run cleaning pipeline (background job)
  await page.getByRole("button", { name: "Run cleaning" }).click();
  await expect(page.getByRole("button", { name: "Audit report" })).toBeVisible({ timeout: 60_000 });

  // 7. Inspect the audit report (download) and audit trail
  const reportDl = page.waitForEvent("download");
  await page.getByRole("button", { name: "Audit report" }).click();
  expect((await reportDl).suggestedFilename()).toMatch(/cleaning_audit_\d+\.json/);
  await page.getByRole("tab", { name: "Audit trail" }).click();
  await expect(page.locator("tbody").getByText("Duplicate Record").first()).toBeVisible();

  // 8./9. Analyse a news item and review evidence & sentiment separately
  await page.goto("/app/credibility");
  await page.getByRole("button", { name: /Example 1/ }).click();
  await page.getByRole("button", { name: "Analyse", exact: true }).click();
  await expect(page.getByText("Credibility (separate quantities)")).toBeVisible();
  await expect(page.getByText("Financial sentiment (tone only)")).toBeVisible();
  await expect(page.getByText("Claims & primary-source evidence")).toBeVisible();

  // 10. Create a paper portfolio and place a simulated order
  await page.goto("/app/portfolio");
  await page.getByRole("button", { name: "New portfolio" }).first().click();
  await page.getByLabel("Name").fill("E2E paper");
  await page.getByRole("button", { name: "Create", exact: true }).click();
  await expect(page.getByText("SIMULATED — paper trading only", { exact: false }).first()).toBeVisible();
  await page.getByLabel(/Quantity/).fill("5");
  await page.getByRole("button", { name: /Place simulated buy order/ }).click();
  await expect(page.getByText(/filled/).first()).toBeVisible();

  // 11. Run a small baseline backtest
  await page.goto("/app/backtests");
  await page.getByRole("button", { name: /New backtest/ }).click();
  await page.getByLabel("Name").fill("E2E baseline");
  await page.getByLabel("Max folds").fill("2");
  await page.getByRole("button", { name: "Run backtest" }).click();
  await page.waitForURL(/\/app\/backtests\/\d+/);

  // 12. Inspect performance metrics once the worker finishes
  await expect(page.getByText("Performance metrics")).toBeVisible({ timeout: 180_000 });
  await expect(page.getByText("Sharpe (net, rf adj.)")).toBeVisible();
  const btUrl = page.url();

  // 13. Export a report
  await page.getByRole("button", { name: "Create report" }).click();
  await page.waitForURL(/\/app\/reports/);
  const pdf = page.waitForEvent("download");
  await page.getByRole("button", { name: "PDF" }).click();
  expect((await pdf).suggestedFilename()).toMatch(/finsight_report_\d+\.pdf/);

  // 14. Persistence after reload
  await page.goto(btUrl);
  await page.reload();
  await expect(page.getByText("Performance metrics")).toBeVisible();
  await page.goto("/app/portfolio");
  await page.reload();
  await expect(page.getByLabel("Portfolio", { exact: true })).toContainText("E2E paper");
  await expect(page.locator("tbody tr").first()).toBeVisible(); // the simulated holding survived the reload
});
