import { useEffect, useState } from "react";
import { Link } from "@tanstack/react-router";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { Loader2Icon } from "lucide-react";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { ErrorState, LoadingState } from "@/components/states";
import StepPage from "../flow/StepPage.tsx";
import { usePublishInspector } from "../inspector/InspectorContext.tsx";
import type { ApiClient } from "../api/client.ts";
import { PROJECT_ID } from "../config.ts";
import SourceInspector, { type InitialTarget } from "./SourceInspector.tsx";

const ACTIVE = new Set(["queued", "running", "retry_wait"]);
const KNOWN_JOB_ERRORS = new Set(["unsupported_extractor"]);

interface Props {
  client: ApiClient;
  documentId: string;
  // A concrete version ID, or "latest" (the documents list does not carry the version ID).
  versionId: string;
  pollMs?: number;
  initialView?: string;
  initialTarget?: InitialTarget;
}

export default function VersionPage({
  client,
  documentId,
  versionId,
  pollMs = 1000,
  initialView,
  initialTarget,
}: Props) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const [jobId, setJobId] = useState<string | null>(null);
  const [inspectId, setInspectId] = useState<string | null>(initialView ?? null);
  // A new deep link (e.g. a citation click) in the same version switches the inspector.
  const [seenView, setSeenView] = useState(initialView);
  if (seenView !== initialView) {
    setSeenView(initialView);
    if (initialView !== undefined) setInspectId(initialView);
  }
  const target = inspectId === initialView ? initialTarget : undefined;
  // Keying on the target remounts the inspector, so a manual highlight never hides a newer link.
  const targetKey = target
    ? `${target.blockId}:${String(target.start ?? "")}:${String(target.end ?? "")}`
    : "";

  const versions = useQuery({
    queryKey: ["versions", PROJECT_ID, documentId],
    queryFn: async () => {
      const { data, error } = await client.GET(
        "/api/v1/projects/{project_id}/documents/{document_id}/versions",
        { params: { path: { project_id: PROJECT_ID, document_id: documentId } } },
      );
      if (error || !data) {
        throw new Error("versions_request_failed");
      }
      return data;
    },
  });

  const all = versions.data ?? [];
  const selected =
    versionId === "latest"
      ? all.reduce<(typeof all)[number] | undefined>(
          (best, v) => (!best || v.version_number > best.version_number ? v : best),
          undefined,
        )
      : all.find((v) => v.version_id === versionId);
  const selectedId = selected?.version_id;

  const views = useQuery({
    queryKey: ["views", PROJECT_ID, selectedId],
    enabled: selectedId !== undefined,
    queryFn: async () => {
      const { data, error } = await client.GET(
        "/api/v1/projects/{project_id}/versions/{version_id}/views",
        { params: { path: { project_id: PROJECT_ID, version_id: selectedId ?? "" } } },
      );
      if (error || !data) {
        throw new Error("views_request_failed");
      }
      return data;
    },
  });

  const extract = useMutation({
    mutationFn: async () => {
      const { data, error } = await client.POST(
        "/api/v1/projects/{project_id}/documents/{document_id}/versions/{version_id}/extractions",
        {
          params: {
            path: { project_id: PROJECT_ID, document_id: documentId, version_id: selectedId ?? "" },
          },
        },
      );
      if (error || !data) {
        throw new Error("extraction_request_failed");
      }
      return data;
    },
    onSuccess: (accepted) => {
      setJobId(accepted.job_id);
    },
  });

  const job = useQuery({
    queryKey: ["job", PROJECT_ID, jobId],
    enabled: jobId !== null,
    queryFn: async () => {
      const { data, error } = await client.GET("/api/v1/projects/{project_id}/jobs/{job_id}", {
        params: { path: { project_id: PROJECT_ID, job_id: jobId ?? "" } },
      });
      if (error || !data) {
        throw new Error("job_request_failed");
      }
      return data;
    },
    refetchInterval: (query) => {
      if (query.state.status === "error") {
        return false;
      }
      const status = query.state.data?.status;
      return status === undefined || ACTIVE.has(status) ? pollMs : false;
    },
  });

  const jobStatus = job.data?.status;
  useEffect(() => {
    if (jobStatus === "succeeded") {
      void queryClient.invalidateQueries({ queryKey: ["views", PROJECT_ID] });
    }
  }, [jobStatus, queryClient]);

  const errorCode = job.data?.error_code ?? null;
  const failedKey =
    errorCode !== null && KNOWN_JOB_ERRORS.has(errorCode)
      ? `job.error.${errorCode}`
      : "job.error.generic";

  const inspected = inspectId === null ? undefined : views.data?.find((v) => v.id === inspectId);
  usePublishInspector("extract", {
    modelUse: "none",
    ...(inspected
      ? {
          settings: {
            extractor: inspected.extractor,
            extractor_version: inspected.extractor_version,
            profile_id: inspected.profile_id,
          },
          raw: inspected,
        }
      : {}),
  });

  const jobActive = jobStatus !== undefined && ACTIVE.has(jobStatus);
  const working = extract.isPending || jobActive;
  return (
    <StepPage topic="extract" title={selected?.original_filename ?? t("version.title")}>
      <div className="flex flex-col gap-4">
        <p>
          <Link to="/documents" className="text-sm underline-offset-4 hover:underline">
            {t("version.back")}
          </Link>
        </p>
        {versions.isPending && <LoadingState />}
        {versions.isError && <ErrorState title={t("error.load")} code="versions_request_failed" />}
        {versions.isSuccess && !selected && (
          <Alert variant="destructive">
            <AlertTitle>{t("version.notfound")}</AlertTitle>
            <AlertDescription>{t("version.notfound.next")}</AlertDescription>
          </Alert>
        )}
        {all.length > 0 && (
          <ul aria-label={t("version.list.label")} className="flex flex-wrap gap-2">
            {all.map((v) => (
              <li key={v.version_id}>
                <Link
                  to="/documents/$documentId/versions/$versionId"
                  params={{ documentId, versionId: v.version_id }}
                  aria-current={v.version_id === selectedId ? "page" : undefined}
                  className="inline-flex items-center rounded-md border px-2 py-1 text-sm aria-[current=page]:bg-primary aria-[current=page]:text-primary-foreground"
                >
                  {t("version.number", { n: v.version_number })}
                </Link>
              </li>
            ))}
          </ul>
        )}
        <div className="flex flex-wrap items-center gap-2">
          {selected && (
            <Button
              type="button"
              disabled={working}
              onClick={() => {
                extract.mutate();
              }}
            >
              {working && <Loader2Icon aria-hidden="true" className="animate-spin" />}
              {t("version.extract")}
            </Button>
          )}
          {jobStatus !== undefined && (
            <Badge role="status" variant={jobStatus === "failed" ? "destructive" : "secondary"}>
              {t("job.status", { status: t(`job.state.${jobStatus}`) })}
            </Badge>
          )}
        </div>
        {extract.isError && (
          <Alert variant="destructive">
            <AlertTitle>{t("error.extract")}</AlertTitle>
          </Alert>
        )}
        {job.isError && <ErrorState title={t("error.load")} code="job_request_failed" />}
        {jobStatus === "failed" && (
          <Alert variant="destructive">
            <AlertTitle>{t(failedKey)}</AlertTitle>
          </Alert>
        )}
        <section className="flex flex-col gap-2">
          <h2 className="text-base font-semibold">{t("views.title")}</h2>
          <div>
            {views.isSuccess && views.data.length === 0 && (
              <p className="text-sm text-muted-foreground">{t("views.empty")}</p>
            )}
            {views.data && views.data.length > 0 && (
              <ul aria-label={t("views.list.label")} className="flex flex-col gap-2">
                {views.data.map((view) => (
                  <li key={view.id} className="flex flex-wrap items-center gap-2 text-sm">
                    <span>
                      {t("views.item", {
                        extractor: view.extractor,
                        version: view.extractor_version,
                        blocks: view.block_count,
                        chars: view.char_count,
                      })}
                    </span>
                    <Button
                      type="button"
                      size="sm"
                      variant="outline"
                      aria-pressed={inspectId === view.id}
                      onClick={() => {
                        setInspectId(view.id);
                      }}
                    >
                      {t("inspector.select")}
                    </Button>
                  </li>
                ))}
              </ul>
            )}
          </div>
        </section>
        {inspectId !== null && (
          <SourceInspector
            key={`${inspectId}|${targetKey}`}
            client={client}
            viewId={inspectId}
            initialTarget={target}
          />
        )}
      </div>
    </StepPage>
  );
}
