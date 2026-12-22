import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Locator } from "@playwright/test";
import { en } from "../e2e/stubs.ts";
import { blockExternal, QUERY_EN, signIn, tx } from "./helpers.ts";

// The 3D pipeline against the real API: every number below was produced by real work in this test.

/** Long enough that the index is saved in several batches. */
const NOTES = Array.from(
  { length: 160 },
  (_, i) =>
    `## Note ${String(i + 1)}\n\nHarbour log entry ${String(i + 1)}: the lamp was checked and ` +
    `the tide board was read ${String(i + 3)} times before the evening boat came in. `.repeat(2),
).join("\n\n");

const phase = (label: Locator) => label.getAttribute("data-phase");
const numberIn = async (label: Locator) =>
  Number((await label.getByTestId("p3-number").innerText()).split("/")[0]);

test("a new file is read and indexed, then a question uses it, all shown live", async ({
  page,
}) => {
  const blocked = await blockExternal(page);
  await signIn(page);
  await page.getByRole("link", { name: tx(en, "ask.howItWorks") }).click();

  const scene = page.getByRole("region", { name: tx(en, "flow.3d.title") });
  const step = (id: string) =>
    scene
      .getByRole("group", { name: tx(en, "flow.page.steps") })
      .getByRole("button", { name: tx(en, `flow.step.${id}.title`) });
  await expect(step("upload").getByTestId("p3-number")).toHaveText("2");
  await expect(step("index")).toHaveAttribute("data-phase", "idle");
  const before = await numberIn(step("index"));
  expect(before).toBeGreaterThan(0);
  // No question yet, so the front row shows nothing and nothing moves.
  await expect(step("retrieve")).toHaveAttribute("data-phase", "empty");
  await expect(scene.locator(".p3-packet")).toHaveCount(0);

  // Watch the index label for the whole build.
  const seen: string[] = [];
  const watch = setInterval(() => {
    void step("index")
      .innerText()
      .then((x) => seen.push(x.replace(/\s+/g, " ")))
      .catch(() => undefined);
  }, 100);
  await scene.locator('input[type="file"]').setInputFiles({
    name: "harbour-notes.md",
    mimeType: "text/markdown",
    buffer: Buffer.from(NOTES),
  });
  await expect(step("upload").getByTestId("p3-number")).toHaveText("3");
  await expect(step("index")).toHaveAttribute("data-phase", "running", { timeout: 15_000 });
  await expect(scene.locator(".p3-packet").first()).toBeAttached();
  await expect(step("index")).toHaveAttribute("data-phase", "idle", { timeout: 30_000 });
  clearInterval(watch);
  await expect.poll(() => numberIn(step("index"))).toBeGreaterThan(before + 20);

  // Real progress: "saved/planned" went up in steps towards one planned number.
  const progress = seen.flatMap((x) => {
    const m = /(\d+)\/(\d+)/.exec(x);
    return m ? [[Number(m[1]), Number(m[2])] as const] : [];
  });
  const saved = [...new Set(progress.map(([n]) => n))];
  expect(saved.length).toBeGreaterThan(2);
  expect(new Set(progress.map(([, total]) => total)).size).toBe(1);
  await expect.poll(() => numberIn(step("index"))).toBe(progress[0]?.[1]);

  // The question runs through the front row.
  await scene.getByRole("textbox", { name: tx(en, "ask.question.label") }).fill(QUERY_EN);
  await scene.getByRole("button", { name: tx(en, "ask.ask"), exact: true }).click();
  await expect(step("validate")).toHaveAttribute("data-phase", "done", { timeout: 20_000 });
  for (const id of ["retrieve", "pack", "generate"]) {
    expect(await phase(step(id))).toBe("done");
    await expect.poll(() => numberIn(step(id))).toBeGreaterThan(0);
  }
  await expect(step("rerank")).toHaveAttribute("data-phase", "unused");
  await expect(scene.getByTestId("p3-answer")).toContainText("Port Sallow");
  await expect(scene.locator(".p3-packet")).toHaveCount(0);

  const axe = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
    .analyze();
  expect(axe.violations.map((v) => `${v.id} ${v.nodes[0]?.target.join(" ") ?? ""}`)).toEqual([]);

  // The stored events of that question can be played again and end in the same place.
  const found = await numberIn(step("retrieve"));
  await scene.getByRole("button", { name: tx(en, "flow.live.replay") }).click();
  await expect(scene.getByTestId("p3-run")).toContainText(/Replay of your question/);
  await expect(step("validate")).toHaveAttribute("data-phase", "done", { timeout: 20_000 });
  await expect.poll(() => numberIn(step("retrieve"))).toBe(found);

  expect(blocked).toEqual([]);
});
