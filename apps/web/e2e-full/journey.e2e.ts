import { expect, test } from "@playwright/test";
import { ar, en } from "../e2e/stubs.ts";
import {
  blockExternal,
  FACT_AR,
  FACT_EN,
  QUERY_AR,
  QUERY_EN,
  signIn,
  tx,
  USERNAME,
} from "./helpers.ts";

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
