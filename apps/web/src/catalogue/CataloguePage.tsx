import { useQuery } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { AlertCircleIcon, InfoIcon } from "lucide-react";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { EmptyState, LoadingState } from "@/components/states";
import { inputClass, labelClass, selectClass } from "@/components/fields";
import type { ApiClient } from "../api/client.ts";
import type { components } from "../api/schema";
import { PROJECT_ID } from "../config.ts";
import StepPage from "../flow/StepPage.tsx";
import { usePublishInspector } from "../inspector/InspectorContext.tsx";

type CatalogueData = components["schemas"]["CatalogueView"];
type Entry = components["schemas"]["CatalogueEntryView"];

class CatalogueError extends Error {
  readonly code: string;
  constructor(code: string) {
    super(code);
    this.code = code;
  }
}

function errorCode(error: unknown): string {
  if (typeof error === "object" && error !== null && "error" in error) {
    const inner = (error as { error: unknown }).error;
    if (typeof inner === "object" && inner !== null && "code" in inner) {
      const code = (inner as { code: unknown }).code;
      if (typeof code === "string") return code;
    }
  }
  return "catalogue_request_failed";
}

function isHttpUrl(value: string): boolean {
  return value.startsWith("https://") || value.startsWith("http://");
}

interface Filters {
  text: string;
  category: string;
  status: string;
  catalogStatus: string;
  phase: string;
}

const NO_FILTERS: Filters = { text: "", category: "", status: "", catalogStatus: "", phase: "" };

function unique(values: string[]): string[] {
  return [...new Set(values)].sort();
}

const TH = "px-2 py-1.5 text-start font-medium";
const TD = "px-2 py-1.5";

function CountCard({ label, counts }: { label: string; counts: Record<string, number> }) {
  return (
    <Card size="sm">
      <CardContent className="flex flex-col gap-1">
        <p className="text-sm text-muted-foreground">{label}</p>
        <ul className="flex flex-wrap gap-1.5">
          {Object.entries(counts).map(([name, n]) => (
            <li key={name}>
              <Badge variant="secondary">
                {name} {n}
              </Badge>
            </li>
          ))}
        </ul>
      </CardContent>
    </Card>
  );
}

function Detail({ entry }: { entry: Entry }) {
  const { t } = useTranslation();
  const source = entry.primary_source;
  const none = t("catalogue.none");
  const heading = useRef<HTMLHeadingElement>(null);
  useEffect(() => {
    heading.current?.focus();
  }, [entry.id]);
  const rows: [string, string | null | undefined][] = [
    ["mechanism", entry.mechanism],
    ["acceptance", entry.acceptance],
    ["requirements_note", entry.requirements_note],
    ["roadmap_step", entry.roadmap_step],
    ["date_added", entry.date_added],
    ["production_eligible", entry.production_eligible ? t("catalogue.yes") : t("catalogue.no")],
    ["implementation_path", entry.implementation_path],
    ["evidence_path", entry.evidence_path],
    ["design_reference", entry.design_reference],
  ];
  return (
    <section aria-label={t("catalogue.detail.title")}>
      <Card>
        <CardHeader>
          <CardTitle>
            <h2
              ref={heading}
              tabIndex={-1}
              className="text-lg font-semibold outline-none"
              data-testid="catalogue-detail-heading"
            >
              <code dir="ltr">{entry.id}</code> {entry.name}
            </h2>
          </CardTitle>
          <div className="flex flex-wrap gap-1.5">
            <Badge variant="secondary">{entry.status}</Badge>
            <Badge variant="outline">{entry.catalog_status}</Badge>
          </div>
        </CardHeader>
        <CardContent>
          <dl className="grid grid-cols-1 gap-x-3 gap-y-2 sm:grid-cols-[auto_minmax(0,1fr)]">
            {rows.map(([key, value]) => (
              <div key={key} className="contents">
                <dt className="text-muted-foreground">{t(`catalogue.detail.${key}`)}</dt>
                <dd dir="auto" className="break-words [overflow-wrap:anywhere]">
                  {value ?? none}
                </dd>
              </div>
            ))}
            <dt className="text-muted-foreground">{t("catalogue.detail.primary_source")}</dt>
            <dd className="break-words [overflow-wrap:anywhere]">
              {source === null ? (
                none
              ) : isHttpUrl(source) ? (
                <a
                  href={source}
                  rel="noopener noreferrer"
                  target="_blank"
                  className="underline underline-offset-4"
                >
                  {source}
                </a>
              ) : (
                source
              )}
            </dd>
          </dl>
        </CardContent>
      </Card>
    </section>
  );
}

export function CatalogueView({ data, selectedId }: { data: CatalogueData; selectedId?: string }) {
  const { t } = useTranslation();
  const [filters, setFilters] = useState<Filters>(NO_FILTERS);
  const [selected, setSelected] = useState<string | null>(selectedId ?? null);
  // A new id from the route (for example an inspector link) replaces the current selection.
  const [seenId, setSeenId] = useState(selectedId);
  if (selectedId !== seenId) {
    setSeenId(selectedId);
    if (selectedId !== undefined) setSelected(selectedId);
  }

  const needle = filters.text.trim().toLowerCase();
  const shown = data.entries.filter(
    (e) =>
      (needle === "" ||
        e.id.toLowerCase().includes(needle) ||
        e.name.toLowerCase().includes(needle)) &&
      (filters.category === "" || e.category === filters.category) &&
      (filters.status === "" || e.status === filters.status) &&
      (filters.catalogStatus === "" || e.catalog_status === filters.catalogStatus) &&
      (filters.phase === "" || String(e.phase) === filters.phase),
  );
  const selectedEntry = data.entries.find((e) => e.id === selected) ?? null;

  // The selected entry is a choice, not a finished run.
  usePublishInspector("catalogue", {
    modelUse: "none",
    note: t("catalogue.inspector.note"),
    ...(selectedEntry === null
      ? {}
      : { techniques: [{ id: selectedEntry.id }], techniquesSource: "config" as const }),
  });

  const set = (key: keyof Filters) => (value: string) =>
    setFilters((f) => ({ ...f, [key]: value }));

  const select = (key: keyof Filters, label: string, options: string[]) => {
    const id = `catalogue-filter-${key}`;
    return (
      <label htmlFor={id} className={labelClass}>
        {label}
        <select
          id={id}
          className={selectClass}
          value={filters[key]}
          onChange={(ev) => set(key)(ev.target.value)}
        >
          <option value="">{t("catalogue.filter.all")}</option>
          {options.map((o) => (
            <option key={o} value={o}>
              {o}
            </option>
          ))}
        </select>
      </label>
    );
  };

  return (
    <div className="flex flex-col gap-4">
      <div className="grid gap-3 sm:grid-cols-3">
        <Card size="sm">
          <CardContent>
            <p className="text-lg font-semibold">{t("catalogue.total", { total: data.total })}</p>
          </CardContent>
        </Card>
        <CountCard label={t("catalogue.counts.status")} counts={data.counts_by_status} />
        <CountCard
          label={t("catalogue.counts.catalog_status")}
          counts={data.counts_by_catalog_status}
        />
      </div>
      <Alert role="status">
        <InfoIcon aria-hidden="true" />
        <AlertDescription>{t("catalogue.honesty")}</AlertDescription>
      </Alert>

      <section aria-labelledby="catalogue-table-h">
        <Card>
          <CardHeader>
            <CardTitle>
              <h2 id="catalogue-table-h" className="text-lg font-semibold">
                {t("catalogue.table.title")}
              </h2>
            </CardTitle>
          </CardHeader>
          <CardContent className="flex flex-col gap-3">
            <form
              role="search"
              aria-label={t("catalogue.filters.title")}
              className="grid gap-3 sm:grid-cols-2 lg:grid-cols-[repeat(5,minmax(0,1fr))_auto] lg:items-end"
              onSubmit={(ev) => ev.preventDefault()}
            >
              <label htmlFor="catalogue-filter-text" className={labelClass}>
                {t("catalogue.filter.text")}
                <input
                  id="catalogue-filter-text"
                  type="search"
                  className={inputClass}
                  value={filters.text}
                  onChange={(ev) => set("text")(ev.target.value)}
                />
              </label>
              {select(
                "category",
                t("catalogue.filter.category"),
                unique(data.entries.map((e) => e.category)),
              )}
              {select(
                "status",
                t("catalogue.filter.status"),
                unique(data.entries.map((e) => e.status)),
              )}
              {select(
                "catalogStatus",
                t("catalogue.filter.catalog_status"),
                unique(data.entries.map((e) => e.catalog_status)),
              )}
              {select(
                "phase",
                t("catalogue.filter.phase"),
                unique(data.entries.map((e) => String(e.phase))).sort(
                  (a, b) => Number(a) - Number(b),
                ),
              )}
              <div>
                <Button type="button" variant="outline" onClick={() => setFilters(NO_FILTERS)}>
                  {t("catalogue.filter.clear")}
                </Button>
              </div>
            </form>

            <p role="status" className="text-sm text-muted-foreground">
              {t("catalogue.showing", { shown: shown.length, total: data.total })}
            </p>
            {shown.length === 0 ? (
              <EmptyState title={t("catalogue.empty")} />
            ) : (
              <div
                className="overflow-x-auto"
                role="region"
                aria-label={t("catalogue.caption")}
                tabIndex={0}
              >
                <table className="w-full text-sm">
                  <caption className="sr-only">{t("catalogue.caption")}</caption>
                  <thead>
                    <tr className="border-b text-muted-foreground">
                      {(
                        [
                          "id",
                          "name",
                          "category",
                          "family",
                          "phase",
                          "status",
                          "catalog_status",
                        ] as const
                      ).map((col) => (
                        <th key={col} scope="col" className={TH}>
                          {t(`catalogue.col.${col}`)}
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {shown.map((e) => (
                      <tr
                        key={e.id}
                        className="border-b data-[selected=true]:bg-muted last:border-b-0"
                        data-selected={e.id === selected}
                      >
                        <th scope="row" className="px-2 py-1 text-start font-normal">
                          <Button
                            type="button"
                            variant="outline"
                            size="sm"
                            aria-pressed={e.id === selected}
                            onClick={() => setSelected(e.id)}
                          >
                            {e.id}
                          </Button>
                        </th>
                        <td dir="auto" className={TD}>
                          {e.name}
                        </td>
                        <td className={TD}>{e.category}</td>
                        <td className={TD}>{e.family}</td>
                        <td className={TD}>{e.phase}</td>
                        <td className={TD}>
                          <Badge variant="secondary">{e.status}</Badge>
                        </td>
                        <td className={TD}>
                          <Badge variant="outline">{e.catalog_status}</Badge>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </CardContent>
        </Card>
      </section>

      {selected !== null && selectedEntry === null && (
        <Alert role="status">
          <InfoIcon aria-hidden="true" />
          <AlertDescription>{t("catalogue.notfound", { id: selected })}</AlertDescription>
        </Alert>
      )}
      {selectedEntry === null && selected === null && (
        <p className="text-sm text-muted-foreground">{t("catalogue.detail.hint")}</p>
      )}
      {selectedEntry && <Detail entry={selectedEntry} />}
    </div>
  );
}

export default function CataloguePage({
  client,
  selectedId,
}: {
  client: ApiClient;
  selectedId?: string;
}) {
  const { t } = useTranslation();
  const query = useQuery({
    queryKey: ["catalogue-techniques", PROJECT_ID],
    queryFn: async () => {
      const { data, error } = await client.GET(
        "/api/v1/projects/{project_id}/catalogue/techniques",
        { params: { path: { project_id: PROJECT_ID } } },
      );
      if (error || !data) {
        throw new CatalogueError(errorCode(error));
      }
      return data;
    },
  });

  // The inspector shares this query key, so either queryFn may have produced the error; both
  // carry the API error code as the message.
  // Show only an API-style code (e.g. "catalogue_unavailable"); a network error message such as
  // "Failed to fetch" falls back to the generic code.
  const raw = query.error?.message;
  const code = raw && /^[a-z_]{1,64}$/.test(raw) ? raw : "catalogue_request_failed";
  return (
    <StepPage topic="catalogue" title={t("catalogue.title")}>
      {query.isPending && <LoadingState label={t("catalogue.loading")} />}
      {query.isError && (
        <Alert variant="destructive">
          <AlertCircleIcon aria-hidden="true" />
          <AlertTitle>
            {code === "technique_registry_unavailable"
              ? t("catalogue.unavailable")
              : t("catalogue.error", { code })}
          </AlertTitle>
        </Alert>
      )}
      {query.data && <CatalogueView data={query.data} selectedId={selectedId} />}
    </StepPage>
  );
}
