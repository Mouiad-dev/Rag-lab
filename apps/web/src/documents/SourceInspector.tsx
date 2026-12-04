import { useEffect, useMemo, useRef, useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import type { ApiClient } from "../api/client.ts";
import type { components } from "../api/schema";
import { PROJECT_ID } from "../config.ts";

type AnchorResolveRequest = components["schemas"]["AnchorResolveRequest"];
type AnchorResolution = components["schemas"]["AnchorResolution"];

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

interface Props {
  client: ApiClient;
  viewId: string;
}

export default function SourceInspector({ client, viewId }: Props) {
  const { t } = useTranslation();
  const [raw, setRaw] = useState("");
  const [invalid, setInvalid] = useState(false);
  const [results, setResults] = useState<AnchorResolution[]>([]);
  const [highlight, setHighlight] = useState<Highlight | null>(null);
  const markRef = useRef<HTMLElement | null>(null);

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
      return { body, data };
    },
    onSuccess: ({ body, data }) => {
      setResults(data.results);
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
      setHighlight(null);
    },
  });

  const submit = () => {
    const body = parseAnchorRequest(raw);
    if (body === null) {
      setInvalid(true);
      setResults([]);
      setHighlight(null);
      return;
    }
    setInvalid(false);
    resolve.mutate(body);
  };

  const data = view.data;
  // Split the canonical text into code points once; offsets index this array.
  const points = useMemo(() => (data ? Array.from(data.canonical_text) : []), [data]);

  useEffect(() => {
    if (highlight !== null) {
      markRef.current?.scrollIntoView?.({ block: "center" });
    }
  }, [highlight]);
  return (
    <div>
      <h4>{t("inspector.title")}</h4>
      {view.isPending && <p role="status">{t("inspector.loading")}</p>}
      {view.error instanceof ViewTooLargeError && <p role="alert">{t("inspector.too_large")}</p>}
      {view.isError && !(view.error instanceof ViewTooLargeError) && (
        <p role="alert">{t("error.load")}</p>
      )}
      {data && (
        <div aria-label={t("inspector.blocks.label")} role="group">
          {data.blocks.map((b) => {
            const chars = points.slice(b.start, b.end);
            const h = highlight?.blockId === b.block_id ? highlight : null;
            return (
              <p key={b.block_id} dir="auto" style={{ whiteSpace: "pre-wrap" }}>
                {h ? (
                  <>
                    {chars.slice(0, h.start).join("")}
                    <mark ref={markRef}>{chars.slice(h.start, h.end).join("")}</mark>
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
      <label htmlFor="anchor-json">{t("inspector.anchor.label")}</label>
      <textarea
        id="anchor-json"
        dir="ltr"
        rows={6}
        value={raw}
        onChange={(e) => {
          setRaw(e.target.value);
        }}
      />
      <button type="button" disabled={resolve.isPending} onClick={submit}>
        {t("inspector.anchor.submit")}
      </button>
      {(invalid || resolve.error instanceof InvalidAnchorError) && (
        <p role="alert">{t("inspector.anchor.invalid")}</p>
      )}
      {resolve.isError && !(resolve.error instanceof InvalidAnchorError) && (
        <p role="alert">{t("inspector.anchor.failed")}</p>
      )}
      {results.length > 0 && (
        <ul aria-label={t("inspector.results.label")} aria-live="polite">
          {results.map((r, i) => (
            <li key={`${r.status}-${String(i)}`}>
              {t(`inspector.status.${r.status}`)}
              {r.reason &&
                `: ${t(KNOWN_REASONS.has(r.reason) ? `inspector.reason.${r.reason}` : "inspector.reason.unknown")}`}
              {highlight?.index === i && ` (${t("inspector.highlighted")})`}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
