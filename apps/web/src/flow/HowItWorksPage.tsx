import { useQuery } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { AlertCircleIcon, ArrowLeftIcon } from "lucide-react";
import { useId } from "react";
import { useTranslation } from "react-i18next";
import { cn } from "@/lib/utils";
import type { ApiClient } from "../api/client.ts";
import { ASK_K } from "../ask/useAskRun.ts";
import { STOP_ORDER } from "../ask/stops.ts";
import { LoadingState } from "../components/states.tsx";
import { PROJECT_ID } from "../config.ts";
import Pipeline3D from "./pipeline3d/Pipeline3D.tsx";

const MAX_NAMES = 3;

interface Stop {
  key: string;
  name: string;
  hint?: string;
  line: string;
}

interface Tone {
  text: string;
  bar: string;
  ring: string;
}

const LINE1_TONE: Tone = { text: "text-chart-1", bar: "bg-chart-1", ring: "border-chart-1" };
const LINE2_TONE: Tone = {
  text: "text-warning-foreground",
  bar: "bg-warning-foreground",
  ring: "border-warning-foreground",
};

function Line({
  title,
  cost,
  costLink,
  stops,
  tone,
  columns,
}: {
  title: string;
  cost: string;
  costLink?: { to: "/cost"; label: string };
  stops: Stop[];
  tone: Tone;
  columns: string;
}) {
  const titleId = useId();
  return (
    <section className="flex flex-col gap-[18px] rounded-[20px] bg-card px-6 py-[22px]">
      <div className="flex flex-wrap items-baseline justify-between gap-3">
        <h2 id={titleId} className="text-xl font-extrabold">
          {title}
        </h2>
        <span className={cn("text-sm font-bold", tone.text)}>
          {cost}
          {costLink ? (
            <>
              {" "}
              <Link to={costLink.to} className="underline underline-offset-4">
                {costLink.label}
              </Link>
            </>
          ) : null}
        </span>
      </div>
      {/* Focusable so keyboard users can scroll it on narrow screens. */}
      <div
        role="region"
        aria-labelledby={titleId}
        tabIndex={0}
        className="overflow-x-auto rounded-lg outline-none focus-visible:ring-3 focus-visible:ring-ring/50"
      >
        <ol className={cn("grid min-w-[560px] gap-0", columns)}>
          {stops.map((s, i) => (
            <li key={s.key} className="flex flex-col gap-2.5">
              <div className="flex items-center">
                <span
                  aria-hidden="true"
                  className={cn("h-1.5 flex-1", i === 0 ? "bg-transparent" : tone.bar)}
                />
                <span
                  aria-hidden="true"
                  className={cn("size-[22px] rounded-full border-[5px] bg-card", tone.ring)}
                />
                <span
                  aria-hidden="true"
                  className={cn(
                    "h-1.5 flex-1",
                    i === stops.length - 1 ? "bg-transparent" : tone.bar,
                  )}
                />
              </div>
              <div className="px-2.5 text-center">
                <div className="text-base font-extrabold">{s.name}</div>
                {s.hint ? (
                  <div dir="ltr" className={cn("mt-0.5 text-sm font-bold", tone.text)}>
                    {s.hint}
                  </div>
                ) : null}
                <div className="mt-1 text-[13px] leading-snug text-muted-foreground">{s.line}</div>
              </div>
            </li>
          ))}
        </ol>
      </div>
    </section>
  );
}

export default function HowItWorksPage({ client }: { client: ApiClient }) {
  const { t, i18n } = useTranslation();
  const nf = new Intl.NumberFormat(i18n.resolvedLanguage);

  const documents = useQuery({
    queryKey: ["how-it-works", "documents", PROJECT_ID],
    queryFn: async () => {
      const { data, error } = await client.GET("/api/v1/projects/{project_id}/documents", {
        params: { path: { project_id: PROJECT_ID }, query: { offset: 0, limit: 100 } },
      });
      if (error || !data) throw new Error("documents_request_failed");
      return data;
    },
  });
  const versions = useQuery({
    queryKey: ["index-versions", PROJECT_ID],
    queryFn: async () => {
      const { data, error } = await client.GET("/api/v1/projects/{project_id}/index-versions", {
        params: { path: { project_id: PROJECT_ID }, query: { offset: 0, limit: 100 } },
      });
      if (error || !data) throw new Error("index_versions_request_failed");
      return data;
    },
  });
  const settings = useQuery({
    queryKey: ["how-it-works", "providers", PROJECT_ID],
    queryFn: async () => {
      const { data, error } = await client.GET("/api/v1/projects/{project_id}/settings/providers", {
        params: { path: { project_id: PROJECT_ID } },
      });
      if (error || !data) throw new Error("settings_request_failed");
      return data;
    },
  });

  const back = (
    <header className="flex flex-col items-start gap-1 sm:flex-row sm:items-center sm:gap-4">
      <Link to="/" className="inline-flex items-center gap-1.5 text-sm font-semibold text-primary">
        <ArrowLeftIcon aria-hidden="true" className="size-4 rtl:-scale-x-100" />
        {t("flow.how.back")}
      </Link>
      <h1 className="text-[28px] font-extrabold">{t("flow.how.title")}</h1>
    </header>
  );

  let content;
  if (documents.isError || versions.isError || settings.isError) {
    content = (
      <div role="alert" className="flex items-start gap-2 text-destructive">
        <AlertCircleIcon aria-hidden="true" className="mt-0.5 size-4 shrink-0" />
        <p>{t("flow.how.error")}</p>
      </div>
    );
  } else if (documents.isPending || versions.isPending || settings.isPending) {
    content = <LoadingState />;
  } else if (documents.data.items.length === 0) {
    content = (
      <div className="rounded-[20px] bg-card px-6 py-[22px]">
        <p>
          {t("flow.how.noFiles")}{" "}
          <Link to="/files" className="text-primary underline underline-offset-4">
            {t("ask.noFiles.link")}
          </Link>
        </p>
      </div>
    );
  } else {
    const ready = versions.data.find((v) => v.state === "ready");
    const models = settings.data?.api_models;
    const allLocal = models !== undefined && models.length > 0 && models.every((m) => m.local);
    const embedLocal =
      ready !== undefined &&
      models?.find(
        (m) => m.provider === ready.embedding_provider && m.model === ready.embedding_model,
      )?.local === true;

    const line1: Stop[] | null =
      ready === undefined
        ? null
        : [
            {
              key: "read",
              name: t("flow.how.read"),
              line: t("flow.how.readLine", { n: nf.format(ready.extraction_view_count) }),
            },
            {
              key: "split",
              name: t("flow.how.split"),
              hint: ready.chunker_id,
              line: t("flow.how.splitLine", { n: nf.format(ready.chunk_count) }),
            },
            {
              key: "embed",
              name: t("flow.how.embed"),
              hint: ready.embedding_model,
              line: t("flow.how.embedLine"),
            },
            { key: "save", name: t("flow.how.save"), line: t("flow.how.ready") },
          ];

    const lineText: Record<(typeof STOP_ORDER)[number], string> = {
      understand: t("flow.how.understandLine"),
      search: t("flow.how.searchLine"),
      pick: t("flow.how.pickLine", { k: ASK_K }),
      answer: t("flow.how.answerLine"),
      check: t("flow.how.checkLine"),
    };
    const hints: Partial<Record<(typeof STOP_ORDER)[number], string>> = {
      search: "R02",
      ...(ready ? { understand: ready.embedding_model } : {}),
    };
    const line2: Stop[] = STOP_ORDER.map((id) => ({
      key: id,
      name: t(`ask.stop.${id}`),
      hint: hints[id],
      line: lineText[id],
    }));

    const names = documents.data.items.map((d) => d.display_name);
    const shown = names.slice(0, MAX_NAMES).join(", ");
    const list =
      names.length > MAX_NAMES
        ? t("flow.how.more", { names: shown, n: nf.format(names.length - MAX_NAMES) })
        : shown;

    content = (
      <>
        {line1 ? (
          <Line
            title={t("flow.how.line1")}
            cost={t(embedLocal ? "flow.how.free" : "flow.how.costUnknown")}
            stops={line1}
            tone={LINE1_TONE}
            columns="grid-cols-4"
          />
        ) : (
          <section className="flex flex-col gap-[18px] rounded-[20px] bg-card px-6 py-[22px]">
            <h2 className="text-xl font-extrabold">{t("flow.how.line1")}</h2>
            <p>{t("flow.how.notReady")}</p>
          </section>
        )}
        <Line
          title={t("flow.how.line2")}
          cost={
            allLocal
              ? t("flow.how.free")
              : models !== undefined && models.length > 0
                ? t("flow.how.online")
                : t("flow.how.costUnknown")
          }
          costLink={
            models !== undefined && models.length > 0 && !allLocal
              ? { to: "/cost", label: t("flow.how.seeCost") }
              : undefined
          }
          stops={line2}
          tone={LINE2_TONE}
          columns="grid-cols-5"
        />
        {ready ? (
          <p className="text-sm text-muted-foreground">
            {t("flow.how.footer", { names: list })} {t("flow.how.changePre")}{" "}
            <Link to="/dev" className="text-primary underline underline-offset-4">
              {t("nav.dev")}
            </Link>
            .
          </p>
        ) : null}
      </>
    );
  }

  return (
    <div className="mx-auto flex w-full max-w-[1160px] flex-col gap-7">
      {back}
      <Pipeline3D client={client} />
      {content}
    </div>
  );
}
