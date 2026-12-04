import { useEffect, useState } from "react";
import { Link } from "@tanstack/react-router";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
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

  return (
    <section>
      <p>
        <Link to="/documents">{t("version.back")}</Link>
      </p>
      <h2>{selected?.original_filename ?? t("version.title")}</h2>
      {versions.isError && <p role="alert">{t("error.load")}</p>}
      {versions.isSuccess && !selected && <p role="alert">{t("version.notfound")}</p>}
      {all.length > 0 && (
        <ul aria-label={t("version.list.label")}>
          {all.map((v) => (
            <li key={v.version_id}>
              <Link
                to="/documents/$documentId/versions/$versionId"
                params={{ documentId, versionId: v.version_id }}
                aria-current={v.version_id === selectedId ? "page" : undefined}
              >
                {t("version.number", { n: v.version_number })}
              </Link>
            </li>
          ))}
        </ul>
      )}
      {selected && (
        <button
          type="button"
          disabled={extract.isPending || (jobStatus !== undefined && ACTIVE.has(jobStatus))}
          onClick={() => {
            extract.mutate();
          }}
        >
          {t("version.extract")}
        </button>
      )}
      {extract.isError && <p role="alert">{t("error.extract")}</p>}
      {job.isError && <p role="alert">{t("error.load")}</p>}
      {jobStatus !== undefined && (
        <p role="status">{t("job.status", { status: t(`job.state.${jobStatus}`) })}</p>
      )}
      {jobStatus === "failed" && <p role="alert">{t(failedKey)}</p>}
      <h3>{t("views.title")}</h3>
      {views.isSuccess && views.data.length === 0 && <p>{t("views.empty")}</p>}
      {views.data && views.data.length > 0 && (
        <ul aria-label={t("views.list.label")}>
          {views.data.map((view) => (
            <li key={view.id}>
              {t("views.item", {
                extractor: view.extractor,
                version: view.extractor_version,
                blocks: view.block_count,
                chars: view.char_count,
              })}{" "}
              <button
                type="button"
                aria-pressed={inspectId === view.id}
                onClick={() => {
                  setInspectId(view.id);
                }}
              >
                {t("inspector.select")}
              </button>
            </li>
          ))}
        </ul>
      )}
      {inspectId !== null && (
        <SourceInspector
          key={`${inspectId}|${targetKey}`}
          client={client}
          viewId={inspectId}
          initialTarget={target}
        />
      )}
    </section>
  );
}
