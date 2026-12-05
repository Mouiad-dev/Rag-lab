import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import type { ApiClient } from "../api/client.ts";
import type { components } from "../api/schema";
import { PROJECT_ID } from "../config.ts";
import "./catalogue.css";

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

function CountList({ label, counts }: { label: string; counts: Record<string, number> }) {
  return (
    <p>
      {label}:{" "}
      {Object.entries(counts)
        .map(([name, n]) => `${name} ${n}`)
        .join(", ")}
    </p>
  );
}

function Detail({ entry }: { entry: Entry }) {
  const { t } = useTranslation();
  const source = entry.primary_source;
  const none = t("catalogue.none");
  return (
    <section className="catalogue-detail" aria-label={t("catalogue.detail.title")}>
      <h3>
        {entry.id} {entry.name}
      </h3>
      <dl>
        <dt>{t("catalogue.detail.mechanism")}</dt>
        <dd>{entry.mechanism}</dd>
        <dt>{t("catalogue.detail.acceptance")}</dt>
        <dd>{entry.acceptance}</dd>
        <dt>{t("catalogue.detail.requirements_note")}</dt>
        <dd>{entry.requirements_note}</dd>
        <dt>{t("catalogue.detail.roadmap_step")}</dt>
        <dd>{entry.roadmap_step}</dd>
        <dt>{t("catalogue.detail.date_added")}</dt>
        <dd>{entry.date_added}</dd>
        <dt>{t("catalogue.detail.production_eligible")}</dt>
        <dd>{entry.production_eligible ? t("catalogue.yes") : t("catalogue.no")}</dd>
        <dt>{t("catalogue.detail.implementation_path")}</dt>
        <dd>{entry.implementation_path ?? none}</dd>
        <dt>{t("catalogue.detail.evidence_path")}</dt>
        <dd>{entry.evidence_path ?? none}</dd>
        <dt>{t("catalogue.detail.design_reference")}</dt>
        <dd>{entry.design_reference ?? none}</dd>
        <dt>{t("catalogue.detail.primary_source")}</dt>
        <dd>
          {source === null ? (
            none
          ) : isHttpUrl(source) ? (
            <a href={source} rel="noopener noreferrer" target="_blank">
              {source}
            </a>
          ) : (
            source
          )}
        </dd>
      </dl>
    </section>
  );
}

export function CatalogueView({ data }: { data: CatalogueData }) {
  const { t } = useTranslation();
  const [filters, setFilters] = useState<Filters>(NO_FILTERS);
  const [selected, setSelected] = useState<string | null>(null);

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

  const set = (key: keyof Filters) => (value: string) =>
    setFilters((f) => ({ ...f, [key]: value }));

  const select = (key: keyof Filters, label: string, options: string[]) => {
    const id = `catalogue-filter-${key}`;
    return (
      <label htmlFor={id}>
        {label}{" "}
        <select id={id} value={filters[key]} onChange={(ev) => set(key)(ev.target.value)}>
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
    <>
      <p>{t("catalogue.total", { total: data.total })}</p>
      <CountList label={t("catalogue.counts.status")} counts={data.counts_by_status} />
      <CountList
        label={t("catalogue.counts.catalog_status")}
        counts={data.counts_by_catalog_status}
      />
      <p>{t("catalogue.honesty")}</p>

      <form className="catalogue-filters" onSubmit={(ev) => ev.preventDefault()}>
        <label htmlFor="catalogue-filter-text">
          {t("catalogue.filter.text")}{" "}
          <input
            id="catalogue-filter-text"
            type="search"
            value={filters.text}
            onChange={(ev) => set("text")(ev.target.value)}
          />
        </label>
        {select(
          "category",
          t("catalogue.filter.category"),
          unique(data.entries.map((e) => e.category)),
        )}
        {select("status", t("catalogue.filter.status"), unique(data.entries.map((e) => e.status)))}
        {select(
          "catalogStatus",
          t("catalogue.filter.catalog_status"),
          unique(data.entries.map((e) => e.catalog_status)),
        )}
        {select(
          "phase",
          t("catalogue.filter.phase"),
          unique(data.entries.map((e) => String(e.phase))).sort((a, b) => Number(a) - Number(b)),
        )}
        <button type="button" onClick={() => setFilters(NO_FILTERS)}>
          {t("catalogue.filter.clear")}
        </button>
      </form>

      <p role="status">{t("catalogue.showing", { shown: shown.length, total: data.total })}</p>
      {shown.length === 0 ? (
        <p>{t("catalogue.empty")}</p>
      ) : (
        <table>
          <caption>{t("catalogue.caption")}</caption>
          <thead>
            <tr>
              <th scope="col">{t("catalogue.col.id")}</th>
              <th scope="col">{t("catalogue.col.name")}</th>
              <th scope="col">{t("catalogue.col.category")}</th>
              <th scope="col">{t("catalogue.col.family")}</th>
              <th scope="col">{t("catalogue.col.phase")}</th>
              <th scope="col">{t("catalogue.col.status")}</th>
              <th scope="col">{t("catalogue.col.catalog_status")}</th>
            </tr>
          </thead>
          <tbody>
            {shown.map((e) => (
              <tr key={e.id}>
                <th scope="row">
                  <button
                    type="button"
                    aria-pressed={e.id === selected}
                    onClick={() => setSelected(e.id)}
                    onKeyDown={(ev) => {
                      if (ev.key === "Enter") {
                        ev.preventDefault();
                        setSelected(e.id);
                      }
                    }}
                  >
                    {e.id}
                  </button>
                </th>
                <td>{e.name}</td>
                <td>{e.category}</td>
                <td>{e.family}</td>
                <td>{e.phase}</td>
                <td>{e.status}</td>
                <td>{e.catalog_status}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {selectedEntry && <Detail entry={selectedEntry} />}
    </>
  );
}

export default function CataloguePage({ client }: { client: ApiClient }) {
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

  const code =
    query.error instanceof CatalogueError ? query.error.code : "catalogue_request_failed";
  return (
    <section>
      <h1>{t("catalogue.title")}</h1>
      {query.isPending && <p role="status">{t("catalogue.loading")}</p>}
      {query.isError && (
        <p role="alert">
          {code === "technique_registry_unavailable"
            ? t("catalogue.unavailable")
            : t("catalogue.error", { code })}
        </p>
      )}
      {query.data && <CatalogueView data={query.data} />}
    </section>
  );
}
