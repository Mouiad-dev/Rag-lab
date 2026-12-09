import type { ReactNode } from "react";
import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { AlertCircleIcon, CheckCircle2Icon, InfoIcon } from "lucide-react";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { EmptyState, LoadingState } from "@/components/states";
import type { ApiClient } from "../api/client.ts";
import type { components } from "../api/schema";
import { PROJECT_ID } from "../config.ts";
import StepPage from "../flow/StepPage.tsx";
import { useUiPrefs } from "../prefs/UiPrefs.tsx";

type Capabilities = components["schemas"]["Capabilities"];
type KeyStatus = components["schemas"]["EndpointView"]["key_status"];

const PROVIDERS_FILE_ENV = "RAG_FOUNDRY_PROVIDERS_CONFIG_PATH";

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

const TH = "px-2 py-1.5 text-start font-medium";
const TD = "px-2 py-1.5 align-top";

/** Status as text only. The API never sends a key value and this page never asks for one. */
function KeyStatusText({ status }: { status: KeyStatus }) {
  const { t } = useTranslation();
  return (
    <span className={status === "missing" ? "font-medium text-destructive" : ""}>
      <span aria-hidden="true">{KEY_ICON[status]}</span> {t(`settings.key.${status}`)}
    </span>
  );
}

/** The badge wording comes from the `local` flag the API returns, nothing else. */
function CostBadge({ local }: { local: boolean }) {
  const { t } = useTranslation();
  return local ? (
    <Badge variant="secondary">{t("inspector.model.local")}</Badge>
  ) : (
    <Badge variant="outline">{t("inspector.model.remote")}</Badge>
  );
}

function UsedBy({ ids }: { ids: readonly string[] }) {
  const { t, i18n } = useTranslation();
  if (ids.length === 0) return <span className="text-muted-foreground">{t("settings.none")}</span>;
  return (
    <ul className="flex flex-wrap gap-1">
      {ids.map((id) => (
        <li key={id}>
          <Badge variant="outline">
            {i18n.exists(`settings.usedBy.${id}`) ? t(`settings.usedBy.${id}`) : id}
          </Badge>
        </li>
      ))}
    </ul>
  );
}

function CapabilityList({ capabilities }: { capabilities: Capabilities }) {
  const { t } = useTranslation();
  return (
    <details className="text-sm">
      <summary className="cursor-pointer text-muted-foreground">
        {t("settings.col.capabilities")}
      </summary>
      <ul className="mt-1 list-disc ps-5">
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
    </details>
  );
}

function SettingsCard({
  title,
  description,
  children,
}: {
  title: string;
  description?: string;
  children: ReactNode;
}) {
  return (
    <Card>
      <CardHeader>
        <CardTitle>
          <h2 className="text-lg font-semibold">{title}</h2>
        </CardTitle>
        {description !== undefined && <CardDescription>{description}</CardDescription>}
      </CardHeader>
      <CardContent className="flex flex-col gap-3">{children}</CardContent>
    </Card>
  );
}

function Table({
  caption,
  head,
  children,
}: {
  caption: string;
  head: ReactNode;
  children: ReactNode;
}) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-sm">
        <caption className="sr-only">{caption}</caption>
        <thead>
          <tr className="border-b text-muted-foreground">{head}</tr>
        </thead>
        <tbody className="[&>tr]:border-b [&>tr:last-child]:border-b-0">{children}</tbody>
      </table>
    </div>
  );
}

export default function SettingsPage({ client }: { client: ApiClient }) {
  const { t } = useTranslation();
  const { mode } = useUiPrefs();
  const expert = mode === "expert";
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
    <StepPage topic="settings">
      <div className="flex flex-col gap-4">
        <div className="flex max-w-prose flex-col gap-1 text-sm text-muted-foreground">
          <p>{t("settings.keys.note")}</p>
          <p>{t("settings.scope.api_process")}</p>
        </div>
        {query.isPending && <LoadingState label={t("settings.loading")} />}
        {query.isError && (
          <Alert variant="destructive">
            <AlertCircleIcon aria-hidden="true" />
            <AlertDescription>{t("error.load")}</AlertDescription>
          </Alert>
        )}
        {data && file && (
          <>
            <SettingsCard
              title={t("settings.models.title")}
              description={t("settings.models.hint")}
            >
              {data.api_models.length === 0 ? (
                <EmptyState
                  title={t("settings.models.empty")}
                  text={t("settings.models.empty.text")}
                />
              ) : (
                <Table
                  caption={t("settings.models.caption")}
                  head={
                    <>
                      <th scope="col" className={TH}>
                        {t("settings.col.id")}
                      </th>
                      <th scope="col" className={TH}>
                        {t("settings.col.provider")}
                      </th>
                      <th scope="col" className={TH}>
                        {t("settings.col.model")}
                      </th>
                      <th scope="col" className={TH}>
                        {t("settings.col.cost")}
                      </th>
                      <th scope="col" className={TH}>
                        {t("settings.col.used_by")}
                      </th>
                      <th scope="col" className={TH}>
                        {t("settings.col.details")}
                      </th>
                    </>
                  }
                >
                  {data.api_models.map((m) => (
                    <tr key={m.id}>
                      <th scope="row" className={`${TD} text-start font-medium`}>
                        {m.id}
                        <span className="block text-xs font-normal text-muted-foreground">
                          {m.kind}
                        </span>
                      </th>
                      <td className={TD}>{m.provider}</td>
                      <td className={TD}>{m.model}</td>
                      <td className={TD}>
                        <div className="flex flex-col items-start gap-1">
                          <CostBadge local={m.local} />
                          {m.available === false && (
                            <span className="text-xs text-muted-foreground">
                              {t("settings.model.unavailable")}
                            </span>
                          )}
                        </div>
                      </td>
                      <td className={TD}>
                        <UsedBy ids={m.used_by} />
                      </td>
                      <td className={TD}>
                        <CapabilityList capabilities={m.capabilities} />
                        <p className="mt-1 text-xs text-muted-foreground">
                          {t("settings.col.origin")}: {m.origin ?? t("settings.none")}
                        </p>
                      </td>
                    </tr>
                  ))}
                </Table>
              )}
            </SettingsCard>

            <SettingsCard title={t("settings.file.title")} description={t("settings.file.hint")}>
              {file.status === "loaded" && (
                <Alert role="status">
                  <CheckCircle2Icon
                    aria-hidden="true"
                    className="text-emerald-600 dark:text-emerald-400"
                  />
                  <AlertTitle>{t("settings.file.status.loaded")}</AlertTitle>
                </Alert>
              )}
              {file.status === "unset" && (
                <Alert role="status">
                  <InfoIcon aria-hidden="true" />
                  <AlertTitle>{t("settings.file.status.unset")}</AlertTitle>
                  <AlertDescription>
                    <p>
                      {t("settings.file.unset.next")} <code>{PROVIDERS_FILE_ENV}</code>
                    </p>
                  </AlertDescription>
                </Alert>
              )}
              {file.status === "invalid" && (
                <Alert variant="destructive">
                  <AlertCircleIcon aria-hidden="true" />
                  <AlertTitle>{t("settings.file.status.invalid")}</AlertTitle>
                  <AlertDescription>
                    <p>
                      {t("settings.file.invalid.next")} <code>{PROVIDERS_FILE_ENV}</code>
                    </p>
                  </AlertDescription>
                </Alert>
              )}
              {file.note !== "" && <p className="text-sm">{file.note}</p>}
              <div className="flex flex-wrap items-center gap-2 text-sm">
                <span className="text-muted-foreground">{t("settings.col.used_by")}</span>
                <UsedBy ids={file.used_by} />
              </div>
            </SettingsCard>

            {file.status === "loaded" && (
              <>
                <SettingsCard
                  title={t("settings.endpoints.title")}
                  description={t("settings.endpoints.hint")}
                >
                  {file.endpoints.length === 0 ? (
                    <EmptyState
                      title={t("settings.endpoints.empty")}
                      text={t("settings.endpoints.empty.text")}
                    />
                  ) : (
                    <Table
                      caption={t("settings.endpoints.caption")}
                      head={
                        <>
                          <th scope="col" className={TH}>
                            {t("settings.col.id")}
                          </th>
                          <th scope="col" className={TH}>
                            {t("settings.col.adapter")}
                          </th>
                          <th scope="col" className={TH}>
                            {t("settings.col.cost")}
                          </th>
                          <th scope="col" className={TH}>
                            {t("settings.col.origin")}
                          </th>
                          {expert && (
                            <th scope="col" className={TH}>
                              {t("settings.col.api_key_env")}
                            </th>
                          )}
                          <th scope="col" className={TH}>
                            {t("settings.col.key_status")}
                          </th>
                        </>
                      }
                    >
                      {file.endpoints.map((e) => (
                        <tr key={e.id}>
                          <th scope="row" className={`${TD} text-start font-medium`}>
                            {e.id}
                          </th>
                          <td className={TD}>{e.adapter}</td>
                          <td className={TD}>
                            <CostBadge local={e.local} />
                          </td>
                          <td className={TD}>{e.origin ?? t("settings.none")}</td>
                          {expert && (
                            <td className={`${TD} font-mono text-xs`}>
                              {e.api_key_env ?? t("settings.none")}
                            </td>
                          )}
                          <td className={TD}>
                            <KeyStatusText status={e.key_status} />
                            {e.key_status === "missing" && (
                              <p className="mt-1 max-w-56 text-xs text-muted-foreground">
                                {t("settings.key.missing.next")}
                              </p>
                            )}
                          </td>
                        </tr>
                      ))}
                    </Table>
                  )}
                </SettingsCard>

                <SettingsCard
                  title={t("settings.profiles.title")}
                  description={t("settings.profiles.hint")}
                >
                  {file.profiles.length === 0 ? (
                    <EmptyState
                      title={t("settings.profiles.empty")}
                      text={t("settings.profiles.empty.text")}
                    />
                  ) : (
                    <Table
                      caption={t("settings.profiles.caption")}
                      head={
                        <>
                          <th scope="col" className={TH}>
                            {t("settings.col.id")}
                          </th>
                          <th scope="col" className={TH}>
                            {t("settings.col.kind")}
                          </th>
                          <th scope="col" className={TH}>
                            {t("settings.col.provider")}
                          </th>
                          <th scope="col" className={TH}>
                            {t("settings.col.model")}
                          </th>
                          <th scope="col" className={TH}>
                            {t("settings.col.details")}
                          </th>
                        </>
                      }
                    >
                      {file.profiles.map((p) => (
                        <tr key={p.id}>
                          <th scope="row" className={`${TD} text-start font-medium`}>
                            {p.id}
                          </th>
                          <td className={TD}>{p.kind}</td>
                          <td className={TD}>{p.provider}</td>
                          <td className={TD}>{p.model}</td>
                          <td className={TD}>
                            <CapabilityList capabilities={p.capabilities} />
                          </td>
                        </tr>
                      ))}
                    </Table>
                  )}
                </SettingsCard>

                <SettingsCard
                  title={t("settings.stages.title")}
                  description={t("settings.stages.hint")}
                >
                  {Object.keys(file.stages).length === 0 ? (
                    <EmptyState
                      title={t("settings.stages.empty")}
                      text={t("settings.stages.empty.text")}
                    />
                  ) : (
                    <Table
                      caption={t("settings.stages.caption")}
                      head={
                        <>
                          <th scope="col" className={TH}>
                            {t("settings.col.stage")}
                          </th>
                          <th scope="col" className={TH}>
                            {t("settings.col.profile")}
                          </th>
                        </>
                      }
                    >
                      {Object.entries(file.stages).map(([stage, profile]) => (
                        <tr key={stage}>
                          <th scope="row" className={`${TD} text-start font-medium`}>
                            {stage}
                          </th>
                          <td className={TD}>{profile}</td>
                        </tr>
                      ))}
                    </Table>
                  )}
                </SettingsCard>
              </>
            )}
          </>
        )}
      </div>
    </StepPage>
  );
}
