import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import type { ApiClient } from "../api/client.ts";
import type { components } from "../api/schema";
import { PROJECT_ID } from "../config.ts";

type Capabilities = components["schemas"]["Capabilities"];
type KeyStatus = components["schemas"]["EndpointView"]["key_status"];

const CAPABILITY_KEYS = [
  "context_window",
  "embedding_dim",
  "max_output_tokens",
  "multivector",
  "prompt_cache_control",
  "raw_logprobs",
  "streaming",
  "structured_output",
  "token_embeddings",
  "tool_calling",
  "vision",
] as const satisfies readonly (keyof Capabilities)[];

const KEY_ICON: Record<KeyStatus, string> = {
  present: String.fromCharCode(0x2713),
  missing: String.fromCharCode(0x2717),
  not_required: String.fromCharCode(0x2013),
};

function KeyBadge({ status }: { status: KeyStatus }) {
  const { t } = useTranslation();
  return (
    <span className="key-badge">
      <span aria-hidden="true">{KEY_ICON[status]}</span> {t(`settings.key.${status}`)}
    </span>
  );
}

function CapabilityList({ capabilities }: { capabilities: Capabilities }) {
  const { t } = useTranslation();
  return (
    <ul>
      <li>
        {t("settings.cap.local")}: {capabilities.local ? t("settings.yes") : t("settings.no")}
      </li>
      {CAPABILITY_KEYS.map((key) => {
        const value = capabilities[key];
        const text =
          value === null || value === undefined
            ? t("settings.cap.undeclared")
            : typeof value === "boolean"
              ? value
                ? t("settings.yes")
                : t("settings.no")
              : String(value);
        return (
          <li key={key}>
            {t(`settings.cap.${key}`)}: {text}
          </li>
        );
      })}
    </ul>
  );
}

export default function SettingsPage({ client }: { client: ApiClient }) {
  const { t } = useTranslation();
  const query = useQuery({
    queryKey: ["settings-providers", PROJECT_ID],
    queryFn: async () => {
      const { data, error } = await client.GET("/api/v1/projects/{project_id}/settings/providers", {
        params: { path: { project_id: PROJECT_ID } },
      });
      if (error || !data) {
        throw new Error("settings_request_failed");
      }
      return data;
    },
  });

  const data = query.data;
  const file = data?.providers_file;
  return (
    <section>
      <h1>{t("settings.title")}</h1>
      <p>{t("settings.keys.note")}</p>
      {query.isPending && <p role="status">{t("settings.loading")}</p>}
      {query.isError && <p role="alert">{t("error.load")}</p>}
      {data && file && (
        <>
          <p>{t("settings.scope.api_process")}</p>
          <h3>{t("settings.models.title")}</h3>
          {data.api_models.length === 0 ? (
            <p>{t("settings.models.empty")}</p>
          ) : (
            <table>
              <caption>{t("settings.models.caption")}</caption>
              <thead>
                <tr>
                  <th scope="col">{t("settings.col.id")}</th>
                  <th scope="col">{t("settings.col.kind")}</th>
                  <th scope="col">{t("settings.col.provider")}</th>
                  <th scope="col">{t("settings.col.model")}</th>
                  <th scope="col">{t("settings.col.local")}</th>
                  <th scope="col">{t("settings.col.capabilities")}</th>
                  <th scope="col">{t("settings.col.origin")}</th>
                </tr>
              </thead>
              <tbody>
                {data.api_models.map((m) => (
                  <tr key={m.id}>
                    <th scope="row">{m.id}</th>
                    <td>{m.kind}</td>
                    <td>{m.provider}</td>
                    <td>{m.model}</td>
                    <td>{m.local ? t("settings.yes") : t("settings.no")}</td>
                    <td>
                      <CapabilityList capabilities={m.capabilities} />
                    </td>
                    <td>{m.origin ?? t("settings.none")}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}

          <h3>{t("settings.file.title")}</h3>
          <p>
            {t("settings.file.status")}: {t(`settings.file.status.${file.status}`)}
          </p>
          {file.note !== "" && <p>{file.note}</p>}
          {file.endpoints.length === 0 ? (
            <p>{t("settings.endpoints.empty")}</p>
          ) : (
            <table>
              <caption>{t("settings.endpoints.caption")}</caption>
              <thead>
                <tr>
                  <th scope="col">{t("settings.col.id")}</th>
                  <th scope="col">{t("settings.col.adapter")}</th>
                  <th scope="col">{t("settings.col.local")}</th>
                  <th scope="col">{t("settings.col.origin")}</th>
                  <th scope="col">{t("settings.col.api_key_env")}</th>
                  <th scope="col">{t("settings.col.key_status")}</th>
                </tr>
              </thead>
              <tbody>
                {file.endpoints.map((e) => (
                  <tr key={e.id}>
                    <th scope="row">{e.id}</th>
                    <td>{e.adapter}</td>
                    <td>{e.local ? t("settings.yes") : t("settings.no")}</td>
                    <td>{e.origin ?? t("settings.none")}</td>
                    <td>{e.api_key_env ?? t("settings.none")}</td>
                    <td>
                      <KeyBadge status={e.key_status} />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}

          {file.profiles.length > 0 && (
            <table>
              <caption>{t("settings.profiles.caption")}</caption>
              <thead>
                <tr>
                  <th scope="col">{t("settings.col.id")}</th>
                  <th scope="col">{t("settings.col.kind")}</th>
                  <th scope="col">{t("settings.col.provider")}</th>
                  <th scope="col">{t("settings.col.model")}</th>
                  <th scope="col">{t("settings.col.capabilities")}</th>
                </tr>
              </thead>
              <tbody>
                {file.profiles.map((p) => (
                  <tr key={p.id}>
                    <th scope="row">{p.id}</th>
                    <td>{p.kind}</td>
                    <td>{p.provider}</td>
                    <td>{p.model}</td>
                    <td>
                      <CapabilityList capabilities={p.capabilities} />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}

          {Object.keys(file.stages).length > 0 && (
            <table>
              <caption>{t("settings.stages.caption")}</caption>
              <thead>
                <tr>
                  <th scope="col">{t("settings.col.stage")}</th>
                  <th scope="col">{t("settings.col.profile")}</th>
                </tr>
              </thead>
              <tbody>
                {Object.entries(file.stages).map(([stage, profile]) => (
                  <tr key={stage}>
                    <th scope="row">{stage}</th>
                    <td>{profile}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </>
      )}
    </section>
  );
}
