import { useState, type FormEvent } from "react";
import { Link } from "@tanstack/react-router";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import type { ApiClient } from "../api/client.ts";
import { PROJECT_ID } from "../config.ts";

const PAGE_SIZE = 20;

export default function DocumentsPage({ client }: { client: ApiClient }) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const [offset, setOffset] = useState(0);
  const [file, setFile] = useState<File | null>(null);

  const list = useQuery({
    queryKey: ["documents", PROJECT_ID, offset],
    queryFn: async () => {
      const { data, error } = await client.GET("/api/v1/projects/{project_id}/documents", {
        params: { path: { project_id: PROJECT_ID }, query: { offset, limit: PAGE_SIZE } },
      });
      if (error || !data) {
        throw new Error("documents_request_failed");
      }
      return data;
    },
  });

  const upload = useMutation({
    mutationFn: async (chosen: File) => {
      const form = new FormData();
      form.append("file", chosen);
      const { data, error } = await client.POST("/api/v1/projects/{project_id}/documents", {
        params: { path: { project_id: PROJECT_ID } },
        // `as never`: the generated types declare requestBody?: never for this multipart upload.
        // openapi-fetch passes a FormData body through without setting Content-Type, so the
        // browser adds the multipart boundary.
        body: form as never,
      });
      if (error || !data) {
        throw new Error("upload_failed");
      }
      return data;
    },
    onSuccess: async () => {
      setFile(null);
      await queryClient.invalidateQueries({ queryKey: ["documents", PROJECT_ID] });
    },
  });

  function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (file) {
      upload.mutate(file);
    }
  }

  const items = list.data?.items ?? [];
  return (
    <section>
      <h2>{t("documents.title")}</h2>
      <form onSubmit={onSubmit} aria-label={t("documents.upload.label")}>
        <label>
          {t("documents.upload.file")}
          <input
            type="file"
            name="file"
            onChange={(event) => {
              setFile(event.target.files?.[0] ?? null);
            }}
          />
        </label>
        <button type="submit" disabled={!file || upload.isPending}>
          {upload.isPending ? t("documents.upload.uploading") : t("documents.upload.submit")}
        </button>
      </form>
      {upload.isError && <p role="alert">{t("error.upload")}</p>}
      {upload.isSuccess && <p role="status">{t("documents.upload.success")}</p>}
      {list.isError && <p role="alert">{t("error.load")}</p>}
      {list.isSuccess && items.length === 0 && <p>{t("documents.empty")}</p>}
      {items.length > 0 && (
        <ul aria-label={t("documents.list.label")}>
          {items.map((doc) => (
            <li key={doc.document_id}>
              <Link
                to="/documents/$documentId/versions/$versionId"
                params={{ documentId: doc.document_id, versionId: "latest" }}
              >
                {doc.display_name}
              </Link>{" "}
              <span>{t("documents.latest", { n: doc.latest_version_number })}</span>
            </li>
          ))}
        </ul>
      )}
      <div>
        <button
          type="button"
          disabled={offset === 0}
          onClick={() => {
            setOffset(Math.max(0, offset - PAGE_SIZE));
          }}
        >
          {t("documents.page.prev")}
        </button>
        <button
          type="button"
          disabled={items.length < PAGE_SIZE}
          onClick={() => {
            setOffset(offset + PAGE_SIZE);
          }}
        >
          {t("documents.page.next")}
        </button>
      </div>
    </section>
  );
}
