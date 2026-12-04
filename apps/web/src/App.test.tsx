import { render, screen } from "@testing-library/react";
import { beforeEach, expect, test } from "vitest";
import App from "./App.tsx";
import i18n from "./i18n/index.ts";

beforeEach(async () => {
  window.localStorage.clear();
  await i18n.changeLanguage("en");
  window.localStorage.clear();
});

test("renders the product heading", () => {
  render(<App />);
  expect(screen.getByRole("heading", { name: "RAG Foundry" })).toBeInTheDocument();
});
