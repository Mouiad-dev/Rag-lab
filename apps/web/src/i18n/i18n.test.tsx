import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, expect, test, vi } from "vitest";
import App from "../App.tsx";
import { createApiClient } from "../api/client.ts";
import ar from "./locales/ar.json";
import en from "./locales/en.json";
import i18n from "./index.ts";

function renderApp() {
  const client = createApiClient({
    baseUrl: "http://localhost",
    fetch: () => Promise.reject(new TypeError("offline")),
  });
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={queryClient}>
      <App client={client} />
    </QueryClientProvider>,
  );
}

beforeEach(async () => {
  window.localStorage.clear();
  await i18n.changeLanguage("en");
  window.localStorage.clear();
});

test("starts in English, left-to-right", async () => {
  renderApp();
  expect(document.documentElement.lang).toBe("en");
  expect(document.documentElement.dir).toBe("ltr");
  expect(await screen.findByText(en["app.title"])).toBeInTheDocument();
});

test("switching to Arabic sets rtl and the Arabic title", async () => {
  renderApp();
  fireEvent.click(await screen.findByRole("button", { name: new RegExp(`^${en["lang.switch"]}`) }));
  expect(await screen.findByText(ar["app.title"])).toBeInTheDocument();
  expect(document.documentElement.lang).toBe("ar");
  expect(document.documentElement.dir).toBe("rtl");
  expect(window.localStorage.getItem("ragf.lang")).toBe("ar");
});

test("switching back to English restores ltr", async () => {
  renderApp();
  fireEvent.click(await screen.findByRole("button", { name: new RegExp(`^${en["lang.switch"]}`) }));
  fireEvent.click(await screen.findByRole("button", { name: new RegExp(`^${ar["lang.switch"]}`) }));
  expect(await screen.findByText(en["app.title"])).toBeInTheDocument();
  expect(document.documentElement.lang).toBe("en");
  expect(document.documentElement.dir).toBe("ltr");
});

test("English and Arabic catalogues have identical keys", () => {
  const strip = (k: string) => k.replace(/_(zero|one|two|few|many|other)$/, "");
  const base = (o: Record<string, string>) => [...new Set(Object.keys(o).map(strip))].sort();
  expect(base(ar)).toEqual(base(en));
  // Wherever English has a plural, Arabic needs all six forms.
  const arKeys = new Set(Object.keys(ar));
  for (const key of Object.keys(en).filter((k) => k.endsWith("_other"))) {
    const stem = key.slice(0, -"_other".length);
    for (const form of ["zero", "one", "two", "few", "many", "other"]) {
      expect(arKeys.has(`${stem}_${form}`), `${stem}_${form}`).toBe(true);
    }
  }
});

test("Arabic catalogue has no mojibake and signout text contains Arabic", () => {
  const mojibakeLead = new RegExp(`[${String.fromCharCode(0xc3, 0xd8, 0xd9)}][\\u0080-\\u00bf]`);
  expect(Object.values(ar).some((value) => mojibakeLead.test(value))).toBe(false);
  expect(ar["auth.signout"]).toMatch(/[\u0600-\u06ff]/);
});

test("startup reads a stored supported language", async () => {
  window.localStorage.setItem("ragf.lang", "ar");
  vi.resetModules();
  await import("./index.ts");
  expect(document.documentElement.lang).toBe("ar");
  expect(document.documentElement.dir).toBe("rtl");
});

test("startup ignores an unsupported stored language", async () => {
  window.localStorage.setItem("ragf.lang", "xx");
  vi.resetModules();
  await import("./index.ts");
  expect(document.documentElement.lang).toBe("en");
  expect(document.documentElement.dir).toBe("ltr");
});
