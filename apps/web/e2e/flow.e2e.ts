import { expect, test, type Page } from "@playwright/test";
import { STEPS, ar, en, stepTitle, stubBackend, type StubLog } from "./stubs.ts";

let log: StubLog;

test.beforeEach(async ({ page }) => {
  log = await stubBackend(page);
});

test.afterEach(() => {
  // Nothing may leave the dev server origin.
  expect(log.blocked, "requests to other hosts").toEqual([]);
});

function t(key: string, dict: Record<string, string> = en): string {
  const v = dict[key];
  if (v === undefined) throw new Error(`missing i18n key ${key}`);
  return v;
}

function escapeRe(s: string): string {
  return s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

/** A strip link's accessible name is its number plus its title ("6Index" or "6 Index"). */
function stripLinkName(n: number, title: string): RegExp {
  return new RegExp(`^\\s*${String(n)}\\s*${escapeRe(title)}\\s*$`);
}

function stepList(page: Page, dict: Record<string, string> = en) {
  return page
    .locator("section", { has: page.getByRole("heading", { name: t("flow.page.steps", dict) }) })
    .getByRole("list");
}

function strip(page: Page, dict: Record<string, string> = en) {
  return page.getByRole("navigation", { name: t("flow.strip", dict) });
}

function inspector(page: Page, dict: Record<string, string> = en) {
  return page.getByRole("complementary", { name: t("inspector.drawer.title", dict) });
}

test("/ redirects to /flow with the heading and an ordered list of the 12 steps", async ({
  page,
}) => {
  await page.goto("/");
  await expect(page).toHaveURL(/\/flow$/);
  await expect(page.getByRole("heading", { level: 1 })).toHaveText(t("flow.page.title"));
  await expect(page.getByRole("heading", { level: 1 })).toHaveCount(1);

  const items = stepList(page).getByRole("listitem");
  await expect(items).toHaveCount(12);
  for (const [i, step] of STEPS.entries()) {
    await expect(items.nth(i).getByRole("link")).toHaveText(stepTitle(step.id));
    await expect(items.nth(i)).toContainText(String(i + 1));
  }
  // Counts come from the stubbed API: 3 documents, empty index and experiment lists.
  await expect(items.nth(0)).toContainText("3 documents");
  await expect(items.nth(5)).toContainText("0 index versions");
  await expect(items.nth(11)).toContainText("0 experiments");
  // The stubbed /auth/me is a dev-mode user, so the dev banner is shown.
  await expect(page.getByRole("status").filter({ hasText: t("auth.dev_banner") })).toBeVisible();
});

test("a step link on /flow opens that step page", async ({ page }) => {
  await page.goto("/flow");
  await stepList(page)
    .getByRole("link", { name: stepTitle("chunk"), exact: true })
    .click();
  await expect(page).toHaveURL(/\/chunking$/);
  await expect(page.getByRole("heading", { level: 1 })).toHaveText(t("chunking.title"));
  await expect(page.getByText("Step 5 of 12", { exact: true })).toBeVisible();
  await expect(strip(page).getByRole("link")).toHaveCount(12);
});

test("selecting a canvas node updates the Inspector and its Open screen link navigates", async ({
  page,
}) => {
  await page.goto("/flow");
  const canvas = page.getByRole("region", { name: t("flow.page.canvas") });
  const panel = inspector(page);
  await expect(panel).toContainText(t("flow.step.upload.what"));

  const node = canvas.getByRole("button", { name: /Retrieve/ });
  await node.click();
  await expect(node).toHaveAttribute("aria-pressed", "true");
  await expect(panel).toContainText(t("flow.step.retrieve.what"));
  await expect(panel).not.toContainText(t("flow.step.upload.what"));

  await canvas.getByRole("link", { name: "Open screen: Retrieve" }).click();
  await expect(page).toHaveURL(/\/retrieval$/);
  await expect(page.getByRole("heading", { level: 1 })).toHaveText(t("retrieval.title"));
});

test("the step strip moves between steps", async ({ page }) => {
  await page.goto("/documents");
  await expect(strip(page).getByRole("link")).toHaveCount(12);
  await expect(page.getByText("Step 1 of 12", { exact: true })).toBeVisible();

  await strip(page)
    .getByRole("link", { name: stripLinkName(6, "Index") })
    .click();
  await expect(page).toHaveURL(/\/pipelines$/);
  await expect(page.getByRole("heading", { level: 1 })).toHaveText(t("pipelines.title"));
  await expect(page.getByText("Step 6 of 12", { exact: true })).toBeVisible();

  await strip(page)
    .getByRole("link", { name: stripLinkName(10, "Generate") })
    .click();
  await expect(page).toHaveURL(/\/assistant$/);
  await expect(page.getByText("Step 10 of 12", { exact: true })).toBeVisible();

  await strip(page)
    .getByRole("link", { name: stripLinkName(5, "Chunk") })
    .click();
  await expect(page).toHaveURL(/\/chunking$/);
  await expect(page.getByText("Step 5 of 12", { exact: true })).toBeVisible();
});

// Regression: the strip used TanStack <Link>, which forced aria-current="page" on every
// link to the current route (steps 1-4 share /documents). StepPage now renders plain anchors.
test("the step strip marks exactly the current step with aria-current=step", async ({ page }) => {
  await page.goto("/documents");
  await expect(strip(page).getByRole("link")).toHaveCount(12);
  await expect(strip(page).locator('[aria-current="step"]')).toHaveCount(1);
  await expect(strip(page).locator('[aria-current="page"]')).toHaveCount(0);
  await expect(strip(page).getByRole("link", { name: stripLinkName(1, "Upload") })).toHaveAttribute(
    "aria-current",
    "step",
  );
});

const STEP_PAGES = [
  { route: "/documents", topic: "upload", n: 1, h1: "documents.title" },
  { route: "/chunking", topic: "chunk", n: 5, h1: "chunking.title" },
  { route: "/pipelines", topic: "index", n: 6, h1: "pipelines.title" },
  { route: "/retrieval", topic: "retrieve", n: 7, h1: "retrieval.title" },
  { route: "/assistant", topic: "generate", n: 10, h1: "assistant.title" },
];

test("each step page has one h1, its step number, a 12-link strip and the Inspector", async ({
  page,
}) => {
  for (const p of STEP_PAGES) {
    await test.step(p.route, async () => {
      await page.goto(p.route);
      await expect(page.getByRole("heading", { level: 1 })).toHaveText(t(p.h1));
      await expect(page.getByRole("heading", { level: 1 })).toHaveCount(1);
      await expect(page.getByText(`Step ${String(p.n)} of 12`, { exact: true })).toBeVisible();
      await expect(strip(page).getByRole("link")).toHaveCount(12);
      const panel = inspector(page);
      await expect(panel.getByRole("heading", { name: t("inspector.what") })).toBeVisible();
      await expect(panel).toContainText(t(`flow.step.${p.topic}.what`));
    });
  }
  // /experiments is a plain page (not StepPage): one h1 and no step strip.
  await test.step("/experiments", async () => {
    await page.goto("/experiments");
    await expect(page.getByRole("heading", { level: 1 })).toHaveText(t("experiments.title"));
    await expect(page.getByRole("heading", { level: 1 })).toHaveCount(1);
  });
});

test("switching to Arabic sets rtl and the flow stays usable", async ({ page }) => {
  await page.goto("/flow");
  await expect(page.getByRole("heading", { level: 1 })).toHaveText(t("flow.page.title"));
  await page.getByRole("button", { name: /^Switch language/ }).click();

  await expect(page.locator("html")).toHaveAttribute("dir", "rtl");
  await expect(page.getByRole("heading", { level: 1 })).toHaveText(t("flow.page.title", ar));
  await expect(stepList(page, ar).getByRole("listitem")).toHaveCount(12);

  await stepList(page, ar)
    .getByRole("link", { name: stepTitle("chunk", ar), exact: true })
    .click();
  await expect(page).toHaveURL(/\/chunking$/);
  await expect(page.locator("html")).toHaveAttribute("dir", "rtl");
  await expect(page.getByRole("heading", { level: 1 })).toHaveText(t("chunking.title", ar));
  await expect(strip(page, ar).getByRole("link")).toHaveCount(12);
  await expect(inspector(page, ar)).toContainText(t("flow.step.chunk.what", ar));
});

test.describe("phone width", () => {
  test.use({ viewport: { width: 375, height: 812 } });

  async function expectNoHorizontalScroll(page: Page) {
    await expect
      .poll(() =>
        page.evaluate(
          () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
        ),
      )
      .toBeLessThanOrEqual(0);
  }

  test("pages have no horizontal scroll and the Inspector opens as a sheet", async ({ page }) => {
    for (const route of ["/flow", "/documents", "/chunking"]) {
      await test.step(route, async () => {
        await page.goto(route);
        await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
        await expectNoHorizontalScroll(page);
      });
    }
    // At this width the side panel is a button that opens a dialog sheet.
    await page.getByRole("button", { name: t("inspector.open") }).click();
    const sheet = page.getByRole("dialog", { name: t("inspector.drawer.title") });
    await expect(sheet.getByRole("heading", { name: t("inspector.what") })).toBeVisible();
    await expect(sheet).toContainText(t("flow.step.chunk.what"));
  });
});
