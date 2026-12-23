import { expect, test, type Page } from "@playwright/test";
import { en, stubBackend, type StubLog } from "./stubs.ts";

// P9.6 review follow-ups: the inspector says where its techniques come from on /experiments,
// the catalogue shows a safe error fallback, and narrow screens open the inspector as a sheet.
// All API traffic is stubbed (stubs.ts); per-test routes registered later take precedence.

let log: StubLog;

test.beforeEach(async ({ page }) => {
  log = await stubBackend(page);
});

test.afterEach(() => {
  expect(log.blocked, "requests to other hosts").toEqual([]);
});

function t(key: string, vars: Record<string, string> = {}): string {
  const v = en[key];
  if (v === undefined) throw new Error(`missing i18n key ${key}`);
  return v.replace(/\{\{(\w+)\}\}/g, (_, name: string) => vars[name] ?? `{{${name}}}`);
}

// Match on the path only; list requests carry a query string.
function apiPath(suffix: string): (url: URL) => boolean {
  const re = new RegExp(`^/api/v1/projects/[^/]+/${suffix}$`);
  return (url) => re.test(url.pathname);
}

function summary() {
  return {
    id: "e1",
    run_id: "run-e1",
    recorded_at: "2026-02-02T00:00:00Z",
    recorded_by: "dev",
    dataset_id: "ds",
    dataset_version: "3",
    code_version: "abc123",
    results_sha256: "b".repeat(64),
    splits: ["dev"],
    techniques: [{ label: "bm25-a", technique_id: "R07" }],
  };
}

async function stubExperiments(page: Page): Promise<void> {
  await page.route(apiPath("experiments"), (route) =>
    route.fulfill({
      status: 200,
      json: { items: [summary()], next_before: null, next_before_id: null },
    }),
  );
  await page.route(apiPath("experiments/e1"), (route) =>
    route.fulfill({ status: 200, json: { ...summary(), results: {} } }),
  );
}

async function stubCatalogueError(page: Page, status: number, body: unknown): Promise<void> {
  await page.route(apiPath("catalogue/techniques"), (route) =>
    route.fulfill({ status, json: body }),
  );
}

function inspector(page: Page) {
  return page.getByRole("complementary", { name: t("inspector.drawer.title") });
}

test("experiments: the inspector labels techniques as used in the selected run", async ({
  page,
}) => {
  await stubExperiments(page);
  await page.goto("/dev/experiments");
  const panel = inspector(page);
  await expect(panel).toContainText(t("experiments.inspector.none"));
  await expect(panel).not.toContainText(t("inspector.techniques.selected_run"));

  const view = page.getByRole("button", { name: t("experiments.view") });
  await view.click();
  await expect(view).toHaveAttribute("aria-pressed", "true");
  await expect(panel).toContainText(t("inspector.techniques.selected_run"));
  await expect(panel).toContainText("R07");
  // Not the wording for a live last run or for a page-level choice.
  await expect(panel).not.toContainText(t("inspector.techniques.used"));
  await expect(panel).not.toContainText(t("inspector.techniques.config"));
});

test("catalogue: a registry outage shows the plain unavailable message", async ({ page }) => {
  await stubCatalogueError(page, 503, {
    error: {
      code: "technique_registry_unavailable",
      message: "x",
      request_id: "r",
      retryable: true,
    },
  });
  await page.goto("/dev/catalogue");
  await expect(page.getByRole("heading", { level: 2, name: t("catalogue.title") })).toBeVisible();
  await expect(page.getByText(t("catalogue.unavailable"))).toBeVisible();
  await expect(page.getByRole("table")).toHaveCount(0);
});

test("catalogue: an unexpected error body shows only the generic code", async ({ page }) => {
  // Not an API error shape: the page must not echo arbitrary server text.
  await stubCatalogueError(page, 500, { detail: "<b>Traceback</b> secret=abc" });
  await page.goto("/dev/catalogue");
  await expect(
    page.getByText(t("catalogue.error", { code: "catalogue_request_failed" })),
  ).toBeVisible();
  await expect(page.getByText(/Traceback|secret=abc/)).toHaveCount(0);
});

test.describe("narrow screen (375 px)", () => {
  test.use({ viewport: { width: 375, height: 812 } });

  // The old /tasks page moved to /inbox, which has no Inspector, so it is not listed here.
  for (const route of ["/dev/pipelines", "/dev/experiments", "/dev/catalogue", "/dev/scout"]) {
    test(`${route}: the inspector opens as a sheet and Escape returns focus`, async ({ page }) => {
      await page.goto(route);
      await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
      // The side panel is hidden at this width; a button opens it instead.
      await expect(inspector(page)).toBeHidden();
      const trigger = page.getByRole("button", { name: t("inspector.open") });
      await expect(trigger).toBeVisible();
      const box = await trigger.boundingBox();
      expect(box?.width ?? 0).toBeGreaterThanOrEqual(24);
      expect(box?.height ?? 0).toBeGreaterThanOrEqual(24);

      await trigger.click();
      const sheet = page.getByRole("dialog", { name: t("inspector.drawer.title") });
      await expect(sheet.getByRole("heading", { name: t("inspector.what") })).toBeVisible();
      await page.keyboard.press("Escape");
      await expect(sheet).toBeHidden();
      await expect(trigger).toBeFocused();
    });
  }
});
