import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createMemoryHistory } from "@tanstack/react-router";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import App from "../App.tsx";
import FilesPage from "./FilesPage.tsx";
import { createApiClient } from "../api/client.ts";
import { PROJECT_ID } from "../config.ts";
import i18n from "../i18n/index.ts";
import ar from "../i18n/locales/ar.json";
import en from "../i18n/locales/en.json";

const BASE = `/api/v1/projects/${PROJECT_ID}`;
const DOC_A = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
const DOC_B = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb";
const VER_A1 = "a1a1a1a1-a1a1-4a1a-8a1a-a1a1a1a1a1a1";
const VER_A2 = "a2a2a2a2-a2a2-4a2a-8a2a-a2a2a2a2a2a2";
const VER_NEW = "cccccccc-cccc-4ccc-8ccc-cccccccccccc";
const JOB = "dddddddd-dddd-4ddd-8ddd-dddddddddddd";

beforeEach(async () => {
  window.localStorage.clear();
  await i18n.changeLanguage("en");
  window.localStorage.clear();
});

afterEach(() => {
  vi.unstubAllGlobals();
});

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

const row = (over: Record<string, unknown> = {}) => ({
  added_at: "2026-03-05T10:30:00Z",
  document_id: DOC_A,
  latest_version_id: VER_A2,
  media_type: "application/pdf",
  name: "report.pdf",
  page_count: 12,
  status: "ready",
  updated_at: "2026-03-06T10:30:00Z",
  version_count: 2,
  ...over,
});

const version = (over: Record<string, unknown> = {}) => ({
  created_at: "2026-03-05T10:30:00Z",
  deduplicated: false,
  document_id: DOC_A,
  media_type: "application/pdf",
  original_filename: "report.pdf",
  sha256: "x",
  size_bytes: 2048,
  text_encoding: null,
  version_id: VER_A1,
  version_number: 1,
  ...over,
});

interface Data {
  files?: unknown[];
  filesFail?: boolean;
  versions?: unknown[];
  uploadResult?: unknown;
  /** The API refuses the upload with this error code. */
  refuse?: string;
  /** The request to read a file fails. */
  readFails?: boolean;
}

function makeClient(data: Data, calls: string[]) {
  const stub: typeof globalThis.fetch = (input, init) => {
    const req = input instanceof Request ? input : new Request(input, init);
    const p = new URL(req.url).pathname;
    calls.push(`${req.method} ${p}`);
    if (p === "/health") return Promise.resolve(json({ status: "ok", version: "1.0.0" }));
    if (p.includes("/catalogue/")) return Promise.resolve(json({ entries: [] }));
    if (p === `${BASE}/files`) {
      if (data.filesFail === true) return Promise.resolve(json({ detail: "x" }, 500));
      const offset = Number(new URL(req.url).searchParams.get("offset") ?? "0");
      const items = offset > 0 ? [] : (data.files ?? [row()]);
      return Promise.resolve(json({ items, limit: 20, offset }));
    }
    if (data.refuse !== undefined && req.method === "POST") {
      return Promise.resolve(json({ error: { code: data.refuse, message: "x" } }, 415));
    }
    if (p === `${BASE}/documents` && req.method === "POST") {
      return Promise.resolve(json(data.uploadResult ?? version({ version_id: VER_NEW }), 201));
    }
    if (p === `${BASE}/documents/${DOC_A}/versions` && req.method === "POST") {
      return Promise.resolve(json(data.uploadResult ?? version({ version_id: VER_NEW }), 201));
    }
    if (p.endsWith("/extractions") && data.readFails === true) {
      return Promise.resolve(json({ error: { code: "engine_unavailable", message: "x" } }, 503));
    }
    if (p.endsWith("/extractions")) {
      return Promise.resolve(json({ job_id: JOB, status: "queued" }, 202));
    }
    if (p.endsWith("/versions") && req.method === "GET") {
      return Promise.resolve(
        json(
          data.versions ?? [
            version(),
            version({ version_id: VER_A2, version_number: 2, size_bytes: 10 }),
          ],
        ),
      );
    }
    return Promise.resolve(json({}));
  };
  return createApiClient({ baseUrl: "http://localhost", fetch: stub });
}

function setup(data: Data = {}, path = "/files") {
  const calls: string[] = [];
  const client = makeClient(data, calls);
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const history = createMemoryHistory({ initialEntries: [path] });
  render(
    <QueryClientProvider client={queryClient}>
      <App client={client} history={history} />
    </QueryClientProvider>,
  );
  return calls;
}

// The page without the router, with a short poll interval (the table needs no router).
function setupDirect(data: Data = {}, pollMs = 20) {
  const calls: string[] = [];
  const client = makeClient(data, calls);
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={queryClient}>
      <FilesPage client={client} pollMs={pollMs} />
    </QueryClientProvider>,
  );
  return calls;
}

const filesGets = (calls: string[]) => calls.filter((c) => c === `GET ${BASE}/files`).length;
const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));

const heading = () =>
  screen.findByRole("heading", { level: 1, name: en["files.title"] }, { timeout: 5000 });

test("the table shows the columns, a type label and status words", async () => {
  setup({
    files: [
      row(),
      row({
        document_id: DOC_B,
        name: "notes.md",
        media_type: "text/markdown",
        status: "not_read",
        page_count: 3,
        version_count: 1,
      }),
    ],
  });
  await heading();
  expect(screen.getByText("Add files. See each file get ready.")).toBeInTheDocument();
  const table = await screen.findByRole("table", { name: "Files list" });
  for (const name of ["Name", "Type", "Pages", "Versions", "Status", "Added"]) {
    expect(within(table).getByRole("columnheader", { name })).toBeInTheDocument();
  }
  expect(within(table).getByText("PDF")).toBeInTheDocument();
  expect(within(table).getByText("Markdown")).toBeInTheDocument();
  expect(within(table).getByText("Ready")).toBeInTheDocument();
  expect(within(table).getByText("Not read yet")).toBeInTheDocument();
  expect(within(table).getByText("12")).toBeInTheDocument();
});

test("a null page count shows a dash labelled Not known, never a number", async () => {
  setup({ files: [row({ page_count: null, media_type: "application/x-odd" })] });
  const table = await screen.findByRole("table", { name: "Files list" });
  expect(within(table).getByText("Not known")).toHaveClass("sr-only");
  expect(within(table).getByText("\u2013")).toHaveAttribute("aria-hidden", "true");
  expect(within(table).getByText("application/x-odd")).toBeInTheDocument();
});

test("a name with HTML is shown as text", async () => {
  setup({ files: [row({ name: "<b>bold</b>.txt" })] });
  const button = await screen.findByRole("button", { name: "<b>bold</b>.txt" });
  expect(button.querySelector("b")).toBeNull();
  // dir sits on the text, so the cell keeps the side of its column header in Arabic.
  expect(button.querySelector("bdi")).toHaveAttribute("dir", "auto");
  expect(button.closest("th")).not.toHaveAttribute("dir");
});

test("the empty state invites the first file", async () => {
  setup({ files: [] });
  expect(await screen.findByText("No files yet. Add your first file above.")).toBeInTheDocument();
  expect(screen.queryByRole("table")).not.toBeInTheDocument();
});

test("the loading state shows skeleton rows before data", async () => {
  setup();
  await heading();
  expect(screen.getAllByTestId("files-skeleton").length).toBeGreaterThan(0);
  await screen.findByRole("table", { name: "Files list" });
  expect(screen.queryAllByTestId("files-skeleton")).toHaveLength(0);
});

test("an error shows a message with a retry button", async () => {
  setup({ filesFail: true });
  const alert = await screen.findByRole("alert");
  expect(alert).toHaveTextContent(en["files.error"]);
  expect(within(alert).getByRole("button", { name: "Try again" })).toBeInTheDocument();
});

// jsdom's FormData is not recognised by Node's Request, so keep the body from being built.
function spyRequest() {
  const RealRequest = globalThis.Request;
  const sent: FormData[] = [];
  class SpyRequest extends RealRequest {
    constructor(input: RequestInfo | URL, init?: RequestInit) {
      if (init?.body instanceof FormData) {
        sent.push(init.body);
      }
      super(input, init);
    }
  }
  vi.stubGlobal("Request", SpyRequest);
  return sent;
}

test("upload sends one multipart then one enqueue", async () => {
  const sent = spyRequest();
  const calls = setup();
  await screen.findByRole("table", { name: "Files list" });
  fireEvent.change(screen.getByLabelText("Choose a file"), {
    target: { files: [new File(["hello"], "note.txt", { type: "text/plain" })] },
  });
  fireEvent.click(screen.getByRole("button", { name: "Add file" }));
  expect(await screen.findByText("report.pdf added.")).toBeInTheDocument();
  expect(calls.filter((c) => c === `POST ${BASE}/documents`)).toHaveLength(1);
  expect(
    calls.filter((c) => c === `POST ${BASE}/documents/${DOC_A}/versions/${VER_NEW}/extractions`),
  ).toHaveLength(1);
  expect(sent).toHaveLength(1);
  expect((sent[0]?.get("file") as File).name).toBe("note.txt");
});

test("the picker shows its own text and the chosen name, and resets after an upload", async () => {
  spyRequest();
  setup();
  await screen.findByRole("table", { name: "Files list" });
  const input = screen.getByLabelText("Choose a file");
  const add = screen.getByRole("button", { name: "Add file" });
  expect(input).toHaveClass("sr-only");
  expect(input).toHaveAccessibleName("Choose a file");
  expect(input).toHaveAccessibleDescription("No file chosen");
  expect(add).toBeDisabled();
  input.focus();
  expect(input).toHaveFocus();
  fireEvent.change(input, {
    target: { files: [new File(["hello"], "note.txt", { type: "text/plain" })] },
  });
  expect(screen.getByText("note.txt")).toHaveAttribute("dir", "auto");
  expect(input).toHaveAccessibleDescription("note.txt");
  expect(add).toBeEnabled();
  fireEvent.click(add);
  await screen.findByText("report.pdf added.");
  expect(screen.getByText("No file chosen")).toBeInTheDocument();
  expect(screen.queryByText("note.txt")).toBeNull();
  expect(add).toBeDisabled();
});

test("a deduplicated upload does not enqueue a read", async () => {
  spyRequest();
  const calls = setup({ uploadResult: version({ deduplicated: true }) });
  await screen.findByRole("table", { name: "Files list" });
  fireEvent.change(screen.getByLabelText("Choose a file"), {
    target: { files: [new File(["hello"], "note.txt", { type: "text/plain" })] },
  });
  fireEvent.click(screen.getByRole("button", { name: "Add file" }));
  expect(await screen.findByText("report.pdf was already added.")).toBeInTheDocument();
  expect(calls.filter((c) => c.endsWith("/extractions"))).toHaveLength(0);
});

test("the sheet lists versions latest first with links, and Esc returns focus", async () => {
  setup({ files: [row({ status: "not_read" })] });
  const opener = await screen.findByRole("button", { name: "report.pdf" });
  fireEvent.click(opener);
  const dialog = await screen.findByRole("dialog", { name: "report.pdf" });
  const list = await within(dialog).findByRole("list", { name: "Versions" });
  const items = within(list).getAllByRole("listitem");
  expect(items).toHaveLength(2);
  expect(items[0]).toHaveTextContent("Version 2");
  expect(items[1]).toHaveTextContent("Version 1");
  expect(within(dialog).getByRole("link", { name: "Open version 2" })).toHaveAttribute(
    "href",
    `/files/${DOC_A}/versions/${VER_A2}`,
  );
  expect(within(dialog).getByRole("link", { name: "Open version 1" })).toHaveAttribute(
    "href",
    `/files/${DOC_A}/versions/${VER_A1}`,
  );
  expect(within(dialog).getByRole("button", { name: "Read this file" })).toBeInTheDocument();
  expect(within(dialog).getByLabelText("Upload new version")).toBeInTheDocument();
  fireEvent.keyDown(dialog, { key: "Escape" });
  await waitFor(() => {
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });
  expect(opener).toHaveFocus();
});

test("Read this file enqueues the latest version", async () => {
  const calls = setup({ files: [row({ status: "not_read" })] });
  fireEvent.click(await screen.findByRole("button", { name: "report.pdf" }));
  const dialog = await screen.findByRole("dialog");
  fireEvent.click(await within(dialog).findByRole("button", { name: "Read this file" }));
  await waitFor(() => {
    expect(calls).toContain(`POST ${BASE}/documents/${DOC_A}/versions/${VER_A2}/extractions`);
  });
});

test("a ready file has no Read this file button", async () => {
  setup();
  fireEvent.click(await screen.findByRole("button", { name: "report.pdf" }));
  const dialog = await screen.findByRole("dialog");
  await within(dialog).findByRole("list", { name: "Versions" });
  expect(within(dialog).queryByRole("button", { name: "Read this file" })).toBeNull();
});

test("renders in Arabic with rtl", async () => {
  await i18n.changeLanguage("ar");
  setup();
  expect(
    await screen.findByRole("heading", { level: 1, name: ar["files.title"] }, { timeout: 5000 }),
  ).toBeInTheDocument();
  expect(document.documentElement).toHaveAttribute("dir", "rtl");
  const table = await screen.findByRole("table", { name: ar["files.list.label"] });
  expect(within(table).getByRole("columnheader", { name: ar["files.col.name"] })).toBeVisible();
  expect(within(table).getByText(ar["files.status.ready"])).toBeInTheDocument();
  expect(screen.getByLabelText(ar["files.upload.label"])).toHaveAccessibleDescription(
    ar["files.upload.none"],
  );
});

test("an empty page after the first says there are no more files", async () => {
  setup({ files: Array.from({ length: 20 }, (_, i) => row({ document_id: `d${String(i)}` })) });
  await screen.findByRole("table", { name: "Files list" });
  fireEvent.click(screen.getByRole("button", { name: "Next page" }));
  expect(await screen.findByText("No more files.")).toBeInTheDocument();
  expect(screen.queryByText(en["files.empty"])).not.toBeInTheDocument();
});

test("a deduplicated upload says it was already added", async () => {
  spyRequest();
  setup({ uploadResult: version({ deduplicated: true }) });
  await screen.findByRole("table", { name: "Files list" });
  fireEvent.change(screen.getByLabelText("Choose a file"), {
    target: { files: [new File(["hello"], "note.txt", { type: "text/plain" })] },
  });
  fireEvent.click(screen.getByRole("button", { name: "Add file" }));
  expect(await screen.findByText("report.pdf was already added.")).toBeInTheDocument();
});

test.each([
  ["unsupported_media_type", "files.upload.err.type"],
  ["empty_upload", "files.upload.err.empty"],
  ["upload_too_large", "files.upload.err.size"],
  ["media_type_mismatch", "files.upload.err.mismatch"],
  ["invalid_text_encoding", "files.upload.err.encoding"],
  ["invalid_filename", "files.upload.err.name"],
  ["something_new", "error.upload"],
] as const)("a refused upload says why (%s)", async (refuse, key) => {
  spyRequest();
  setup({ refuse });
  await screen.findByRole("table", { name: "Files list" });
  fireEvent.change(screen.getByLabelText("Choose a file"), {
    target: { files: [new File(["x"], "plan.docx")] },
  });
  fireEvent.click(screen.getByRole("button", { name: "Add file" }));
  expect(await screen.findByRole("alert")).toHaveTextContent(en[key]);
});

test("a Markdown file without a known type is sent as Markdown", async () => {
  const sent = spyRequest();
  setup();
  await screen.findByRole("table", { name: "Files list" });
  fireEvent.change(screen.getByLabelText("Choose a file"), {
    target: { files: [new File(["# Hi"], "Notes.MD", { type: "" })] },
  });
  fireEvent.click(screen.getByRole("button", { name: "Add file" }));
  await waitFor(() => {
    expect(sent).toHaveLength(1);
  });
  const file = sent[0]?.get("file") as File;
  expect([file.name, file.type]).toEqual(["Notes.MD", "text/markdown"]);
});

test("when the new version cannot be read, the button to read it works again", async () => {
  spyRequest();
  const data: Data = { files: [row({ status: "not_read", page_count: null })] };
  setup(data);
  fireEvent.click(await screen.findByRole("button", { name: "report.pdf" }));
  const dialog = await screen.findByRole("dialog");
  const readButton = () => within(dialog).getByRole("button", { name: en["files.sheet.read"] });
  fireEvent.click(readButton());
  expect(await within(dialog).findByText(en["files.sheet.readStarted"])).toBeInTheDocument();
  data.readFails = true;
  fireEvent.change(within(dialog).getByLabelText("Upload new version"), {
    target: { files: [new File(["hello"], "note.txt", { type: "text/plain" })] },
  });
  fireEvent.click(within(dialog).getByRole("button", { name: "Add version" }));
  expect(
    await within(dialog).findByText(new RegExp(en["files.upload.readFailed"])),
  ).toBeInTheDocument();
  expect(readButton()).toBeEnabled();
  expect(within(dialog).queryByText(en["files.sheet.readStarted"])).toBeNull();
});

test("the list keeps checking while a new version is being read", async () => {
  spyRequest();
  const calls = setupDirect({
    files: [row({ status: "not_read", page_count: null })],
    versions: [], // version links need the router
  });
  fireEvent.click(await screen.findByRole("button", { name: "report.pdf" }));
  const dialog = await screen.findByRole("dialog");
  fireEvent.change(within(dialog).getByLabelText("Upload new version"), {
    target: { files: [new File(["hello"], "note.txt", { type: "text/plain" })] },
  });
  fireEvent.click(within(dialog).getByRole("button", { name: "Add version" }));
  await within(dialog).findByText(en["files.sheet.versionAdded"]);
  const before = filesGets(calls);
  await waitFor(() => {
    expect(filesGets(calls)).toBeGreaterThan(before + 2);
  });
});

test("a new version is read right away, like a new file", async () => {
  spyRequest();
  const calls = setup();
  fireEvent.click(await screen.findByRole("button", { name: "report.pdf" }));
  const dialog = await screen.findByRole("dialog");
  fireEvent.change(within(dialog).getByLabelText("Upload new version"), {
    target: { files: [new File(["hello"], "note.txt", { type: "text/plain" })] },
  });
  fireEvent.click(within(dialog).getByRole("button", { name: "Add version" }));
  expect(await within(dialog).findByText(en["files.sheet.versionAdded"])).toBeInTheDocument();
  expect(
    calls.filter((c) => c === `POST ${BASE}/documents/${DOC_A}/versions/${VER_NEW}/extractions`),
  ).toHaveLength(1);
});

test("a deduplicated new version says it was already added", async () => {
  spyRequest();
  const calls = setup({ uploadResult: version({ deduplicated: true }) });
  fireEvent.click(await screen.findByRole("button", { name: "report.pdf" }));
  const dialog = await screen.findByRole("dialog");
  fireEvent.change(within(dialog).getByLabelText("Upload new version"), {
    target: { files: [new File(["hello"], "note.txt", { type: "text/plain" })] },
  });
  fireEvent.click(within(dialog).getByRole("button", { name: "Add version" }));
  expect(await within(dialog).findByText("This version was already added.")).toBeInTheDocument();
  expect(calls.filter((c) => c.endsWith("/extractions"))).toEqual([]);
});

test("after a read starts here the list polls while a row is not read, then stops after 2 minutes", async () => {
  spyRequest();
  const calls = setupDirect({ files: [row({ status: "not_read" })] });
  await screen.findByRole("table", { name: "Files list" });
  fireEvent.change(screen.getByLabelText("Choose a file"), {
    target: { files: [new File(["hello"], "note.txt", { type: "text/plain" })] },
  });
  fireEvent.click(screen.getByRole("button", { name: "Add file" }));
  await screen.findByText("report.pdf added.");
  const afterUpload = filesGets(calls);
  await waitFor(() => {
    expect(filesGets(calls)).toBeGreaterThanOrEqual(afterUpload + 2);
  });
  const real = Date.now();
  vi.spyOn(Date, "now").mockReturnValue(real + 3 * 60 * 1000);
  await sleep(80);
  const settled = filesGets(calls);
  await sleep(120);
  expect(filesGets(calls)).toBe(settled);
});

test("no read started here means no polling, even with a not read row", async () => {
  const calls = setupDirect({ files: [row({ status: "not_read" })] });
  await screen.findByRole("table", { name: "Files list" });
  await sleep(150);
  expect(filesGets(calls)).toBe(1);
});

const devHeading = () =>
  screen.findByRole("heading", { level: 2, name: en["flow.step.upload.title"] });

test("/dev/files is step 1 of 12 with one h1 and says the step calls no model", async () => {
  setup({}, "/dev/files");
  await devHeading();
  expect(await screen.findByText("Step 1 of 12")).toBeInTheDocument();
  expect(await screen.findByText(en["inspector.model.none"])).toBeInTheDocument();
  expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
  expect(await screen.findByRole("table", { name: "Files list" })).toBeInTheDocument();
});

test("/dev/files is translated in Arabic with one h1", async () => {
  setup({}, "/dev/files");
  await devHeading();
  fireEvent.click(screen.getByRole("button", { name: /Switch language/ }));
  const arabic = ar["flow.step_of"].replace("{{n}}", "1").replace("{{total}}", "12");
  const label = await screen.findByText(arabic);
  expect(document.documentElement.dir).toBe("rtl");
  expect(label.closest("[dir]")?.getAttribute("dir")).toBe("rtl");
  expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
});
