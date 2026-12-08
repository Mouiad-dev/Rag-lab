import { useEffect, useMemo, useRef, useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { ErrorState, LoadingState } from "@/components/states";
import type { ApiClient } from "../api/client.ts";
import type { components } from "../api/schema";
import { PROJECT_ID } from "../config.ts";
import PdfPagePanel from "./PdfPagePanel.tsx";

type AnchorResolveRequest = components["schemas"]["AnchorResolveRequest"];
type AnchorResolution = components["schemas"]["AnchorResolution"];
type AnchorRegionResult = components["schemas"]["AnchorRegionResult"];
type RegionsBody = components["schemas"]["AnchorRegionsRequest"];

const PDF_EXTRACTOR = "pdf-pypdfium2";

const KNOWN_REASONS = new Set<string>([
  "foreign_namespace",
  "not_found",
  "source_mismatch",
  "unsupported_precision",
  "block_not_found",
  "range_out_of_bounds",
  "quote_mismatch",
  "prefix_mismatch",
  "suffix_mismatch",
  "page_mismatch",
  "integrity_error",
]);
const MAX_ANCHORS = 100;
const DEFAULT_CONTRACT_VERSION = "1.1";

const PRECISIONS = new Set<string>([
  "exact_text",
  "exact_region",
  "approximate_region",
  "page_only",
  "unavailable",
]);
const VERSION_RE = /^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$/;

class ViewTooLargeError extends Error {}
class InvalidAnchorError extends Error {}

// Mirrors check_contract_version: any 1.x is accepted.
function validVersion(v: unknown): boolean {
  return typeof v === "string" && VERSION_RE.test(v) && v.startsWith("1.");
}

function isRecord(v: unknown): v is Record<string, unknown> {
  return typeof v === "object" && v !== null && !Array.isArray(v);
}

function isCount(v: unknown): v is number {
  return typeof v === "number" && Number.isInteger(v) && v >= 0;
}

function isAnchor(v: unknown): boolean {
  if (!isRecord(v)) return false;
  const src = v.source;
  if (
    typeof v.anchor_id !== "string" ||
    v.anchor_id === "" ||
    typeof v.block_id !== "string" ||
    v.block_id === "" ||
    typeof v.precision !== "string" ||
    !PRECISIONS.has(v.precision) ||
    !isRecord(src)
  ) {
    return false;
  }
  if (v.contract_version !== undefined && !validVersion(v.contract_version)) return false;
  if (v.precision === "exact_text" && (v.text_range === undefined || v.text_range === null)) {
    return false;
  }
  for (const k of [
    "document_id",
    "document_version_id",
    "extraction_view_id",
    "provider_namespace",
  ]) {
    if (typeof src[k] !== "string") return false;
  }
  if (v.text_range !== undefined && v.text_range !== null) {
    const r = v.text_range;
    if (!isRecord(r) || !isCount(r.start) || !isCount(r.end) || r.end < r.start) return false;
  }
  return true;
}

/** Parse pasted JSON into an AnchorResolveRequest; a bare anchor object is wrapped. Null if invalid. */
export function parseAnchorRequest(raw: string): AnchorResolveRequest | null {
  let parsed: unknown;
  try {
    parsed = JSON.parse(raw);
  } catch {
    return null;
  }
  if (!isRecord(parsed)) return null;
  const anchors = Array.isArray(parsed.anchors) ? parsed.anchors : [parsed];
  if (anchors.length < 1 || anchors.length > MAX_ANCHORS || !anchors.every(isAnchor)) {
    return null;
  }
  if (Array.isArray(parsed.anchors) && parsed.contract_version !== undefined) {
    if (!validVersion(parsed.contract_version)) return null;
  }
  const version =
    Array.isArray(parsed.anchors) && typeof parsed.contract_version === "string"
      ? parsed.contract_version
      : DEFAULT_CONTRACT_VERSION;
  return {
    contract_version: version,
    anchors: anchors as AnchorResolveRequest["anchors"],
  };
}

interface Highlight {
  index: number;
  blockId: string;
  start: number;
  end: number;
}

export interface InitialTarget {
  blockId: string;
  start?: number | undefined;
  end?: number | undefined;
}

interface Props {
  client: ApiClient;
  viewId: string;
  initialTarget?: InitialTarget | undefined;
}

export default function SourceInspector({ client, viewId, initialTarget }: Props) {
  const { t } = useTranslation();
  const [raw, setRaw] = useState("");
  const [invalid, setInvalid] = useState(false);
  const [results, setResults] = useState<AnchorResolution[]>([]);
  const [highlight, setHighlight] = useState<Highlight | null>(null);
  const [regionResult, setRegionResult] = useState<AnchorRegionResult | null>(null);
  const [regionsFailed, setRegionsFailed] = useState(false);
  const markRef = useRef<HTMLElement | null>(null);
  const outlineRef = useRef<HTMLParagraphElement | null>(null);

  const view = useQuery({
    queryKey: ["view", PROJECT_ID, viewId],
    retry: false,
    queryFn: async () => {
      const { data, error, response } = await client.GET(
        "/api/v1/projects/{project_id}/views/{view_id}",
        { params: { path: { project_id: PROJECT_ID, view_id: viewId } } },
      );
      if (response.status === 413) {
        throw new ViewTooLargeError("view_too_large");
      }
      if (error || !data) {
        throw new Error("view_request_failed");
      }
      return data;
    },
  });

  const extractor = view.data?.extractor;

  const resolve = useMutation({
    mutationFn: async (body: AnchorResolveRequest) => {
      const { data, error, response } = await client.POST(
        "/api/v1/projects/{project_id}/anchors:resolve",
        { params: { path: { project_id: PROJECT_ID } }, body },
      );
      if (response.status === 422) {
        throw new InvalidAnchorError("anchor_invalid");
      }
      if (error || !data) {
        throw new Error("resolve_request_failed");
      }
      // PDF view: an exact anchor for this view also asks for its page regions.
      let regions: AnchorRegionResult | null = null;
      let regionsFailed = false;
      const hitIdx = data.results.findIndex(
        (r, i) => r.status === "exact" && body.anchors[i]?.source.extraction_view_id === viewId,
      );
      const hitAnchor = hitIdx >= 0 ? body.anchors[hitIdx] : undefined;
      if (extractor === PDF_EXTRACTOR && hitAnchor) {
        try {
          const res = await client.POST("/api/v1/projects/{project_id}/anchors:regions", {
            params: { path: { project_id: PROJECT_ID } },
            body: {
              contract_version: "1.0",
              anchors: [hitAnchor as RegionsBody["anchors"][number]],
            },
          });
          regions = (res.data?.results[0] as AnchorRegionResult | undefined) ?? null;
          if (res.error || !res.response.ok || regions === null) regionsFailed = true;
        } catch {
          regions = null;
          regionsFailed = true;
        }
      }
      return { body, data, regions, regionsFailed };
    },
    onSuccess: ({ body, data, regions, regionsFailed }) => {
      setResults(data.results);
      setRegionResult(regions);
      setRegionsFailed(regionsFailed);
      // Only an exact result for an anchor that targets this view is highlighted.
      const idx = data.results.findIndex(
        (r, i) => r.status === "exact" && body.anchors[i]?.source.extraction_view_id === viewId,
      );
      const hit = idx >= 0 ? data.results[idx] : undefined;
      const range = idx >= 0 ? body.anchors[idx]?.text_range : undefined;
      if (hit?.block_id && range) {
        setHighlight({ index: idx, blockId: hit.block_id, start: range.start, end: range.end });
      } else {
        setHighlight(null);
      }
    },
    onError: () => {
      setResults([]);
      setRegionResult(null);
      setRegionsFailed(false);
      setHighlight(null);
    },
  });

  const submit = () => {
    const body = parseAnchorRequest(raw);
    if (body === null) {
      setInvalid(true);
      setResults([]);
      setRegionResult(null);
      setRegionsFailed(false);
      setHighlight(null);
      return;
    }
    setInvalid(false);
    resolve.mutate(body);
  };

  const data = view.data;
  // Split the canonical text into code points once; offsets index this array.
  const points = useMemo(() => (data ? Array.from(data.canonical_text) : []), [data]);

  // Deep link: resolve the target against the loaded blocks (code points within one block).
  const target = useMemo(() => {
    if (!initialTarget || !data) return null;
    const b = data.blocks.find((x) => x.block_id === initialTarget.blockId);
    if (!b) return { ok: false as const };
    const length = b.end - b.start;
    const { start, end } = initialTarget;
    const hasRange = start !== undefined && end !== undefined;
    if (hasRange && end > length) return { ok: false as const };
    return {
      ok: true as const,
      blockId: b.block_id,
      range: hasRange && start < end ? { start, end } : null,
    };
  }, [initialTarget, data]);

  const effective = useMemo<Highlight | null>(
    () =>
      highlight ??
      (target?.ok && target.range
        ? { index: -1, blockId: target.blockId, start: target.range.start, end: target.range.end }
        : null),
    [highlight, target],
  );

  useEffect(() => {
    if (effective !== null) {
      markRef.current?.scrollIntoView?.({ block: "center" });
    } else if (target?.ok) {
      outlineRef.current?.scrollIntoView?.({ block: "center" });
    }
  }, [effective, target]);
  return (
    <Card>
      <CardHeader>
        <CardTitle>{t("inspector.title")}</CardTitle>
      </CardHeader>
      <CardContent className="flex flex-col gap-3">
        {view.isPending && <LoadingState label={t("inspector.loading")} />}
        {view.error instanceof ViewTooLargeError && (
          <Alert variant="destructive">
            <AlertTitle>{t("inspector.too_large")}</AlertTitle>
            <AlertDescription>{t("inspector.too_large.next")}</AlertDescription>
          </Alert>
        )}
        {view.isError && !(view.error instanceof ViewTooLargeError) && (
          <ErrorState title={t("error.load")} code="view_request_failed" />
        )}
        {target && !target.ok && (
          <Alert>
            <AlertTitle>{t("inspector.reason.range_out_of_bounds")}</AlertTitle>
            <AlertDescription>{t("inspector.deeplink.next")}</AlertDescription>
          </Alert>
        )}
        {data && (
          <div
            aria-label={t("inspector.blocks.label")}
            role="group"
            className="flex flex-col gap-2 rounded-lg border p-3 text-sm"
          >
            {data.blocks.map((b) => {
              const chars = points.slice(b.start, b.end);
              const h = effective?.blockId === b.block_id ? effective : null;
              const outlined = target?.ok === true && !effective && target.blockId === b.block_id;
              return (
                <p
                  key={b.block_id}
                  dir="auto"
                  ref={outlined ? outlineRef : undefined}
                  data-outlined={outlined ? "true" : undefined}
                  className={`whitespace-pre-wrap${outlined ? " outline-2 outline-ring" : ""}`}
                >
                  {h ? (
                    <>
                      {chars.slice(0, h.start).join("")}
                      <mark
                        ref={markRef}
                        className="rounded-sm bg-accent px-0.5 text-accent-foreground"
                      >
                        {chars.slice(h.start, h.end).join("")}
                      </mark>
                      {chars.slice(h.end).join("")}
                    </>
                  ) : (
                    chars.join("")
                  )}
                </p>
              );
            })}
          </div>
        )}
        <label htmlFor="anchor-json" className="text-sm font-medium">
          {t("inspector.anchor.label")}
        </label>
        <textarea
          id="anchor-json"
          dir="ltr"
          rows={6}
          className="w-full rounded-lg border bg-background p-2 font-mono text-sm"
          value={raw}
          onChange={(e) => {
            setRaw(e.target.value);
          }}
        />
        <div>
          <Button type="button" disabled={resolve.isPending} onClick={submit}>
            {t("inspector.anchor.submit")}
          </Button>
        </div>
        {(invalid || resolve.error instanceof InvalidAnchorError) && (
          <Alert variant="destructive">{t("inspector.anchor.invalid")}</Alert>
        )}
        {resolve.isError && !(resolve.error instanceof InvalidAnchorError) && (
          <Alert variant="destructive">{t("inspector.anchor.failed")}</Alert>
        )}
        {regionsFailed && <Alert variant="destructive">{t("pdf.regions_failed")}</Alert>}
        {regionResult !== null && (
          <PdfPagePanel
            key={`${viewId}|${regionResult.anchor_id}|${String(regionResult.page_index)}`}
            client={client}
            viewId={viewId}
            result={regionResult}
          />
        )}
        {results.length > 0 && (
          <ul
            aria-label={t("inspector.results.label")}
            aria-live="polite"
            className="flex flex-col gap-1"
          >
            {results.map((r, i) => (
              <li
                key={`${r.status}-${String(i)}`}
                className="flex flex-wrap items-center gap-2 text-sm"
              >
                <Badge variant={r.status === "exact" ? "default" : "secondary"}>
                  {t(`inspector.status.${r.status}`)}
                  {highlight?.index === i && ` (${t("inspector.highlighted")})`}
                </Badge>
                {r.reason && (
                  <span>
                    {t(
                      KNOWN_REASONS.has(r.reason)
                        ? `inspector.reason.${r.reason}`
                        : "inspector.reason.unknown",
                    )}
                  </span>
                )}
              </li>
            ))}
          </ul>
        )}
      </CardContent>
    </Card>
  );
}
