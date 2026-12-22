import { expect, test, type Page } from "@playwright/test";
import { ar, en } from "../e2e/stubs.ts";

// Real browser, real local API, fake models. Only localhost traffic is allowed.
const ALLOWED_HOSTS = new Set(["localhost", "127.0.0.1"]);
const USERNAME = "e2e-admin";

const QUERY_EN = "How often does the Port Sallow observatory record sea levels?";
const FACT_EN = "The tidal observatory at Port Sallow records sea levels every 17 minutes.";
const QUERY_AR = JSON.parse(
  String.raw`"\u0643\u0645 \u0645\u062e\u0637\u0648\u0637\u0629 \u062a\u062d\u0641\u0638 \u0645\u0643\u062a\u0628\u0629 \u0627\u0644\u0648\u0627\u062d\u0629\u061f"`,
) as string;
const FACT_AR = JSON.parse(
  String.raw`"\u062a\u062d\u0641\u0638 \u0645\u0643\u062a\u0628\u0629 \u0627\u0644\u0648\u0627\u062d\u0629 \u062b\u0644\u0627\u062b\u0629 \u0622\u0644\u0627\u0641 \u0648\u0645\u0626\u062a\u064a \u0645\u062e\u0637\u0648\u0637\u0629 \u0641\u064a \u0642\u0628\u0648\u0647\u0627 \u0627\u0644\u0634\u0645\u0627\u0644\u064a."`,
) as string;

function tx(dict: Record<string, string>, key: string): string {
  const value = dict[key];
  if (value === undefined) throw new Error(`missing locale key ${key}`);
  return value;
}

function password(): string {
  const value = process.env.E2E_ADMIN_PASSWORD;
  if (!value) throw new Error("E2E_ADMIN_PASSWORD is not set (the config sets it).");
  return value;
}

/** Abort every request to a host that is not local; returns the list of blocked hosts. */
async function blockExternal(page: Page): Promise<string[]> {
  const blocked: string[] = [];
  await page.route("**/*", async (route) => {
    const { hostname } = new URL(route.request().url());
    if (ALLOWED_HOSTS.has(hostname)) {
      await route.continue();
      return;
    }
    blocked.push(hostname);
    await route.abort("blockedbyclient");
  });
  return blocked;
}

async function signIn(page: Page): Promise<void> {
  await page.goto("/");
  await expect(page).toHaveURL(/\/login/);
  await page.getByLabel(tx(en, "login.username"), { exact: true }).fill(USERNAME);
  await page.getByLabel(tx(en, "login.password"), { exact: true }).fill(password());
  await page.getByRole("button", { name: tx(en, "login.submit"), exact: true }).click();
  await expect(
    page.getByRole("button", { name: `${tx(en, "shell.account")}: ${USERNAME}` }),
  ).toBeVisible();
}

test("English journey: sign in, ask, live flow, source, cost, sign out", async ({ page }) => {
  const blocked = await blockExternal(page);
  await signIn(page);
  await expect(page).not.toHaveURL(/\/login/);

  // The refresh cookie keeps the session across a reload.
  await page.reload();
  await expect(
    page.getByRole("button", { name: `${tx(en, "shell.account")}: ${USERNAME}` }),
  ).toBeVisible();
  await expect(page).not.toHaveURL(/\/login/);

  await page.getByRole("textbox", { name: tx(en, "ask.question.label") }).fill(QUERY_EN);
  await page.getByRole("button", { name: tx(en, "ask.ask"), exact: true }).click();

  const flow = page.getByRole("region", { name: tx(en, "ask.flow.label") });
  await expect(flow.getByRole("listitem").filter({ hasText: tx(en, "ask.flow.done") })).toHaveCount(
    5,
  );

  const answer = page.getByTestId("answer-text");
  await expect(answer).toContainText(FACT_EN);
  const chip = answer.getByRole("button", { name: tx(en, "ask.showSource").replace("{{n}}", "1") });
  await expect(chip).toBeVisible();

  await chip.click();
  const drawer = page.getByRole("dialog");
  await expect(drawer.locator("mark").filter({ hasText: FACT_EN })).toHaveText(FACT_EN);
  await drawer.getByRole("button", { name: tx(en, "ask.source.close") }).click();
  await expect(drawer).toBeHidden();

  await expect(page.getByTestId("after-value")).toHaveText(
    new RegExp(`^(${tx(en, "ask.flow.free")}|${tx(en, "ask.flow.unknown")})$`),
  );

  await page.getByRole("link", { name: tx(en, "nav.cost"), exact: true }).click();
  await expect(page).toHaveURL(/\/cost/);
  await expect(page.getByRole("table", { name: tx(en, "cost.page.title") })).toBeVisible();
  await expect(page.getByRole("cell", { name: tx(en, "ask.stop.search") }).first()).toBeVisible();

  await page.getByRole("button", { name: `${tx(en, "shell.account")}: ${USERNAME}` }).click();
  await page.getByRole("menuitem", { name: tx(en, "auth.signout") }).click();
  await expect(page).toHaveURL(/\/login/);
  await page.goto("/");
  await expect(page).toHaveURL(/\/login/);

  expect(blocked).toEqual([]);
});

test("Arabic ask: rtl layout, citation and source highlight", async ({ page }) => {
  const blocked = await blockExternal(page);
  await signIn(page);

  await page
    .getByRole("button", { name: `${tx(en, "lang.switch")}: ${tx(en, "lang.ar")}`, exact: true })
    .click();
  await expect(page.locator("html")).toHaveAttribute("dir", "rtl");

  await page.getByRole("textbox", { name: tx(ar, "ask.question.label") }).fill(QUERY_AR);
  await page.getByRole("button", { name: tx(ar, "ask.ask"), exact: true }).click();

  const answer = page.getByTestId("answer-text");
  await expect(answer).toContainText(FACT_AR);
  await answer
    .getByRole("button", { name: tx(ar, "ask.showSource").replace("{{n}}", "1") })
    .click();
  await expect(page.getByRole("dialog").locator("mark").filter({ hasText: FACT_AR })).toHaveText(
    FACT_AR,
  );

  expect(blocked).toEqual([]);
});
