import { expect, test } from "@playwright/test";
import { ar, en, stubBackend, stepTitle, type StubLog } from "./stubs.ts";

// The 3D pipeline scene on /flow: reached from Ask, turned with the mouse and the buttons, and
// clicked on a model. Read-only.

let log: StubLog;
test.beforeEach(async ({ page }) => {
  log = await stubBackend(page);
});
test.afterEach(() => {
  expect(log.blocked).toEqual([]);
  expect(log.unknown).toEqual([]);
});

for (const [lang, dict] of [
  ["en", en],
  ["ar", ar],
] as const) {
  test(`3D pipeline: open from Ask, pick, turn, reset (${lang})`, async ({ page }) => {
    await page.addInitScript((l) => {
      window.localStorage.setItem("ragf.lang", l);
    }, lang);
    await page.goto("/");
    await page.getByRole("link", { name: dict["ask.howItWorks"] }).click();
    const scene = page.getByRole("region", { name: dict["flow.3d.title"] });
    const steps = scene.getByRole("group", { name: dict["flow.page.steps"] });
    await expect(steps.getByRole("button")).toHaveCount(12);

    // Files run left to right in English and right to left in Arabic.
    const middle = async (id: string) => {
      const box = await steps.getByRole("button", { name: stepTitle(id, dict) }).boundingBox();
      if (!box) throw new Error(`no box for ${id}`);
      return box.x + box.width / 2;
    };
    const start = await middle("index");
    if (lang === "en") expect(start).toBeGreaterThan(await middle("upload"));
    else expect(start).toBeLessThan(await middle("upload"));

    // A click on the model itself, not on its label.
    await scene.locator('polygon[data-step="pack"]').last().click();
    await expect(scene.getByRole("heading", { level: 3 })).toHaveText(stepTitle("pack", dict));

    // A drag that starts on another model turns the scene and does not pick that step.
    const other = await scene.locator('polygon[data-step="chunk"]').last().boundingBox();
    if (!other) throw new Error("no model");
    const [x, y] = [other.x + other.width / 2, other.y + other.height / 2];
    await page.mouse.move(x, y);
    await page.mouse.down();
    await page.mouse.move(x - 160, y, { steps: 6 });
    await page.mouse.up();
    expect(Math.abs((await middle("index")) - start)).toBeGreaterThan(20);
    await expect(scene.getByRole("heading", { level: 3 })).toHaveText(stepTitle("pack", dict));

    await scene.getByRole("button", { name: dict["flow.3d.reset"] }).click();
    await expect.poll(async () => Math.abs((await middle("index")) - start)).toBeLessThan(2);

    await scene.getByRole("link").click();
    await expect(page).toHaveURL(/\/dev\/assistant$/);
  });
}
