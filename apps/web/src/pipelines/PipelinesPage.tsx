import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import type { ApiClient } from "../api/client.ts";
import type { components } from "../api/schema";
import { PROJECT_ID } from "../config.ts";
import PipelineBuilder from "./PipelineBuilder.tsx";
import { emptySpec, type PipelineIssue, type RetrievalPipelineSpec } from "./techniques.ts";
import "./pipelines.css";

type PipelineView = components["schemas"]["PipelineView"];

const KNOWN_ERRORS = ["name_taken", "revision_conflict", "pipeline_too_large", "validation_error"];

class ApiFailure extends Error {
  constructor(readonly code: string) {
    super(code);
  }
}

function errorCode(error: unknown, status: number): string {
  if (typeof error === "object" && error !== null && "error" in error) {
    const inner = (error as { error: unknown }).error;
    if (typeof inner === "object" && inner !== null && "code" in inner) {
      const code = (inner as { code: unknown }).code;
      if (typeof code === "string" && KNOWN_ERRORS.includes(code)) return code;
    }
  }
  return status === 422 ? "validation_error" : "generic";
}

type Status = { kind: "valid" } | { kind: "saved" } | null;

function Editor({
  client,
  initial,
  notice,
  onOpen,
  onCreated,
  onReload,
}: {
  client: ApiClient;
  initial: PipelineView | null;
  notice: boolean;
  onCreated: (view: PipelineView) => void;
  onOpen: (id: string | undefined) => void;
  onReload: () => void;
}) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const [current, setCurrent] = useState<PipelineView | null>(initial);
  const [name, setName] = useState(initial?.name ?? "");
  const [description, setDescription] = useState(initial?.description ?? "");
  const [spec, setSpec] = useState<RetrievalPipelineSpec>(initial?.spec ?? emptySpec());
  const [invalidJson, setInvalidJson] = useState(false);
  const [issues, setIssues] = useState<PipelineIssue[]>([]);
  const [status, setStatus] = useState<Status>(notice ? { kind: "saved" } : null);
  const [errorKey, setErrorKey] = useState<string | null>(null);
  const [confirming, setConfirming] = useState(false);

  function clearResult() {
    setStatus(null);
    setErrorKey(null);
    setIssues([]);
  }

  const validate = useMutation({
    mutationFn: async (body: RetrievalPipelineSpec) => {
      const { data, error, response } = await client.POST(
        "/api/v1/projects/{project_id}/pipelines:validate",
        { params: { path: { project_id: PROJECT_ID } }, body },
      );
      if (error || !data) throw new ApiFailure(errorCode(error, response.status));
      return data;
    },
    onSuccess: (data) => {
      setErrorKey(null);
      setIssues(data.issues);
      setStatus(data.valid ? { kind: "valid" } : null);
    },
    onError: (err) => {
      setStatus(null);
      setErrorKey(err instanceof ApiFailure ? err.code : "generic");
    },
  });

  const save = useMutation({
    mutationFn: async (body: {
      name: string;
      description: string;
      spec: RetrievalPipelineSpec;
    }) => {
      if (current) {
        const { data, error, response } = await client.PUT(
          "/api/v1/projects/{project_id}/pipelines/{pipeline_id}",
          {
            params: { path: { project_id: PROJECT_ID, pipeline_id: current.id } },
            body: { ...body, expected_revision: current.revision },
          },
        );
        if (error || !data) throw new ApiFailure(errorCode(error, response.status));
        return data;
      }
      const { data, error, response } = await client.POST(
        "/api/v1/projects/{project_id}/pipelines",
        { params: { path: { project_id: PROJECT_ID } }, body },
      );
      if (error || !data) throw new ApiFailure(errorCode(error, response.status));
      return data;
    },
    onSuccess: (data) => {
      const created = current === null;
      setCurrent(data);
      setErrorKey(null);
      setStatus({ kind: "saved" });
      void queryClient.invalidateQueries({ queryKey: ["pipelines", PROJECT_ID] });
      if (created) onCreated(data);
    },
    onError: (err) => {
      setStatus(null);
      setErrorKey(err instanceof ApiFailure ? err.code : "generic");
    },
  });

  const remove = useMutation({
    mutationFn: async (id: string) => {
      const { error, response } = await client.DELETE(
        "/api/v1/projects/{project_id}/pipelines/{pipeline_id}",
        { params: { path: { project_id: PROJECT_ID, pipeline_id: id } } },
      );
      if (error || !response.ok) throw new ApiFailure(errorCode(error, response.status));
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["pipelines", PROJECT_ID] });
      onOpen(undefined);
    },
    onError: (err) => {
      setConfirming(false);
      setErrorKey(err instanceof ApiFailure ? err.code : "generic");
    },
  });

  const busy = validate.isPending || save.isPending || remove.isPending;
  const incomplete = spec.index_version_id === "";
  const canSend = !invalidJson && !incomplete && !busy;

  return (
    <div>
      <h3>{current ? t("pipelines.editing", { name: current.name }) : t("pipelines.new")}</h3>
      {current && (
        <p>
          {t("pipelines.meta", {
            revision: current.revision,
            created: current.created_by,
            updated: current.updated_by,
          })}
        </p>
      )}
      <label>
        {t("pipelines.field.name")}
        <input
          type="text"
          value={name}
          onChange={(event) => {
            setName(event.target.value);
            clearResult();
          }}
        />
      </label>{" "}
      <label>
        {t("pipelines.field.description")}
        <input
          type="text"
          value={description}
          onChange={(event) => {
            setDescription(event.target.value);
            clearResult();
          }}
        />
      </label>
      <PipelineBuilder
        client={client}
        value={spec}
        onChange={(next) => {
          setSpec(next);
          clearResult();
        }}
        onInvalidChange={setInvalidJson}
        issues={issues}
      />
      {invalidJson && <p role="alert">{t("pipelines.blocked")}</p>}
      <p>
        <button
          type="button"
          disabled={!canSend}
          onClick={() => {
            validate.mutate(spec);
          }}
        >
          {validate.isPending ? t("pipelines.validating") : t("pipelines.validate")}
        </button>{" "}
        <button
          type="button"
          disabled={!canSend || name.trim() === ""}
          onClick={() => {
            save.mutate({ name: name.trim(), description, spec });
          }}
        >
          {save.isPending ? t("pipelines.saving") : t("pipelines.save")}
        </button>{" "}
        {current && !confirming && (
          <button
            type="button"
            disabled={busy}
            onClick={() => {
              setConfirming(true);
            }}
          >
            {t("pipelines.delete")}
          </button>
        )}
        {current && confirming && (
          <>
            <button
              type="button"
              disabled={busy}
              onClick={() => {
                remove.mutate(current.id);
              }}
            >
              {t("pipelines.delete.confirm")}
            </button>{" "}
            <button
              type="button"
              onClick={() => {
                setConfirming(false);
              }}
            >
              {t("pipelines.delete.cancel")}
            </button>
          </>
        )}
      </p>
      {status?.kind === "valid" && <p role="status">{t("pipelines.valid")}</p>}
      {status?.kind === "saved" && <p role="status">{t("pipelines.saved")}</p>}
      {errorKey !== null && (
        <p role="alert">
          {t(`pipelines.err.${errorKey}`)}{" "}
          {errorKey === "revision_conflict" && (
            <button type="button" onClick={onReload}>
              {t("pipelines.reload")}
            </button>
          )}
        </p>
      )}
    </div>
  );
}

export default function PipelinesPage({
  client,
  pipelineId,
  onOpen,
}: {
  client: ApiClient;
  pipelineId?: string | undefined;
  onOpen: (id: string | undefined) => void;
}) {
  const { t } = useTranslation();
  const [nonce, setNonce] = useState(0);
  // A pipeline just created here: shown at once and carries the "saved" notice across the URL change.
  const [created, setCreated] = useState<PipelineView | null>(null);
  // Drop the seed as soon as the URL leaves its id (browser back/forward included), so a later
  // return to that id loads the latest revision instead of the stale seeded one. Only a move
  // away from the seed's id clears it: the render before the URL first reaches the new id keeps it.
  const [lastPipelineId, setLastPipelineId] = useState(pipelineId);
  if (lastPipelineId !== pipelineId) {
    setLastPipelineId(pipelineId);
    if (created !== null && lastPipelineId === created.id) {
      setCreated(null);
    }
  }

  const list = useQuery({
    queryKey: ["pipelines", PROJECT_ID],
    queryFn: async () => {
      const { data, error } = await client.GET("/api/v1/projects/{project_id}/pipelines", {
        params: { path: { project_id: PROJECT_ID }, query: { offset: 0, limit: 100 } },
      });
      if (error || !data) throw new Error("pipelines_request_failed");
      return data;
    },
  });

  const detail = useQuery({
    queryKey: ["pipeline", PROJECT_ID, pipelineId, nonce],
    enabled: pipelineId !== undefined && created?.id !== pipelineId,
    gcTime: 0,
    queryFn: async () => {
      const { data, error } = await client.GET(
        "/api/v1/projects/{project_id}/pipelines/{pipeline_id}",
        { params: { path: { project_id: PROJECT_ID, pipeline_id: pipelineId ?? "" } } },
      );
      if (error || !data) throw new Error("pipeline_request_failed");
      return data;
    },
  });

  const [openId, setOpenId] = useState("");

  function onCreatedView(view: PipelineView) {
    setCreated(view);
    onOpen(view.id);
  }

  function open(id: string | undefined) {
    setCreated(null);
    onOpen(id);
  }

  function reload() {
    setCreated(null);
    setNonce(nonce + 1);
  }

  let editor;
  if (pipelineId === undefined) {
    editor = (
      <Editor
        key={`new-${String(nonce)}`}
        client={client}
        initial={null}
        notice={false}
        onOpen={open}
        onCreated={onCreatedView}
        onReload={reload}
      />
    );
  } else if (created !== null && created.id === pipelineId) {
    editor = (
      <Editor
        key={`${created.id}-${String(nonce)}`}
        client={client}
        initial={created}
        notice
        onOpen={open}
        onCreated={onCreatedView}
        onReload={reload}
      />
    );
  } else if (detail.isError) {
    editor = <p role="alert">{t("pipelines.error.load")}</p>;
  } else if (detail.data) {
    editor = (
      <Editor
        key={`${detail.data.id}-${String(nonce)}`}
        client={client}
        initial={detail.data}
        notice={false}
        onOpen={open}
        onCreated={onCreatedView}
        onReload={reload}
      />
    );
  } else {
    editor = <p>{t("pipelines.loading")}</p>;
  }

  return (
    <section>
      <h2>{t("pipelines.title")}</h2>
      <p>{t("pipelines.intro")}</p>
      <h3>{t("pipelines.list.title")}</h3>
      {list.isError && <p role="alert">{t("pipelines.error.load")}</p>}
      {list.isSuccess && list.data.length === 0 && <p>{t("pipelines.list.empty")}</p>}
      {list.isSuccess && list.data.length > 0 && (
        <table>
          <caption>{t("pipelines.list.title")}</caption>
          <thead>
            <tr>
              <th scope="col">{t("pipelines.col.name")}</th>
              <th scope="col">{t("pipelines.col.revision")}</th>
              <th scope="col">{t("pipelines.col.updated")}</th>
              <th scope="col">{t("pipelines.col.by")}</th>
              <th scope="col">
                <span className="visually-hidden">{t("pipelines.col.open")}</span>
              </th>
            </tr>
          </thead>
          <tbody>
            {list.data.map((p) => (
              <tr key={p.id}>
                <td>{p.name}</td>
                <td>{p.revision}</td>
                <td>{p.updated_at}</td>
                <td>{p.updated_by}</td>
                <td>
                  <button
                    type="button"
                    onClick={() => {
                      open(p.id);
                    }}
                  >
                    {t("pipelines.open", { name: p.name })}
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <p>
        <button
          type="button"
          onClick={() => {
            setNonce(nonce + 1);
            open(undefined);
          }}
        >
          {t("pipelines.new")}
        </button>{" "}
        <label>
          {t("pipelines.openById")}
          <input
            type="text"
            value={openId}
            onChange={(event) => {
              setOpenId(event.target.value);
            }}
          />
        </label>{" "}
        <button
          type="button"
          disabled={openId.trim() === ""}
          onClick={() => {
            open(openId.trim());
          }}
        >
          {t("pipelines.openById.go")}
        </button>
      </p>
      {editor}
    </section>
  );
}
