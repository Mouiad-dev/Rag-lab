import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, expect, test, vi } from "vitest";
import App from "../App.tsx";
import ar from "./locales/ar.json";
import en from "./locales/en.json";
import i18n from "./index.ts";

beforeEach(async () => {
  window.localStorage.clear();
  await i18n.changeLanguage("en");
  window.localStorage.clear();
});

test("starts in English, left-to-right", () => {
  render(<App />);
  expect(document.documentElement.lang).toBe("en");
  expect(document.documentElement.dir).toBe("ltr");
  expect(screen.getByRole("heading")).toHaveTextContent(en["app.title"]);
});

test("switching to Arabic sets rtl and the Arabic title", async () => {
  render(<App />);
  fireEvent.click(screen.getByRole("button", { name: new RegExp(`^${en["lang.switch"]}`) }));
  expect(await screen.findByRole("heading", { name: ar["app.title"] })).toBeInTheDocument();
  expect(document.documentElement.lang).toBe("ar");
  expect(document.documentElement.dir).toBe("rtl");
  expect(window.localStorage.getItem("ragf.lang")).toBe("ar");
});

test("switching back to English restores ltr", async () => {
  render(<App />);
  fireEvent.click(screen.getByRole("button", { name: new RegExp(`^${en["lang.switch"]}`) }));
  fireEvent.click(await screen.findByRole("button", { name: new RegExp(`^${ar["lang.switch"]}`) }));
  expect(await screen.findByRole("heading", { name: en["app.title"] })).toBeInTheDocument();
  expect(document.documentElement.lang).toBe("en");
  expect(document.documentElement.dir).toBe("ltr");
});

test("English and Arabic catalogues have identical keys", () => {
  expect(Object.keys(ar).sort()).toEqual(Object.keys(en).sort());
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
