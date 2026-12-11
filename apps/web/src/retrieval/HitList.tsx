import { Link } from "@tanstack/react-router";
import { useTranslation } from "react-i18next";
import { Badge } from "@/components/ui/badge";
import type { components } from "../api/schema";

type Hit = components["schemas"]["PreviewHitView"];

// Retrieved text is untrusted: every value below is rendered as a React text node.
export default function HitList({ hits }: { hits: readonly Hit[] }) {
  const { t } = useTranslation();
  return (
    <div className="flex flex-col gap-2">
      <h3 className="text-base font-semibold">{t("retrieval.hits.title")}</h3>
      <p className="max-w-prose text-sm text-muted-foreground">{t("retrieval.hit.idNote")}</p>
      <ol className="hit-list flex flex-col gap-3">
        {hits.map((hit, index) => (
          <li
            key={`${hit.rank}-${hit.chunk_id}`}
            className={`hit flex flex-col gap-2 rounded-lg border p-3 ${
              index === 0 ? "border-primary/50" : ""
            }`}
          >
            <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
              <strong className="text-lg font-semibold">
                {t("retrieval.hit.rank", { rank: hit.rank })}
              </strong>
              <span className="text-sm font-medium">
                {t("retrieval.hit.score", { score: hit.score.toFixed(4) })}
              </span>
              <span className="text-xs text-muted-foreground">
                {t("retrieval.hit.view", { id: hit.extraction_view_id })}
              </span>
              <span className="text-xs text-muted-foreground">
                {t("retrieval.hit.range", { start: hit.start, end: hit.end })}
              </span>
            </div>
            <p
              data-testid="hit-text"
              dir="auto"
              className="max-w-prose text-base leading-7 break-words whitespace-pre-wrap"
            >
              {hit.text}
            </p>
            <section aria-label={t("retrieval.hit.components")} className="flex flex-col gap-1">
              <h4 className="text-xs font-medium text-muted-foreground">
                {t("retrieval.hit.components")}
              </h4>
              <ul className="flex flex-wrap gap-1.5">
                {hit.score_components.map((c, i) => {
                  const extras: string[] = [];
                  if (c.source != null)
                    extras.push(t("retrieval.hit.source", { source: c.source }));
                  if (c.source_rank != null)
                    extras.push(t("retrieval.hit.sourceRank", { rank: c.source_rank }));
                  if (c.term != null) extras.push(t("retrieval.hit.term", { term: c.term }));
                  return (
                    <li key={`${c.name}-${String(i)}`}>
                      <Badge variant="outline" className="h-auto whitespace-normal">
                        {t("retrieval.hit.component", { name: c.name, value: c.value.toFixed(4) })}
                        {extras.length > 0 ? ` (${extras.join(", ")})` : ""}
                      </Badge>
                    </li>
                  );
                })}
              </ul>
            </section>
            <section aria-label={t("retrieval.hit.anchors")} className="flex flex-col gap-1">
              <h4 className="text-xs font-medium text-muted-foreground">
                {t("retrieval.hit.anchors")}
              </h4>
              {hit.anchors.length === 0 && (
                <p className="text-sm text-muted-foreground">{t("retrieval.hit.noAnchors")}</p>
              )}
              <ul className="flex flex-col gap-2">
                {hit.anchors.map((a) => (
                  <li key={a.anchor_id} className="flex flex-col gap-0.5 text-sm">
                    {a.exact != null && (
                      <p>
                        {t("retrieval.hit.exact")} <q dir="auto">{a.exact}</q>
                      </p>
                    )}
                    {a.text_range != null && (
                      <p className="text-muted-foreground">
                        {t("retrieval.hit.anchorRange", {
                          start: a.text_range.start,
                          end: a.text_range.end,
                        })}
                      </p>
                    )}
                    <Link
                      to="/documents/$documentId/versions/$versionId"
                      params={{
                        documentId: a.source.document_id,
                        versionId: a.source.document_version_id,
                      }}
                      className="w-fit underline underline-offset-4"
                    >
                      {t("retrieval.hit.open")}
                    </Link>
                  </li>
                ))}
              </ul>
            </section>
          </li>
        ))}
      </ol>
    </div>
  );
}
