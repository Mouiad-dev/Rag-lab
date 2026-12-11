import { useState, type FormEvent } from "react";
import { Link } from "@tanstack/react-router";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { EmptyState, ErrorState, LoadingState } from "@/components/states";
import type { ErrorKind } from "@/components/errorHints";
import StepPage from "../flow/StepPage.tsx";
import { usePublishInspector } from "../inspector/InspectorContext.tsx";
import type { ApiClient } from "../api/client.ts";
import { PROJECT_ID } from "../config.ts";

const PAGE_SIZE = 20;
const ACCEPT = ".txt,.md,.markdown,.html,.htm,.pdf";

class ListRequestError extends Error {
  kind: ErrorKind | null;
  constructor(kind: ErrorKind | null) {
    super("documents_request_failed");
    this.kind = kind;
  }
}

export default function DocumentsPage({ client }: { client: ApiClient }) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const [offset, setOffset] = useState(0);
  const [file, setFile] = useState<File | null>(null);

  const list = useQuery({
    queryKey: ["documents", PROJECT_ID, offset],
    queryFn: async () => {
      let res;
      try {
        res = await client.GET("/api/v1/projects/{project_id}/documents", {
          params: { path: { project_id: PROJECT_ID }, query: { offset, limit: PAGE_SIZE } },
        });
      } catch {
        throw new ListRequestError("network");
      }
      if (res.error || !res.data) {
        throw new ListRequestError(res.response.status);
      }
      return res.data;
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
    onSuccess: async (_data, chosen) => {
      toast.success(t("documents.upload.toast", { name: chosen.name }));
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
  usePublishInspector("upload", {
    modelUse: "none",
    ...(upload.data === undefined ? {} : { raw: upload.data }),
  });
  const listError = list.error instanceof ListRequestError ? list.error : null;
  return (
    <StepPage topic="upload" title={t("documents.title")}>
      <div className="flex flex-col gap-4">
        <Card>
          <CardHeader>
            <CardTitle>{t("documents.upload.label")}</CardTitle>
            <CardDescription>{t("documents.upload.hint")}</CardDescription>
          </CardHeader>
          <CardContent>
            <form
              onSubmit={onSubmit}
              aria-label={t("documents.upload.label")}
              className="flex flex-col gap-3"
            >
              <label className="flex cursor-pointer flex-col gap-2 rounded-lg border border-dashed p-4 text-sm focus-within:ring-3 focus-within:ring-ring/50">
                <span className="font-medium">{t("documents.upload.file")}</span>
                <input
                  type="file"
                  name="file"
                  accept={ACCEPT}
                  className="text-sm"
                  onChange={(event) => {
                    setFile(event.target.files?.[0] ?? null);
                  }}
                />
              </label>
              <div>
                <Button type="submit" disabled={!file || upload.isPending}>
                  {upload.isPending
                    ? t("documents.upload.uploading")
                    : t("documents.upload.submit")}
                </Button>
              </div>
            </form>
            {upload.isError && (
              <p role="alert" className="mt-3 text-sm text-destructive">
                {t("error.upload")}
              </p>
            )}
            {upload.isSuccess && (
              <p role="status" className="mt-3 text-sm">
                {t("documents.upload.success")}
              </p>
            )}
          </CardContent>
        </Card>
        {list.isPending && <LoadingState />}
        {list.isError && (
          <ErrorState
            title={t("error.load")}
            code={list.error.message}
            kind={listError?.kind ?? null}
          />
        )}
        {list.isSuccess && items.length === 0 && (
          <EmptyState title={t("documents.empty")} text={t("documents.empty.text")} />
        )}
        {items.length > 0 && (
          <table aria-label={t("documents.list.label")} className="w-full text-start text-sm">
            <thead>
              <tr className="border-b text-muted-foreground">
                <th scope="col" className="py-2 text-start font-medium">
                  {t("documents.col.name")}
                </th>
                <th scope="col" className="py-2 text-start font-medium">
                  {t("documents.col.version")}
                </th>
              </tr>
            </thead>
            <tbody>
              {items.map((doc) => (
                <tr key={doc.document_id} className="border-b">
                  <td className="py-2">
                    <Link
                      to="/documents/$documentId/versions/$versionId"
                      params={{ documentId: doc.document_id, versionId: "latest" }}
                      className="font-medium underline-offset-4 hover:underline"
                    >
                      {doc.display_name}
                    </Link>
                  </td>
                  <td className="py-2">
                    {t("documents.latest", { n: doc.latest_version_number })}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
        <div className="flex gap-2">
          <Button
            type="button"
            variant="outline"
            disabled={offset === 0}
            onClick={() => {
              setOffset(Math.max(0, offset - PAGE_SIZE));
            }}
          >
            {t("documents.page.prev")}
          </Button>
          <Button
            type="button"
            variant="outline"
            disabled={items.length < PAGE_SIZE}
            onClick={() => {
              setOffset(offset + PAGE_SIZE);
            }}
          >
            {t("documents.page.next")}
          </Button>
        </div>
      </div>
    </StepPage>
  );
}
