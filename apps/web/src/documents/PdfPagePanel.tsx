import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { LoadingState } from "@/components/states";
import type { ApiClient } from "../api/client.ts";
import type { components } from "../api/schema";
import { PROJECT_ID } from "../config.ts";

type AnchorRegionResult = components["schemas"]["AnchorRegionResult"];
type PageList = components["schemas"]["PageList"];

const MAX_POLLS = 150;
const KNOWN_REASONS = new Set<string>([
  "not_pdf",
  "no_page_set",
  "no_geometry",
  "no_char_boxes",
  "inexact_mapping",
  "partial_boxes",
  "overlaps_unselected",
]);

interface Props {
  client: ApiClient;
  viewId: string;
  result: AnchorRegionResult;
  pollMs?: number;
}

const pct = (v: number) => `${String(Number((v * 100).toFixed(4)))}%`;

type JobState = { kind: "idle" } | { kind: "running" } | { kind: "failed"; code: string };

/** Page picture and region boxes for one anchor. Images come only from our API, as a blob. */
export default function PdfPagePanel({ client, viewId, result, pollMs = 2000 }: Props) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const pageIndex = result.page_index ?? null;
  const [job, setJob] = useState<JobState>({ kind: "idle" });
  const [jobId, setJobId] = useState<string | null>(null);

  const pages = useQuery({
    queryKey: ["pages", PROJECT_ID, viewId],
    retry: false,
    queryFn: async (): Promise<PageList | "none"> => {
      const { data, error, response } = await client.GET(
        "/api/v1/projects/{project_id}/views/{view_id}/pages",
        { params: { path: { project_id: PROJECT_ID, view_id: viewId } } },
      );
      if (response.status === 404) {
        const code = (error as { error?: { code?: string } } | undefined)?.error?.code;
        if (code === "no_page_set") return "none";
      }
      if (error || !data) throw new Error("pages_request_failed");
      return data;
    },
  });

  const build = useMutation({
    mutationFn: async () => {
      const { data, error } = await client.POST(
        "/api/v1/projects/{project_id}/views/{view_id}/pages",
        { params: { path: { project_id: PROJECT_ID, view_id: viewId } } },
      );
      if (error || !data) {
        const code = (error as { error?: { code?: string } } | undefined)?.error?.code;
        throw new Error(typeof code === "string" && code !== "" ? code : "build_request_failed");
      }
      return data;
    },
    onError: (err) => {
      setJob({ kind: "failed", code: err instanceof Error ? err.message : "build_request_failed" });
    },
    onSuccess: (data) => {
      setJob({ kind: "running" });
      setJobId(data.job_id);
    },
  });

  // Poll the build job every pollMs, at most MAX_POLLS times.
  useEffect(() => {
    if (jobId === null) return;
    let cancelled = false;
    let polls = 0;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const tick = async () => {
      polls += 1;
      try {
        const { data } = await client.GET("/api/v1/projects/{project_id}/jobs/{job_id}", {
          params: { path: { project_id: PROJECT_ID, job_id: jobId } },
        });
        if (cancelled) return;
        if (data?.status === "succeeded") {
          setJob({ kind: "idle" });
          setJobId(null);
          await queryClient.invalidateQueries({ queryKey: ["pages", PROJECT_ID, viewId] });
          return;
        }
        if (data?.status === "failed" || data?.status === "cancelled") {
          setJob({ kind: "failed", code: data.error_code ?? data.status });
          setJobId(null);
          return;
        }
      } catch {
        if (cancelled) return;
      }
      if (polls >= MAX_POLLS) {
        setJob({ kind: "failed", code: "poll_timeout" });
        setJobId(null);
        return;
      }
      timer = setTimeout(() => void tick(), pollMs);
    };
    timer = setTimeout(() => void tick(), pollMs);
    return () => {
      cancelled = true;
      if (timer !== undefined) clearTimeout(timer);
    };
  }, [jobId, client, pollMs, queryClient, viewId]);

  const hasPage =
    pageIndex !== null &&
    pages.data !== undefined &&
    pages.data !== "none" &&
    pages.data.pages.some((p) => p.page_index === pageIndex);
  const imageWanted = hasPage && result.precision !== "unavailable";

  const [imageUrl, setImageUrl] = useState<string | null>(null);
  const [imageError, setImageError] = useState(false);
  useEffect(() => {
    if (!imageWanted || pageIndex === null) return;
    let cancelled = false;
    let created: string | null = null;
    void (async () => {
      try {
        const { data, response } = await client.GET(
          "/api/v1/projects/{project_id}/views/{view_id}/pages/{page_index}/image",
          {
            params: { path: { project_id: PROJECT_ID, view_id: viewId, page_index: pageIndex } },
            parseAs: "blob",
          },
        );
        if (cancelled) return;
        if (!response.ok || !(data instanceof Blob)) {
          setImageError(true);
          return;
        }
        created = URL.createObjectURL(data);
        setImageUrl(created);
      } catch {
        if (!cancelled) setImageError(true);
      }
    })();
    return () => {
      cancelled = true;
      if (created !== null) URL.revokeObjectURL(created);
      setImageUrl(null);
      setImageError(false);
    };
  }, [client, viewId, pageIndex, imageWanted]);

  const pageNo = pageIndex === null ? "" : String(pageIndex + 1);
  const label =
    result.precision === "exact_region"
      ? t("pdf.precision.exact_region")
      : result.precision === "approximate_region"
        ? t("pdf.precision.approximate_region")
        : result.precision === "page_only"
          ? t("pdf.precision.page_only", { page: pageNo })
          : t("pdf.precision.unavailable");
  const reason = result.reason
    ? t(KNOWN_REASONS.has(result.reason) ? `pdf.reason.${result.reason}` : "pdf.reason.unknown")
    : null;
  const drawBoxes =
    result.precision === "exact_region" || result.precision === "approximate_region";
  const regions = drawBoxes
    ? result.regions.filter((r) => pageIndex !== null && r.page_index === pageIndex)
    : [];

  return (
    <Card aria-label={t("pdf.panel.label")} role="region">
      <CardContent className="flex flex-col gap-3">
        <div className="flex flex-wrap items-center gap-2">
          <Badge
            role="status"
            variant={result.precision === "exact_region" ? "default" : "secondary"}
          >
            {label}
          </Badge>
          {reason && <p className="text-sm text-muted-foreground">{reason}</p>}
        </div>
        {pages.isPending && <LoadingState label={t("pdf.loading")} rows={1} />}
        {pages.isError && <Alert variant="destructive">{t("pdf.error")}</Alert>}
        {pages.data === "none" && (
          <Alert role="status">
            <AlertTitle>{t("pdf.not_prepared")}</AlertTitle>
            <AlertDescription className="flex flex-col items-start gap-2">
              <Button
                type="button"
                size="sm"
                disabled={build.isPending || job.kind === "running"}
                onClick={() => {
                  setJob({ kind: "idle" });
                  build.mutate();
                }}
              >
                {t("pdf.prepare")}
              </Button>
              {job.kind === "running" && <p role="status">{t("pdf.building")}</p>}
              {job.kind === "failed" && (
                <p role="alert" className="text-destructive">
                  {t("pdf.build_failed", { code: job.code })}
                </p>
              )}
            </AlertDescription>
          </Alert>
        )}
        {pages.data !== undefined && pages.data !== "none" && pageIndex !== null && !hasPage && (
          <Alert>
            <AlertTitle>{t("pdf.empty")}</AlertTitle>
          </Alert>
        )}
        {imageWanted && imageUrl === null && !imageError && (
          <LoadingState label={t("pdf.loading")} rows={1} />
        )}
        {imageError && <Alert variant="destructive">{t("pdf.error")}</Alert>}
        {imageUrl !== null && (
          <figure
            dir="ltr"
            data-testid="pdf-page-figure"
            style={{ position: "relative", left: 0, margin: 0, maxWidth: "100%", width: "40rem" }}
          >
            <img
              src={imageUrl}
              alt={t("pdf.image.alt", { page: pageNo })}
              aria-label={t("pdf.image.alt", { page: pageNo })}
              style={{ display: "block", width: "100%", height: "auto" }}
            />
            {regions.map((r, i) => (
              <span
                key={`${String(i)}-${String(r.x0)}-${String(r.y0)}`}
                data-testid="pdf-region"
                style={{
                  position: "absolute",
                  left: pct(r.x0),
                  top: pct(r.y0),
                  width: pct(r.x1 - r.x0),
                  height: pct(r.y1 - r.y0),
                  outline: "2px solid currentColor",
                  background: "rgba(255, 220, 0, 0.3)",
                  pointerEvents: "none",
                }}
              />
            ))}
          </figure>
        )}
      </CardContent>
    </Card>
  );
}
