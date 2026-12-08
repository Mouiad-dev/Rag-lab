import { Fragment, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import { InfoIcon } from "lucide-react";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import type { components } from "../api/schema";
import { cpSlice, makeCpIndex } from "../text/codepoints.ts";

export type StrategyResult = components["schemas"]["StrategyResult"];
type PreviewChunk = components["schemas"]["PreviewChunk"];

interface Segment {
  start: number;
  end: number;
  // 1-based chunk numbers covering this segment (empty = gap between chunks).
  chunks: number[];
  // 1-based numbers of chunks that begin exactly at this segment.
  starts: number[];
}

// Split [0, length) at every chunk boundary so overlapping chunks become explicit segments.
export function buildSegments(chunks: readonly PreviewChunk[], length: number): Segment[] {
  const points = new Set<number>([0, length]);
  for (const c of chunks) {
    points.add(Math.min(Math.max(c.start, 0), length));
    points.add(Math.min(Math.max(c.end, 0), length));
  }
  const sorted = Array.from(points).sort((a, b) => a - b);
  const segments: Segment[] = [];
  for (let i = 0; i + 1 < sorted.length; i += 1) {
    const start = sorted[i] ?? 0;
    const end = sorted[i + 1] ?? 0;
    const covering: number[] = [];
    const starts: number[] = [];
    chunks.forEach((c, idx) => {
      if (c.start <= start && c.end >= end && c.end > c.start) {
        covering.push(idx + 1);
      }
      if (c.start === start && c.end > c.start) {
        starts.push(idx + 1);
      }
    });
    segments.push({ start, end, chunks: covering, starts });
  }
  return segments;
}

function Column({
  text,
  index,
  length,
  result,
}: {
  text: string;
  index: Uint32Array;
  length: number;
  result: StrategyResult;
}) {
  const { t } = useTranslation();
  const [selected, setSelected] = useState<number | null>(null);
  const chunks = result.chunks;
  const segments = useMemo(() => buildSegments(chunks, length), [chunks, length]);
  const tokens = chunks.map((c) => c.token_count);
  const mean = tokens.length === 0 ? 0 : tokens.reduce((a, b) => a + b, 0) / tokens.length;
  const max = tokens.length === 0 ? 0 : Math.max(...tokens);
  const detail = selected === null ? undefined : chunks[selected - 1];

  return (
    <section
      className="flex max-h-[36rem] min-w-72 flex-1 basis-80 flex-col gap-2 rounded-lg border p-3"
      aria-label={result.label}
    >
      <h3 className="text-sm font-semibold break-words">
        {t("chunking.column.title", { label: result.label, id: result.technique_id })}
      </h3>
      {result.status !== "ok" ? (
        <Alert role="status">
          <InfoIcon aria-hidden="true" />
          <AlertDescription>{t(`chunking.status.${result.status}`)}</AlertDescription>
        </Alert>
      ) : (
        <>
          <p className="text-xs text-muted-foreground">
            {t("chunking.summary", {
              count: chunks.length,
              mean: mean.toFixed(1),
              max,
              overlap: result.overlap_chars,
            })}
          </p>
          <div
            className="min-h-0 overflow-auto text-sm leading-8 break-words whitespace-pre-wrap"
            dir="auto"
          >
            {segments.map((seg) => {
              const overlap = seg.chunks.length > 1;
              const first = seg.chunks[0];
              const cls = overlap
                ? "span-overlap bg-destructive/20 underline decoration-double decoration-destructive decoration-2"
                : first === undefined
                  ? "span-gap text-muted-foreground"
                  : first % 2 === 1
                    ? "span-odd bg-primary/15 underline decoration-solid decoration-primary"
                    : "span-even bg-muted-foreground/20 underline decoration-dashed decoration-muted-foreground";
              return (
                <Fragment key={seg.start}>
                  {seg.starts.map((n) => (
                    <Button
                      key={n}
                      type="button"
                      variant={selected === n ? "default" : "outline"}
                      size="xs"
                      className="span-marker me-0.5 h-5 px-1 align-baseline"
                      aria-label={t("chunking.chunk.details", { n })}
                      aria-pressed={selected === n}
                      onClick={() => {
                        setSelected(selected === n ? null : n);
                      }}
                    >
                      {`[${String(n)}]`}
                    </Button>
                  ))}
                  <span
                    className={cls}
                    data-chunks={seg.chunks.join(" ")}
                    data-overlap={overlap ? "true" : undefined}
                    title={
                      overlap
                        ? t("chunking.overlap.title", { chunks: seg.chunks.join(", ") })
                        : undefined
                    }
                  >
                    {cpSlice(text, seg.start, seg.end, index)}
                  </span>
                </Fragment>
              );
            })}
          </div>
          {detail && selected !== null && (
            <dl
              className="grid gap-0.5 rounded-md bg-muted p-2 text-xs"
              aria-label={t("chunking.chunk.details", { n: selected })}
            >
              <dt className="font-medium">{t("chunking.chunk.marker", { n: selected })}</dt>
              <dd>{t("chunking.detail.range", { start: detail.start, end: detail.end })}</dd>
              <dd>{t("chunking.detail.tokens", { n: detail.token_count })}</dd>
              <dd>
                {t("chunking.detail.heading", {
                  path:
                    detail.heading_path && detail.heading_path.length > 0
                      ? detail.heading_path.join(" > ")
                      : t("chunking.detail.none"),
                })}
              </dd>
              <dd>
                {t("chunking.detail.parent", {
                  id: detail.parent_id ?? t("chunking.detail.none"),
                })}
              </dd>
            </dl>
          )}
        </>
      )}
    </section>
  );
}

export default function SpanColumns({
  text,
  results,
}: {
  text: string;
  results: readonly StrategyResult[];
}) {
  const { t } = useTranslation();
  const index = useMemo(() => makeCpIndex(text), [text]);
  const length = index.length - 1;
  return (
    <div className="flex flex-col gap-2">
      <p className="max-w-prose text-sm text-muted-foreground">{t("chunking.legend")}</p>
      <div
        className="flex flex-nowrap gap-3 overflow-x-auto pb-2 sm:flex-wrap sm:overflow-visible"
        role="group"
        aria-label={t("chunking.results.label")}
      >
        {results.map((result, i) => (
          <Column
            key={`${String(i)}-${result.technique_id}`}
            text={text}
            index={index}
            length={length}
            result={result}
          />
        ))}
      </div>
    </div>
  );
}
