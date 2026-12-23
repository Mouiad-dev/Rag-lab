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

function accountButton(page: Page, dict: Record<string, string> = en) {
  return page.getByRole("button", { name: `${t("shell.account", dict)}: e2e-admin` });
}

function pageTitle(page: Page) {
  return page.getByRole("heading", { level: 2 }).first();
}

test("the old routes redirect to the current pages", async ({ page }) => {
  for (const [from, to] of [
    ["/documents", /\/files$/],
    ["/chunking", /\/dev\/chunking$/],
    ["/tasks", /\/inbox$/],
  ] as const) {
    await test.step(from, async () => {
      await page.goto(from);
      await expect(page).toHaveURL(to);
    });
  }
});

test("/dev/overview shows the flow heading and an ordered list of the 12 steps", async ({
  page,
}) => {
  await page.goto("/dev/overview");
  // The For dev page owns the one h1; the flow title is a level 2 heading inside it.
  await expect(page.getByRole("heading", { level: 1 })).toHaveText(t("nav.dev"));
  await expect(page.getByRole("heading", { level: 1 })).toHaveCount(1);
  await expect(pageTitle(page)).toHaveText(t("flow.page.title"));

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
  // The stubbed session is signed in, so the account menu is shown and there is no dev banner.
  await expect(accountButton(page)).toBeVisible();
  await expect(page.getByRole("status").filter({ hasText: t("auth.dev_banner") })).toHaveCount(0);
});

test("a step link on /dev/overview opens that step page", async ({ page }) => {
  await page.goto("/dev/overview");
  await stepList(page)
    .getByRole("link", { name: stepTitle("chunk"), exact: true })
    .click();
  await expect(page).toHaveURL(/\/dev\/chunking$/);
  await expect(pageTitle(page)).toHaveText(t("chunking.title"));
  await expect(page.getByText("Step 5 of 12", { exact: true })).toBeVisible();
  await expect(strip(page).getByRole("link")).toHaveCount(12);
});

test("selecting a canvas node updates the Inspector and its Open screen link navigates", async ({
  page,
}) => {
  await page.goto("/dev/overview");
  const canvas = page.getByRole("region", { name: t("flow.page.canvas") });
  const panel = inspector(page);
  await expect(panel).toContainText(t("flow.step.upload.what"));

  const node = canvas.getByRole("button", { name: /Retrieve/ });
  await node.click();
  await expect(node).toHaveAttribute("aria-pressed", "true");
  await expect(panel).toContainText(t("flow.step.retrieve.what"));
  await expect(panel).not.toContainText(t("flow.step.upload.what"));

  await canvas.getByRole("link", { name: "Open screen: Retrieve" }).click();
  await expect(page).toHaveURL(/\/dev\/retrieval$/);
  await expect(pageTitle(page)).toHaveText(t("retrieval.title"));
});

test("the step strip moves between steps", async ({ page }) => {
  await page.goto("/dev/files");
  await expect(strip(page).getByRole("link")).toHaveCount(12);
  await expect(page.getByText("Step 1 of 12", { exact: true })).toBeVisible();

  await strip(page)
    .getByRole("link", { name: stripLinkName(6, "Index") })
    .click();
  await expect(page).toHaveURL(/\/dev\/pipelines$/);
  await expect(pageTitle(page)).toHaveText(t("pipelines.title"));
  await expect(page.getByText("Step 6 of 12", { exact: true })).toBeVisible();

  await strip(page)
    .getByRole("link", { name: stripLinkName(10, "Generate") })
    .click();
  await expect(page).toHaveURL(/\/dev\/assistant$/);
  await expect(page.getByText("Step 10 of 12", { exact: true })).toBeVisible();

  await strip(page)
    .getByRole("link", { name: stripLinkName(5, "Chunk") })
    .click();
  await expect(page).toHaveURL(/\/dev\/chunking$/);
  await expect(page.getByText("Step 5 of 12", { exact: true })).toBeVisible();
});

// Regression: the strip used TanStack <Link>, which forced aria-current="page" on every
// link to the current route (steps 1-4 share /documents). StepPage now renders plain anchors.
test("the step strip marks exactly the current step with aria-current=step", async ({ page }) => {
  await page.goto("/dev/files");
  await expect(strip(page).getByRole("link")).toHaveCount(12);
  await expect(strip(page).locator('[aria-current="step"]')).toHaveCount(1);
  await expect(strip(page).locator('[aria-current="page"]')).toHaveCount(0);
  await expect(strip(page).getByRole("link", { name: stripLinkName(1, "Upload") })).toHaveAttribute(
    "aria-current",
    "step",
  );
});

const STEP_PAGES = [
  { route: "/dev/files", topic: "upload", n: 1, title: "flow.step.upload.title" },
  { route: "/dev/chunking", topic: "chunk", n: 5, title: "chunking.title" },
  { route: "/dev/pipelines", topic: "index", n: 6, title: "pipelines.title" },
  { route: "/dev/retrieval", topic: "retrieve", n: 7, title: "retrieval.title" },
  { route: "/dev/assistant", topic: "generate", n: 10, title: "assistant.title" },
  { route: "/dev/experiments", topic: "evaluate", n: 12, title: "experiments.title" },
];

test("each step page has one h1 (For dev), its title, step number, a 12-link strip and the Inspector", async ({
  page,
}) => {
  for (const p of STEP_PAGES) {
    await test.step(p.route, async () => {
      await page.goto(p.route);
      await expect(page.getByRole("heading", { level: 1 })).toHaveText(t("nav.dev"));
      await expect(page.getByRole("heading", { level: 1 })).toHaveCount(1);
      await expect(pageTitle(page)).toHaveText(t(p.title));
      await expect(page.getByText(`Step ${String(p.n)} of 12`, { exact: true })).toBeVisible();
      await expect(strip(page).getByRole("link")).toHaveCount(12);
      const panel = inspector(page);
      await expect(panel.getByRole("heading", { name: t("inspector.what") })).toBeVisible();
      await expect(panel).toContainText(t(`flow.step.${p.topic}.what`));
    });
  }
});

test("switching to Arabic sets rtl and the flow stays usable", async ({ page }) => {
  await page.goto("/dev/overview");
  await expect(pageTitle(page)).toHaveText(t("flow.page.title"));
  await page.getByRole("button", { name: /^Switch language/ }).click();

  await expect(page.locator("html")).toHaveAttribute("dir", "rtl");
  await expect(pageTitle(page)).toHaveText(t("flow.page.title", ar));
  await expect(stepList(page, ar).getByRole("listitem")).toHaveCount(12);

  await stepList(page, ar)
    .getByRole("link", { name: stepTitle("chunk", ar), exact: true })
    .click();
  await expect(page).toHaveURL(/\/dev\/chunking$/);
  await expect(page.locator("html")).toHaveAttribute("dir", "rtl");
  await expect(pageTitle(page)).toHaveText(t("chunking.title", ar));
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
    for (const route of ["/dev/overview", "/dev/files", "/dev/chunking"]) {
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
