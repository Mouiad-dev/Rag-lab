import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import { beforeEach, expect, test } from "vitest";
import App from "./App.tsx";
import { createApiClient } from "./api/client.ts";
import i18n from "./i18n/index.ts";

beforeEach(async () => {
  window.localStorage.clear();
  await i18n.changeLanguage("en");
  window.localStorage.clear();
});

test("renders the product heading", async () => {
  const client = createApiClient({
    baseUrl: "http://localhost",
    fetch: () => Promise.reject(new TypeError("offline")),
  });
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={queryClient}>
      <App client={client} />
    </QueryClientProvider>,
  );
  expect(await screen.findByRole("heading", { name: "RAG Foundry" })).toBeInTheDocument();
});
