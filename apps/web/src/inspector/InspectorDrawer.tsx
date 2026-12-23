import { useQuery } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { ChevronDown, PanelRightClose, PanelRightOpen } from "lucide-react";
import { useId, useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/components/ui/collapsible";
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetTitle,
  SheetTrigger,
} from "@/components/ui/sheet";
import type { ApiClient } from "../api/client.ts";
import { PROJECT_ID } from "../config.ts";
import { findStep } from "../flow/steps.ts";
import { useUiPrefs } from "../prefs/UiPrefs.tsx";
import { formatCost, formatCount, formatLatency } from "./format.ts";
import { useInspector, type InspectorFacts, type InspectorModelUse } from "./InspectorContext.tsx";

export const INSPECTOR_KEY = "ragf.inspector";

function readOpen(): boolean {
  try {
    return window.localStorage.getItem(INSPECTOR_KEY) !== "closed";
  } catch {
    return true;
  }
}

function writeOpen(open: boolean) {
  try {
    window.localStorage.setItem(INSPECTOR_KEY, open ? "open" : "closed");
  } catch {
    // Storage may be unavailable; the toggle still works for this page view.
  }
}

function topicKey(topic: string): string {
  return findStep(topic) ? `flow.step.${topic}` : `flow.topic.${topic}`;
}

function safeJson(value: unknown): string | null {
  try {
    return JSON.stringify(value, null, 2) ?? null;
  } catch {
    return null;
  }
}

function Section({ id, title, children }: { id: string; title: string; children: ReactNode }) {
  return (
    <section aria-labelledby={id} className="flex flex-col gap-1.5">
      <h3 id={id} className="text-sm font-semibold">
        {title}
      </h3>
      {children}
    </section>
  );
}

function useProviderModels(client: ApiClient) {
  return useQuery({
    queryKey: ["settings-providers", PROJECT_ID],
    queryFn: async () => {
      const { data, error } = await client.GET("/api/v1/projects/{project_id}/settings/providers", {
        params: { path: { project_id: PROJECT_ID } },
      });
      if (error || !data) throw new Error("settings_request_failed");
      return data;
    },
  });
}

function useCatalogueNames(client: ApiClient) {
  return useQuery({
    queryKey: ["catalogue-techniques", PROJECT_ID],
    queryFn: async () => {
      const { data, error } = await client.GET(
        "/api/v1/projects/{project_id}/catalogue/techniques",
        { params: { path: { project_id: PROJECT_ID } } },
      );
      if (error || !data) {
        // Same key as the catalogue page, so keep the API error code in the message for it.
        const code = (error as { error?: { code?: unknown } } | undefined)?.error?.code;
        throw new Error(typeof code === "string" ? code : "catalogue_request_failed");
      }
      return data;
    },
  });
}

function ModelLine({
  use,
  models,
}: {
  use: InspectorModelUse;
  models:
    { id: string; model: string; provider: string; local: boolean; key_status: string }[] | null;
}) {
  const { t } = useTranslation();
  let match: (typeof models extends (infer M)[] | null ? M : never) | null = null;
  if (models !== null) {
    const byId =
      use.profileId === undefined ? undefined : models.find((m) => m.id === use.profileId);
    if (byId !== undefined) match = byId;
    else if (use.model !== undefined) {
      const candidates = models.filter(
        (m) => m.model === use.model && (use.provider === undefined || m.provider === use.provider),
      );
      if (candidates.length === 1) match = candidates[0] ?? null;
    }
  }
  const name = use.profileId ?? use.model ?? use.provider ?? "-";
  let verdict = t("inspector.model.unknown");
  if (match?.local === true) verdict = t("inspector.model.local");
  else if (match?.local === false) verdict = t("inspector.model.remote");
  return (
    <li>
      <span className="font-medium">{use.role}</span>: <span dir="auto">{name}</span>. {verdict}
      {match !== null && <> {t("inspector.model.key_status", { status: match.key_status })}</>}
    </li>
  );
}

function DrawerBody({ topic, facts }: { topic: string; facts: InspectorFacts }) {
  const inspector = useInspector();
  if (inspector === null) return null;
  return <DrawerSections client={inspector.client} topic={topic} facts={facts} />;
}

function DrawerSections({
  client,
  topic,
  facts,
}: {
  client: ApiClient;
  topic: string;
  facts: InspectorFacts;
}) {
  const { t, i18n } = useTranslation();
  const { mode } = useUiPrefs();
  const uid = useId();
  const expert = mode === "expert";
  const locale = i18n.resolvedLanguage ?? "en";
  const base = topicKey(topic);
  const stepTechniqueIds = findStep(topic)?.step.techniqueIds ?? [];
  const providers = useProviderModels(client);
  const catalogue = useCatalogueNames(client);
  const names = new Map<string, string>();
  if (catalogue.data) for (const e of catalogue.data.entries) names.set(e.id, e.name);
  const models = providers.data ? providers.data.api_models : null;

  const used = facts.techniques;
  const techniqueIds = used ? used.map((x) => x.id) : stepTechniqueIds;
  const usage = facts.usage;
  const tokens =
    usage?.inputTokens === undefined && usage?.outputTokens === undefined
      ? t("inspector.not_recorded")
      : t("inspector.tokens_value", {
          input: formatCount(usage?.inputTokens, locale, t),
          output: formatCount(usage?.outputTokens, locale, t),
        });
  const raw = facts.raw === undefined ? null : safeJson(facts.raw);
  const settings = facts.settings ? Object.entries(facts.settings) : [];
  const hasDetails = used?.some((x) => x.version || x.fidelity) === true || settings.length > 0;

  const details = (
    <div className="flex flex-col gap-2">
      {used?.some((x) => x.version || x.fidelity) === true && (
        <ul className="text-xs">
          {used.map((x) => (
            <li key={x.id}>
              {x.id}
              {x.version ? `, ${t("inspector.technique.version")} ${x.version}` : ""}
              {x.fidelity ? `, ${t("inspector.technique.fidelity")} ${x.fidelity}` : ""}
            </li>
          ))}
        </ul>
      )}
      {settings.length > 0 && (
        <table className="w-full text-xs">
          <caption className="sr-only">{t("inspector.params")}</caption>
          <thead>
            <tr>
              <th scope="col" className="text-start">
                {t("inspector.params.name")}
              </th>
              <th scope="col" className="text-start">
                {t("inspector.params.value")}
              </th>
            </tr>
          </thead>
          <tbody>
            {settings.map(([key, value]) => (
              <tr key={key}>
                <th scope="row" className="text-start font-mono font-normal">
                  {key}
                </th>
                <td className="font-mono break-all">
                  {typeof value === "string" ? value : (safeJson(value) ?? "")}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );

  let modelBody: ReactNode;
  if (facts.modelUse === "none") modelBody = <p>{t("inspector.model.none")}</p>;
  else if (facts.modelUse === undefined || facts.modelUse === "unknown") {
    modelBody = <p>{t("inspector.model.unknown_all")}</p>;
  } else {
    modelBody = (
      <ul className="list-disc ps-5">
        {facts.modelUse.map((use, i) => (
          <ModelLine key={`${use.role}-${String(i)}`} use={use} models={models} />
        ))}
      </ul>
    );
  }

  return (
    <div className="flex flex-col gap-4 text-sm" data-topic={topic}>
      <Section id={`${uid}-what`} title={t("inspector.what")}>
        <p>{t(`${base}.what`)}</p>
      </Section>
      <Section id={`${uid}-tech`} title={t("inspector.techniques")}>
        {techniqueIds.length === 0 ? (
          <p>{t("inspector.techniques.none")}</p>
        ) : (
          <>
            <p className="text-muted-foreground">
              {used
                ? facts.techniquesSource === "config"
                  ? t("inspector.techniques.config")
                  : facts.techniquesSource === "selected_run"
                    ? t("inspector.techniques.selected_run")
                    : t("inspector.techniques.used")
                : t("inspector.techniques.available")}
            </p>
            <ul className="flex flex-wrap gap-1.5">
              {techniqueIds.map((id) => {
                const name = names.get(id);
                return (
                  <li key={id}>
                    <Badge asChild variant="secondary">
                      <Link to="/dev/catalogue" search={{ id }}>
                        {id}
                        {name !== undefined && <span className="font-normal">{name}</span>}
                      </Link>
                    </Badge>
                  </li>
                );
              })}
            </ul>
          </>
        )}
      </Section>
      <Section id={`${uid}-models`} title={t("inspector.models")}>
        {modelBody}
      </Section>
      <Section id={`${uid}-usage`} title={t("inspector.last_run")}>
        {facts.note !== undefined && <p className="text-muted-foreground">{facts.note}</p>}
        <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1">
          <dt>{t("inspector.usage.calls")}</dt>
          <dd>{formatCount(usage?.modelCalls, locale, t)}</dd>
          <dt>{t("inspector.usage.tokens")}</dt>
          <dd>{tokens}</dd>
          {usage?.embeddingCalls !== undefined && (
            <>
              <dt>{t("inspector.usage.embedding_calls")}</dt>
              <dd>{formatCount(usage.embeddingCalls, locale, t)}</dd>
            </>
          )}
          {usage?.rerankCalls !== undefined && (
            <>
              <dt>{t("inspector.usage.rerank_calls")}</dt>
              <dd>{formatCount(usage.rerankCalls, locale, t)}</dd>
            </>
          )}
          <dt>{t("inspector.usage.cost")}</dt>
          <dd>{formatCost(usage?.costUsd, t)}</dd>
          <dt>{t("inspector.usage.latency")}</dt>
          <dd>{formatLatency(facts.latency, locale, t)}</dd>
        </dl>
      </Section>
      <Section id={`${uid}-stored`} title={t("inspector.stored")}>
        <p>{t(`${base}.stored`)}</p>
        {expert && (
          <p className="font-mono text-xs">
            {t("inspector.schema")}: {t(`${base}.schema`)}
          </p>
        )}
      </Section>
      {hasDetails &&
        (expert ? (
          <Section id={`${uid}-details`} title={t("inspector.details")}>
            {details}
          </Section>
        ) : (
          <Collapsible>
            <CollapsibleTrigger asChild>
              <Button type="button" variant="ghost" size="sm" className="group/details">
                {t("inspector.details")}
                <ChevronDown
                  aria-hidden="true"
                  className="group-data-[state=open]/details:rotate-180"
                />
              </Button>
            </CollapsibleTrigger>
            <CollapsibleContent>{details}</CollapsibleContent>
          </Collapsible>
        ))}
      {expert && raw !== null && (
        <Section id={`${uid}-raw`} title={t("inspector.raw")}>
          <pre className="max-h-64 overflow-auto rounded-md bg-muted p-2 text-xs">{raw}</pre>
        </Section>
      )}
      <Section id={`${uid}-learn`} title={t("inspector.learn")}>
        <Link to="/dev/catalogue" className="underline underline-offset-4">
          {t("inspector.learn.catalogue")}
        </Link>
      </Section>
    </div>
  );
}

export default function InspectorDrawer({ topic }: { topic: string }) {
  const { t, i18n } = useTranslation();
  const inspector = useInspector();
  const [open, setOpen] = useState(readOpen);
  const [sheetOpen, setSheetOpen] = useState(false);
  const published = inspector?.published;
  const facts = published?.topicId === topic ? published.facts : {};
  const dir = i18n.dir(i18n.resolvedLanguage);
  const titleId = `inspector-title-${topic}`;
  const bodyId = `inspector-body-${topic}`;
  const toggleLabel = open ? t("inspector.collapse") : t("inspector.expand");
  const ToggleIcon = open ? PanelRightClose : PanelRightOpen;

  return (
    <>
      <div className="lg:hidden">
        <Sheet open={sheetOpen} onOpenChange={setSheetOpen}>
          <SheetTrigger asChild>
            <Button type="button" variant="outline" size="sm">
              {t("inspector.open")}
            </Button>
          </SheetTrigger>
          <SheetContent
            side={dir === "rtl" ? "left" : "right"}
            className="overflow-y-auto p-4 motion-reduce:animate-none! motion-reduce:transition-none!"
          >
            <SheetTitle>{t("inspector.drawer.title")}</SheetTitle>
            <SheetDescription className="sr-only">{t(`${topicKey(topic)}.title`)}</SheetDescription>
            <DrawerBody topic={topic} facts={facts} />
          </SheetContent>
        </Sheet>
      </div>
      <aside
        aria-labelledby={titleId}
        className="hidden lg:sticky lg:top-4 lg:block lg:max-h-[calc(100vh-2rem)] lg:self-start lg:overflow-y-auto lg:border-s lg:ps-4"
        style={{ insetInlineEnd: 0 }}
      >
        <div className="mb-2 flex items-center justify-between gap-2">
          <h2 id={titleId} className="text-base font-semibold">
            {t("inspector.drawer.title")}
          </h2>
          <Button
            type="button"
            variant="ghost"
            size="icon-sm"
            aria-expanded={open}
            aria-controls={bodyId}
            aria-label={toggleLabel}
            onClick={() => {
              setOpen(!open);
              writeOpen(!open);
            }}
          >
            <ToggleIcon aria-hidden="true" className="rtl:-scale-x-100" />
          </Button>
        </div>
        {open && (
          <div id={bodyId} className="w-72">
            <DrawerBody topic={topic} facts={facts} />
          </div>
        )}
      </aside>
    </>
  );
}
