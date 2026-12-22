import { expect, type Page } from "@playwright/test";
import { en } from "../e2e/stubs.ts";

// Real browser, real local API, fake models. Only localhost traffic is allowed.
const ALLOWED_HOSTS = new Set(["localhost", "127.0.0.1"]);
export const USERNAME = "e2e-admin";

export const QUERY_EN = "How often does the Port Sallow observatory record sea levels?";
export const FACT_EN = "The tidal observatory at Port Sallow records sea levels every 17 minutes.";
export const QUERY_AR = JSON.parse(
  String.raw`"\u0643\u0645 \u0645\u062e\u0637\u0648\u0637\u0629 \u062a\u062d\u0641\u0638 \u0645\u0643\u062a\u0628\u0629 \u0627\u0644\u0648\u0627\u062d\u0629\u061f"`,
) as string;
export const FACT_AR = JSON.parse(
  String.raw`"\u062a\u062d\u0641\u0638 \u0645\u0643\u062a\u0628\u0629 \u0627\u0644\u0648\u0627\u062d\u0629 \u062b\u0644\u0627\u062b\u0629 \u0622\u0644\u0627\u0641 \u0648\u0645\u0626\u062a\u064a \u0645\u062e\u0637\u0648\u0637\u0629 \u0641\u064a \u0642\u0628\u0648\u0647\u0627 \u0627\u0644\u0634\u0645\u0627\u0644\u064a."`,
) as string;

export function tx(dict: Record<string, string>, key: string): string {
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
export async function blockExternal(page: Page): Promise<string[]> {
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

export async function signIn(page: Page): Promise<void> {
  await page.goto("/");
  await expect(page).toHaveURL(/\/login/);
  await page.getByLabel(tx(en, "login.username"), { exact: true }).fill(USERNAME);
  await page.getByLabel(tx(en, "login.password"), { exact: true }).fill(password());
  await page.getByRole("button", { name: tx(en, "login.submit"), exact: true }).click();
  await expect(
    page.getByRole("button", { name: `${tx(en, "shell.account")}: ${USERNAME}` }),
  ).toBeVisible();
}
