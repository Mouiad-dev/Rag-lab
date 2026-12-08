import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createMemoryHistory } from "@tanstack/react-router";
import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, expect, test } from "vitest";
import App from "../App.tsx";
import { createApiClient } from "../api/client.ts";
import i18n from "../i18n/index.ts";
import ar from "../i18n/locales/ar.json";
import en from "../i18n/locales/en.json";

beforeEach(async () => {
  window.localStorage.clear();
  await i18n.changeLanguage("en");
  window.localStorage.clear();
});

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

function setup(listResponse: () => Response) {
  const stub: typeof globalThis.fetch = (input, init) => {
    const req = input instanceof Request ? input : new Request(input, init);
    const path = new URL(req.url).pathname;
    if (path === "/health") return Promise.resolve(json({ status: "ok", version: "1.0.0" }));
    if (path.includes("/catalogue/")) return Promise.resolve(json({ entries: [] }));
    return Promise.resolve(listResponse());
  };
  const client = createApiClient({ baseUrl: "http://localhost", fetch: stub });
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={queryClient}>
      <App
        client={client}
        history={createMemoryHistory({ initialEntries: ["/documents"] })}
        pollMs={10}
      />
    </QueryClientProvider>,
  );
}

const empty = () => json({ items: [], limit: 20, offset: 0 });

test("empty list invites an upload and names the accepted types", async () => {
  setup(empty);
  expect(await screen.findByText(en["documents.empty"])).toBeInTheDocument();
  expect(screen.getByText(en["documents.empty.text"])).toHaveTextContent(/\.pdf/);
  expect(screen.getByLabelText(en["documents.upload.file"])).toBeInTheDocument();
  expect(screen.getByRole("button", { name: en["documents.upload.submit"] })).toBeDisabled();
});

test("a failed list shows the error code and a next-step hint", async () => {
  setup(() => json({ detail: "x" }, 503));
  expect(await screen.findByText(en["error.load"])).toBeInTheDocument();
  expect(screen.getByText("Error code: documents_request_failed")).toBeInTheDocument();
  expect(screen.getByText(en["errorHint.503"])).toBeInTheDocument();
});

test("the inspector on /documents says the step does not call a model", async () => {
  setup(empty);
  expect(await screen.findByText(en["inspector.model.none"])).toBeInTheDocument();
});

test("the step header says Step 1 of 12, has one h1, and is translated in Arabic", async () => {
  setup(empty);
  expect(await screen.findByText("Step 1 of 12")).toBeInTheDocument();
  expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
  fireEvent.click(screen.getByRole("button", { name: /Switch language/ }));
  const arabic = ar["flow.step_of"].replace("{{n}}", "1").replace("{{total}}", "12");
  const label = await screen.findByText(arabic);
  expect(label).toBeInTheDocument();
  expect(document.documentElement.dir).toBe("rtl");
  expect(label.closest("[dir]")?.getAttribute("dir")).toBe("rtl");
  expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
});
