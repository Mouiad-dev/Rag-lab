import { Link } from "@tanstack/react-router";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { AlertCircleIcon } from "lucide-react";
import { useRef, useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet";
import { Skeleton } from "@/components/ui/skeleton";
import { cn } from "@/lib/utils";
import type { ApiClient } from "../api/client.ts";
import { PageTitle } from "../components/PageHeadingLevel.tsx";
import { PROJECT_ID } from "../config.ts";
import StepPage from "../flow/StepPage.tsx";
import { usePublishInspector } from "../inspector/InspectorContext.tsx";
import {
  PAGE_SIZE,
  enqueueRead,
  typeKey,
  uploadFile,
  uploadVersion,
  useFileVersions,
  useFiles,
  type FileRow,
  type VersionRow,
} from "./filesApi.ts";
import { uploadErrorKey } from "./uploadError.ts";

// Design note: every value comes from the files route. A null page count is shown as a dash
// with the words "Not known"; nothing is guessed. File names are untrusted and shown as text.

const ACCEPT = ".txt,.md,.markdown,.html,.htm,.pdf";
const POLL_MS = 3000;
const POLL_WINDOW_MS = 2 * 60 * 1000;
const PILL =
  "min-h-11 rounded-full bg-primary px-5 text-sm font-bold text-primary-foreground outline-none hover:bg-primary-hover focus-visible:ring-3 focus-visible:ring-ring/50 disabled:opacity-50";
const PILL_SOFT =
  "min-h-11 rounded-full bg-muted px-4 text-sm font-semibold text-foreground outline-none focus-visible:ring-3 focus-visible:ring-ring/50 disabled:opacity-50";

interface Props {
  client: ApiClient;
  pollMs?: number;
}

/** The plain Calm page at /files. */
export default function FilesPage({ client, pollMs }: Props) {
  return <FilesContent client={client} {...(pollMs === undefined ? {} : { pollMs })} />;
}

/** The same content inside the For dev step page (step 1 of 12, live inspector). */
export function FilesStepPage({ client, pollMs }: Props) {
  const [last, setLast] = useState<VersionRow | null>(null);
  usePublishInspector("upload", { modelUse: "none", ...(last === null ? {} : { raw: last }) });
  return (
    <StepPage topic="upload">
      <FilesContent
        client={client}
        showTitle={false}
        onUploaded={setLast}
        {...(pollMs === undefined ? {} : { pollMs })}
      />
    </StepPage>
  );
}

function FilesContent({
  client,
  pollMs = POLL_MS,
  showTitle = true,
  onUploaded,
}: Props & { showTitle?: boolean; onUploaded?: (v: VersionRow) => void }) {
  const { t, i18n } = useTranslation();
  const lang = i18n.resolvedLanguage;
  const queryClient = useQueryClient();
  const [offset, setOffset] = useState(0);
  const [file, setFile] = useState<File | null>(null);
  const [inputKey, setInputKey] = useState(0);
  const [pollUntil, setPollUntil] = useState(0);
  const [openId, setOpenId] = useState<string | null>(null);
  const returnTo = useRef<HTMLElement | null>(null);

  const list = useFiles(client, offset, { until: pollUntil, ms: pollMs });
  const items = list.data?.items ?? [];
  const openRow = items.find((f) => f.document_id === openId) ?? null;

  const refetchAll = () => queryClient.invalidateQueries({ queryKey: ["files", PROJECT_ID] });
  const startPolling = () => {
    setPollUntil(Date.now() + POLL_WINDOW_MS);
  };

  const upload = useMutation({
    mutationFn: async (chosen: File) => {
      const added = await uploadFile(client, chosen);
      if (added.deduplicated) return { added, readFailed: false };
      try {
        await enqueueRead(client, added.document_id, added.version_id);
        startPolling();
        return { added, readFailed: false };
      } catch {
        return { added, readFailed: true };
      }
    },
    onSuccess: async (result) => {
      setFile(null);
      setInputKey((k) => k + 1);
      onUploaded?.(result.added);
      await refetchAll();
    },
  });

  function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (file) upload.mutate(file);
  }

  const dateOf = (iso: string) =>
    new Intl.DateTimeFormat(lang, { dateStyle: "medium" }).format(new Date(iso));
  const th = "px-3.5 py-2.5 text-start text-xs font-bold text-muted-foreground";
  const td = "px-3.5 py-2.5 align-top";

  function renderBody() {
    if (list.isError) {
      return (
        <div
          role="alert"
          className="flex flex-wrap items-center gap-3 px-[18px] py-3 text-destructive"
        >
          <AlertCircleIcon aria-hidden="true" className="size-4 shrink-0" />
          <p>{t("files.error")}</p>
          <button
            type="button"
            className={PILL_SOFT}
            onClick={() => {
              void list.refetch();
            }}
          >
            {t("files.retry")}
          </button>
        </div>
      );
    }
    if (list.isPending) {
      return (
        <div role="status" aria-busy="true" className="flex flex-col gap-2 px-[18px] pb-4">
          <span className="sr-only">{t("files.loading")}</span>
          {[0, 1, 2].map((i) => (
            <Skeleton key={i} data-testid="files-skeleton" className="h-9 w-full" />
          ))}
        </div>
      );
    }
    if (items.length === 0) {
      return (
        <p className="px-[18px] pb-4 text-sm">
          {offset === 0 ? t("files.empty") : t("files.noMore")}
        </p>
      );
    }
    return (
      <table aria-label={t("files.list.label")} className="w-full min-w-[720px] text-sm">
        <thead>
          <tr>
            <th scope="col" className={th}>
              {t("files.col.name")}
            </th>
            <th scope="col" className={th}>
              {t("files.col.type")}
            </th>
            <th scope="col" className={th}>
              {t("files.col.pages")}
            </th>
            <th scope="col" className={th}>
              {t("files.col.versions")}
            </th>
            <th scope="col" className={th}>
              {t("files.col.status")}
            </th>
            <th scope="col" className={th}>
              {t("files.col.added")}
            </th>
          </tr>
        </thead>
        <tbody>
          {items.map((f) => {
            const key = typeKey(f.media_type);
            return (
              <tr key={f.document_id} className="border-t border-border">
                <th scope="row" className={cn(td, "text-start font-normal")}>
                  <button
                    type="button"
                    className="rounded text-start font-semibold text-primary underline underline-offset-4 outline-none focus-visible:ring-3 focus-visible:ring-ring/50"
                    onClick={(event) => {
                      returnTo.current = event.currentTarget;
                      setOpenId(f.document_id);
                    }}
                  >
                    <bdi dir="auto">{f.name}</bdi>
                  </button>
                </th>
                <td className={td}>{key !== null ? t(key) : f.media_type}</td>
                <td className={cn(td, "tabular-nums")}>
                  {f.page_count !== null ? (
                    f.page_count
                  ) : (
                    <>
                      <span aria-hidden="true">{"\u2013"}</span>
                      <span className="sr-only">{t("files.notKnown")}</span>
                    </>
                  )}
                </td>
                <td className={cn(td, "tabular-nums")}>{f.version_count}</td>
                <td className={td}>
                  <span
                    className={cn(
                      "inline-block rounded-full px-3 py-0.5 text-xs font-bold",
                      f.status === "ready"
                        ? "bg-success-soft text-success-soft-foreground"
                        : "bg-warning text-warning-foreground",
                    )}
                  >
                    {f.status === "ready" ? t("files.status.ready") : t("files.status.notRead")}
                  </span>
                </td>
                <td className={cn(td, "whitespace-nowrap")}>{dateOf(f.added_at)}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
    );
  }

  return (
    <div className="flex w-full flex-col gap-[18px]">
      <div className="flex flex-col gap-1">
        {showTitle && (
          <PageTitle className="text-[28px] font-extrabold">{t("files.title")}</PageTitle>
        )}
        <p className="text-sm text-muted-foreground">{t("files.sub")}</p>
      </div>
      <section className="rounded-card bg-card px-[18px] py-4">
        <form
          onSubmit={onSubmit}
          aria-label={t("files.upload.form")}
          className="flex flex-wrap items-center gap-3"
        >
          <FilePicker
            key={inputKey}
            id="files-upload-input"
            file={file}
            onChange={setFile}
            className="min-w-[240px] flex-1"
          />
          <button type="submit" disabled={!file || upload.isPending} className={PILL}>
            {upload.isPending ? t("files.upload.busy") : t("files.upload.add")}
          </button>
        </form>
        {upload.isError && (
          <p role="alert" className="mt-3 text-sm text-destructive">
            {t(uploadErrorKey(upload.error))}
          </p>
        )}
        {upload.isSuccess && (
          <p role="status" className="mt-3 text-sm">
            {upload.data.added.deduplicated
              ? t("files.upload.duplicate", { name: upload.data.added.original_filename })
              : t("files.upload.done", { name: upload.data.added.original_filename })}
            {upload.data.readFailed ? ` ${t("files.upload.readFailed")}` : ""}
          </p>
        )}
      </section>
      <section className="relative overflow-x-auto rounded-card bg-card">
        <h2 className="px-[18px] pt-4 pb-2 text-base font-extrabold">{t("files.list.title")}</h2>
        {renderBody()}
      </section>
      <div className="flex gap-2">
        <button
          type="button"
          className={PILL_SOFT}
          disabled={offset === 0}
          onClick={() => {
            setOffset(Math.max(0, offset - PAGE_SIZE));
          }}
        >
          {t("files.page.prev")}
        </button>
        <button
          type="button"
          className={PILL_SOFT}
          disabled={items.length < PAGE_SIZE}
          onClick={() => {
            setOffset(offset + PAGE_SIZE);
          }}
        >
          {t("files.page.next")}
        </button>
      </div>
      <Sheet
        open={openRow !== null}
        onOpenChange={(open) => {
          if (!open) setOpenId(null);
        }}
      >
        {openRow !== null && (
          <SheetContent
            side={i18n.dir() === "rtl" ? "left" : "right"}
            onCloseAutoFocus={(event) => {
              event.preventDefault();
              returnTo.current?.focus();
            }}
          >
            <FileSheet
              client={client}
              row={openRow}
              dateOf={dateOf}
              onChanged={refetchAll}
              onReadStarted={startPolling}
            />
          </SheetContent>
        )}
      </Sheet>
    </div>
  );
}

/**
 * The native file input shows its text in the browser's language, so it is visually hidden (still
 * focusable) and its label is the visible button. Change the key to clear the input.
 */
function FilePicker({
  id,
  file,
  onChange,
  className,
}: {
  id: string;
  file: File | null;
  onChange: (file: File | null) => void;
  className?: string;
}) {
  const { t } = useTranslation();
  const nameId = `${id}-name`;
  return (
    <div className={cn("relative flex flex-wrap items-center gap-3", className)}>
      <input
        id={id}
        type="file"
        accept={ACCEPT}
        aria-describedby={nameId}
        className="peer sr-only"
        onChange={(event) => {
          onChange(event.target.files?.[0] ?? null);
        }}
      />
      <label
        htmlFor={id}
        className={cn(
          PILL_SOFT,
          "inline-flex cursor-pointer items-center peer-focus-visible:ring-3 peer-focus-visible:ring-ring/50",
        )}
      >
        {t("files.upload.label")}
      </label>
      <span id={nameId} className="min-w-0 text-sm wrap-anywhere text-muted-foreground">
        {file === null ? t("files.upload.none") : <bdi dir="auto">{file.name}</bdi>}
      </span>
    </div>
  );
}

function FileSheet({
  client,
  row,
  dateOf,
  onChanged,
  onReadStarted,
}: {
  client: ApiClient;
  row: FileRow;
  dateOf: (iso: string) => string;
  onChanged: () => Promise<unknown>;
  onReadStarted: () => void;
}) {
  const { t, i18n } = useTranslation();
  const queryClient = useQueryClient();
  const versions = useFileVersions(client, row.document_id);
  const [next, setNext] = useState<File | null>(null);
  const [inputKey, setInputKey] = useState(0);
  const size = (bytes: number) =>
    bytes < 1024
      ? new Intl.NumberFormat(i18n.resolvedLanguage, {
          style: "unit",
          unit: "byte",
          unitDisplay: "long",
        }).format(bytes)
      : new Intl.NumberFormat(i18n.resolvedLanguage, {
          style: "unit",
          unit: "kilobyte",
          maximumFractionDigits: 1,
        }).format(bytes / 1024);

  const read = useMutation({
    mutationFn: () => enqueueRead(client, row.document_id, row.latest_version_id),
    onSuccess: async () => {
      onReadStarted();
      await onChanged();
    },
  });
  const addVersion = useMutation({
    mutationFn: async (chosen: File) => {
      const added = await uploadVersion(client, row.document_id, chosen);
      if (added.deduplicated) return { added, readFailed: false };
      try {
        // A new version is read right away, like a new file.
        await enqueueRead(client, added.document_id, added.version_id);
        return { added, readFailed: false };
      } catch {
        return { added, readFailed: true };
      }
    },
    onSuccess: async (result) => {
      setNext(null);
      setInputKey((k) => k + 1);
      read.reset(); // an earlier read was for the older version
      if (!result.added.deduplicated && !result.readFailed) onReadStarted();
      await queryClient.invalidateQueries({ queryKey: ["versions", PROJECT_ID, row.document_id] });
      await onChanged();
    },
  });

  const sorted = [...(versions.data ?? [])].sort((a, b) => b.version_number - a.version_number);
  return (
    <>
      <SheetHeader>
        <SheetTitle>
          <bdi dir="auto">{row.name}</bdi>
        </SheetTitle>
        <SheetDescription>{t("files.sheet.desc")}</SheetDescription>
      </SheetHeader>
      <div className="flex flex-col gap-4 overflow-y-auto px-4 pb-4">
        {row.status === "not_read" && (
          <div>
            <button
              type="button"
              className={PILL}
              disabled={read.isPending || read.isSuccess}
              onClick={() => {
                read.mutate();
              }}
            >
              {read.isPending ? t("files.sheet.reading") : t("files.sheet.read")}
            </button>
            {read.isError && (
              <p role="alert" className="mt-2 text-sm text-destructive">
                {t("files.sheet.readError")}
              </p>
            )}
            {read.isSuccess && (
              <p role="status" className="mt-2 text-sm">
                {t("files.sheet.readStarted")}
              </p>
            )}
          </div>
        )}
        <h3 className="text-sm font-extrabold">{t("files.sheet.versions")}</h3>
        {versions.isError && (
          <div role="alert" className="flex flex-wrap items-center gap-3 text-destructive">
            <p>{t("files.sheet.versionsError")}</p>
            <button
              type="button"
              className={PILL_SOFT}
              onClick={() => {
                void versions.refetch();
              }}
            >
              {t("files.retry")}
            </button>
          </div>
        )}
        {versions.isPending && (
          <div role="status" aria-busy="true">
            <span className="sr-only">{t("files.loading")}</span>
            <Skeleton className="h-9 w-full" />
          </div>
        )}
        {versions.isSuccess && (
          <ul aria-label={t("files.sheet.versions")} className="flex flex-col gap-2">
            {sorted.map((v) => (
              <li
                key={v.version_id}
                className="flex flex-wrap items-center justify-between gap-2 rounded-lg bg-muted px-3 py-2"
              >
                <div className="flex flex-col">
                  <span className="font-semibold">
                    {t("files.version.n", { n: v.version_number })}
                  </span>
                  <span className="text-xs text-muted-foreground">
                    {dateOf(v.created_at)} {"\u00b7"} {size(v.size_bytes)}
                  </span>
                </div>
                <Link
                  to="/files/$documentId/versions/$versionId"
                  params={{ documentId: v.document_id, versionId: v.version_id }}
                  aria-label={t("files.version.openLabel", { n: v.version_number })}
                  className="text-sm font-semibold text-primary underline underline-offset-4"
                >
                  {t("files.version.open")}
                </Link>
              </li>
            ))}
          </ul>
        )}
        <form
          className="flex flex-col gap-2"
          onSubmit={(event) => {
            event.preventDefault();
            if (next) addVersion.mutate(next);
          }}
        >
          <label htmlFor="files-version-input" className="text-sm font-semibold">
            {t("files.sheet.newVersion")}
          </label>
          <FilePicker key={inputKey} id="files-version-input" file={next} onChange={setNext} />
          <div>
            <button type="submit" className={PILL_SOFT} disabled={!next || addVersion.isPending}>
              {addVersion.isPending ? t("files.upload.busy") : t("files.sheet.addVersion")}
            </button>
          </div>
          {addVersion.isError && (
            <p role="alert" className="text-sm text-destructive">
              {t(uploadErrorKey(addVersion.error))}
            </p>
          )}
          {addVersion.isSuccess && (
            <p role="status" className="text-sm">
              {addVersion.data.added.deduplicated
                ? t("files.sheet.versionDuplicate")
                : t("files.sheet.versionAdded")}
              {addVersion.data.readFailed ? ` ${t("files.upload.readFailed")}` : ""}
            </p>
          )}
        </form>
      </div>
    </>
  );
}
