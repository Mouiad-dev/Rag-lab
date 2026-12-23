import { useQuery } from "@tanstack/react-query";
import type { components } from "../api/schema";
import type { ApiClient } from "../api/client.ts";
import { PROJECT_ID } from "../config.ts";
import { UploadError } from "./uploadError.ts";

export type FileRow = components["schemas"]["FileRowView"];
export type VersionRow = components["schemas"]["VersionResponse"];

export const PAGE_SIZE = 20;

export interface Poll {
  /** Epoch ms until which to poll; 0 means a read was not started here. */
  until: number;
  ms: number;
}

export function useFiles(client: ApiClient, offset: number, poll: Poll) {
  return useQuery({
    queryKey: ["files", PROJECT_ID, offset],
    refetchInterval: (query) =>
      Date.now() < poll.until && query.state.data?.items.some((f) => f.status === "not_read")
        ? poll.ms
        : false,
    queryFn: async () => {
      const { data, error } = await client.GET("/api/v1/projects/{project_id}/files", {
        params: { path: { project_id: PROJECT_ID }, query: { offset, limit: PAGE_SIZE } },
      });
      if (error || !data) {
        throw new Error("files_request_failed");
      }
      return data;
    },
  });
}

export function useFileVersions(client: ApiClient, documentId: string) {
  return useQuery({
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
}

function errorCode(error: unknown): string | null {
  const code = (error as { error?: { code?: unknown } } | undefined)?.error?.code;
  return typeof code === "string" ? code : null;
}

const TYPE_BY_ENDING: Record<string, string> = {
  txt: "text/plain",
  md: "text/markdown",
  markdown: "text/markdown",
  html: "text/html",
  htm: "text/html",
  pdf: "application/pdf",
};

function formOf(file: File): FormData {
  // Some systems do not know a type for .md; without one the API would refuse a valid file.
  const type = file.type || TYPE_BY_ENDING[file.name.split(".").pop()?.toLowerCase() ?? ""];
  const form = new FormData();
  form.append("file", type === file.type || !type ? file : new File([file], file.name, { type }));
  return form;
}

export async function uploadFile(client: ApiClient, file: File): Promise<VersionRow> {
  const { data, error } = await client.POST("/api/v1/projects/{project_id}/documents", {
    params: { path: { project_id: PROJECT_ID } },
    // `as never`: the generated types declare requestBody?: never for this multipart upload.
    // openapi-fetch passes a FormData body through, so the browser adds the boundary.
    body: formOf(file) as never,
  });
  if (error || !data) {
    throw new UploadError(errorCode(error));
  }
  return data;
}

export async function uploadVersion(
  client: ApiClient,
  documentId: string,
  file: File,
): Promise<VersionRow> {
  const { data, error } = await client.POST(
    "/api/v1/projects/{project_id}/documents/{document_id}/versions",
    {
      params: { path: { project_id: PROJECT_ID, document_id: documentId } },
      body: formOf(file) as never,
    },
  );
  if (error || !data) {
    throw new UploadError(errorCode(error));
  }
  return data;
}

/** Queue the reading job of a version and return its state; asking twice gives the same job. */
export async function enqueueRead(
  client: ApiClient,
  documentId: string,
  versionId: string,
): Promise<{ jobId: string; failed: boolean }> {
  const { data, error } = await client.POST(
    "/api/v1/projects/{project_id}/documents/{document_id}/versions/{version_id}/extractions",
    {
      params: {
        path: { project_id: PROJECT_ID, document_id: documentId, version_id: versionId },
      },
    },
  );
  if (error || !data) {
    throw new Error("extraction_request_failed");
  }
  return {
    jobId: data.job_id,
    failed: data.status === "failed" || data.status === "cancelled",
  };
}

/** Short label key for a media type; null when the raw type should be shown. */
export function typeKey(mediaType: string): string | null {
  const base = (mediaType.split(";")[0] ?? "").trim().toLowerCase();
  switch (base) {
    case "application/pdf":
      return "files.type.pdf";
    case "text/plain":
      return "files.type.text";
    case "text/markdown":
      return "files.type.markdown";
    case "text/html":
      return "files.type.html";
    default:
      return null;
  }
}
