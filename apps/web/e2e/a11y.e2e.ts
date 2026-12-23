import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Locator, type Page } from "@playwright/test";
import { A11Y_STUBS } from "./a11yStubs.ts";
import { APPROVAL_TOOL, stubBackend, type StubLog } from "./stubs.ts";

// axe scan (WCAG 2.0/2.1 A and AA) of the main pages in English and Arabic against the stubbed
// backend, plus the dark theme in English and a phone size in both languages. No rule is disabled. This is an automated check
// only; it does not replace manual keyboard or screen-reader testing (not done).

// Route, the path it ends on, and content that only the loaded page shows. The scan waits for
// that content, so it cannot pass on a loading, error, empty or redirected page.
const PAGES: { route: string; path?: string; content: (page: Page) => Locator }[] = [
  { route: "/login", content: (p) => p.locator('input[type="password"]') },
  { route: "/", content: (p) => p.getByRole("textbox") },
  { route: "/flow", content: (p) => p.getByText("R02") },
  { route: "/history", content: (p) => p.getByText("What is in the handbook?") },
  { route: "/cost", content: (p) => p.getByText("e2e-local-model") },
  { route: "/accuracy", content: (p) => p.getByText("case-1") },
  { route: "/controls", content: (p) => p.getByRole("switch") },
  { route: "/users", content: (p) => p.getByRole("cell", { name: "e2e-off" }) },
  { route: "/files", content: (p) => p.getByText("handbook.pdf") },
  { route: "/inbox", content: (p) => p.getByText(APPROVAL_TOOL) },
  { route: "/dev", path: "/dev/keys", content: (p) => p.getByText("E2E key") },
  { route: "/dev/keys", content: (p) => p.getByText("E2E key") },
];

const TAGS = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"];

let log: StubLog;

test.beforeEach(async ({ page }) => {
  log = await stubBackend(page, A11Y_STUBS);
});

test.afterEach(() => {
  expect(log.blocked, "requests to other hosts").toEqual([]);
  expect(log.unknown, "requests without a stub").toEqual([]);
});

async function scan(
  page: Page,
  { route, path = route, content }: (typeof PAGES)[number],
  lang: "en" | "ar",
  theme: "light" | "dark",
): Promise<void> {
  // Language and theme are read from localStorage (src/i18n/index.ts, src/prefs/UiPrefs.tsx).
  await page.addInitScript(
    (prefs) => {
      window.localStorage.setItem("ragf.lang", prefs.lang);
      window.localStorage.setItem("ragf.theme", prefs.theme);
    },
    { lang, theme },
  );
  await page.goto(route);
  await expect(page.locator("html")).toHaveAttribute("dir", lang === "ar" ? "rtl" : "ltr");
  await expect(page.locator("html")).toHaveClass(theme === "dark" ? /dark/ : /^(?!.*dark).*$/);
  await expect(page.getByRole("heading", { level: 1 }).first()).toBeVisible();
  await expect(content(page).first()).toBeVisible();
  expect(new URL(page.url()).pathname).toBe(path);

  // Scan the loaded, settled page: a button that has just been enabled fades in for 150 ms, and
  // axe would measure its half-transparent colour.
  await page.waitForLoadState("networkidle");
  await page.waitForFunction(() =>
    document
      .getAnimations()
      .every((a) => a.playState !== "running" || a.effect?.getTiming().iterations === Infinity),
  );

  await expect(page.locator('[aria-busy="true"]')).toHaveCount(0);
  await expect(page.locator('[role="alert"]:visible')).toHaveCount(0);

  // Wide tables and strips scroll inside their own box; the page itself never scrolls sideways.
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
  );
  expect(overflow, "sideways page scroll in px").toBeLessThanOrEqual(0);

  // The current page's pill is fully visible in the top bar (it scrolls sideways on a phone).
  const pill = page.locator('header nav [aria-current="page"]');
  if ((await pill.count()) > 0) {
    const hidden = await pill.evaluate((el) => {
      const nav = el.closest("nav")?.getBoundingClientRect();
      const box = el.getBoundingClientRect();
      return nav ? Math.max(nav.left - box.left, box.right - nav.right) : 0;
    });
    expect(hidden, "px of the current pill cut off").toBeLessThanOrEqual(1);
  }

  const results = await new AxeBuilder({ page }).withTags(TAGS).analyze();
  const report = results.violations.map(
    (v) =>
      `${v.id} (${v.impact ?? "n/a"}) nodes=${String(v.nodes.length)} first=${v.nodes[0]?.target.join(" ") ?? ""} ${v.nodes[0]?.failureSummary ?? ""}`,
  );
  expect(report, `axe violations on ${route} (${lang}, ${theme})`).toEqual([]);
}

const DESKTOP = { width: 1280, height: 720 };
const PHONE = { width: 390, height: 844 };

for (const [lang, theme, size, viewport] of [
  ["en", "light", "desktop", DESKTOP],
  ["ar", "light", "desktop", DESKTOP],
  ["en", "dark", "desktop", DESKTOP],
  ["en", "light", "phone", PHONE],
  ["ar", "light", "phone", PHONE],
] as const) {
  test.describe(`a11y (${lang}, ${theme}, ${size})`, () => {
    test.use({ viewport });
    for (const entry of PAGES) {
      test(`${entry.route} has no axe violations`, async ({ page }) => {
        await scan(page, entry, lang, theme);
      });
    }
  });
}
