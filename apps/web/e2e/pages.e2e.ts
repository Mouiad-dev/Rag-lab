import { expect, test, type Page } from "@playwright/test";
import {
  APPROVAL_TOOL,
  FILE_NAMES,
  KEY_LAST4,
  ar,
  en,
  stubBackend,
  type StubLog,
} from "./stubs.ts";

// Light checks of the v1.2 pages (Accuracy, For dev Keys, Files, Inbox) in English and Arabic.
// Read only: nothing is confirmed, so no write reaches the stubs. Arabic text is read from
// src/i18n/locales/ar.json through stubs.ts, so this file stays ASCII.

let log: StubLog;

test.afterEach(() => {
  expect(log.blocked, "requests to other hosts").toEqual([]);
  expect(
    log.unknown.filter((entry) => !entry.startsWith("GET ")),
    "writes that reached the fallback stub",
  ).toEqual([]);
});

function tr(dict: Record<string, string>, key: string, vars: Record<string, string> = {}): string {
  const v = dict[key];
  if (v === undefined) throw new Error(`missing i18n key ${key}`);
  return v.replace(/\{\{(\w+)\}\}/g, (_, name: string) => vars[name] ?? `{{${name}}}`);
}

async function open(page: Page, lang: "en" | "ar", route: string): Promise<void> {
  // The language is stored in localStorage (src/i18n/index.ts); set it before the app starts.
  await page.addInitScript((value) => {
    window.localStorage.setItem("ragf.lang", value);
  }, lang);
  await page.goto(route);
  await expect(page.locator("html")).toHaveAttribute("dir", lang === "ar" ? "rtl" : "ltr");
}

async function expectOneH1(page: Page, name: string): Promise<void> {
  await expect(page.getByRole("heading", { level: 1 })).toHaveCount(1);
  await expect(page.getByRole("heading", { level: 1 })).toHaveText(name);
}

for (const lang of ["en", "ar"] as const) {
  const dict = lang === "ar" ? ar : en;

  test.describe(`pages (${lang})`, () => {
    test.beforeEach(async ({ page }) => {
      log = await stubBackend(page);
    });

    test("/accuracy shows its title and Not recorded", async ({ page }) => {
      await open(page, lang, "/accuracy");
      await expectOneH1(page, tr(dict, "accuracy.title"));
      await expect(page.getByText(tr(dict, "accuracy.notRecorded")).first()).toBeVisible();
    });

    test("/dev/keys shows only the masked key", async ({ page }) => {
      await open(page, lang, "/dev/keys");
      // The For dev page owns the one h1; the keys title is a level 2 heading inside it.
      await expectOneH1(page, tr(dict, "nav.dev"));
      await expect(
        page.getByRole("heading", { level: 2, name: tr(dict, "keys.title") }),
      ).toBeVisible();
      await expect(page.getByText("E2E key", { exact: true })).toBeVisible();

      const mask = tr(dict, "keys.last4", { last4: KEY_LAST4 });
      const line = page.getByText(mask);
      await expect(line).toHaveCount(1);
      // Nothing around the mask: the line ends with it and no element carries more of the key.
      expect((await line.textContent())?.endsWith(mask)).toBe(true);
      await expect(
        page.getByText(new RegExp(`.${KEY_LAST4}`)).filter({ hasNotText: mask }),
      ).toHaveCount(0);
      await expect(page.locator("input")).toHaveCount(0);
    });

    test("/files shows both rows", async ({ page }) => {
      await open(page, lang, "/files");
      await expectOneH1(page, tr(dict, "files.title"));
      const table = page.getByRole("table", { name: tr(dict, "files.list.label") });
      for (const name of FILE_NAMES) {
        await expect(table.getByText(name, { exact: true })).toBeVisible();
      }
      await expect(table.getByRole("row")).toHaveCount(FILE_NAMES.length + 1);
    });

    test("/inbox shows the approval and the task", async ({ page }) => {
      await open(page, lang, "/inbox");
      await expectOneH1(page, tr(dict, "inbox.title"));

      const approvals = page.getByRole("list", { name: tr(dict, "inbox.approvals") });
      await expect(
        approvals.getByText(tr(dict, "inbox.use", { tool: APPROVAL_TOOL })),
      ).toBeVisible();
      await expect(
        approvals.getByRole("button", { name: tr(dict, "inbox.approve"), exact: true }),
      ).toBeEnabled();
      await expect(
        approvals.getByRole("button", { name: tr(dict, "inbox.reject"), exact: true }),
      ).toBeEnabled();

      await page.getByRole("button", { name: tr(dict, "inbox.tab.tasks"), exact: true }).click();
      const tasks = page.getByRole("list", { name: tr(dict, "inbox.tab.tasks") });
      await expect(tasks.getByText(tr(dict, "inbox.tasks.type.index"))).toBeVisible();
      await expect(
        tasks.getByRole("button", { name: tr(dict, "inbox.tasks.cancel"), exact: true }),
      ).toBeVisible();
      // No decision or cancel was confirmed: no dialog is open.
      await expect(page.getByRole("dialog")).toHaveCount(0);
    });
  });
}

test("the selected tab stays readable under the mouse", async ({ page }) => {
  log = await stubBackend(page);
  for (const [route, bar] of [
    ["/dev/keys", "dev.tabs.label"],
    ["/files", "nav.pages"],
  ] as const) {
    await open(page, "en", route);
    const tab = page
      .getByRole("navigation", { name: tr(en, bar) })
      .locator('[aria-current="page"]');
    const colour = () => tab.evaluate((el) => getComputedStyle(el).backgroundColor);
    const before = await colour();
    await tab.hover();
    expect(await colour()).toBe(before);
  }
});
