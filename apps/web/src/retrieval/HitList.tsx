import { Link } from "@tanstack/react-router";
import { useTranslation } from "react-i18next";
import type { components } from "../api/schema";

type Hit = components["schemas"]["PreviewHitView"];

// Retrieved text is untrusted: every value below is rendered as a React text node.
export default function HitList({ hits }: { hits: readonly Hit[] }) {
  const { t } = useTranslation();
  return (
    <div>
      <h4>{t("retrieval.hits.title")}</h4>
      <p>{t("retrieval.hit.idNote")}</p>
      <ol className="hit-list">
        {hits.map((hit) => (
          <li key={`${hit.rank}-${hit.chunk_id}`} className="hit">
            <p>
              <strong>{t("retrieval.hit.rank", { rank: hit.rank })}</strong>{" "}
              <span>{t("retrieval.hit.score", { score: hit.score.toFixed(4) })}</span>{" "}
              <span>{t("retrieval.hit.view", { id: hit.extraction_view_id })}</span>{" "}
              <span>{t("retrieval.hit.range", { start: hit.start, end: hit.end })}</span>
            </p>
            <p data-testid="hit-text" dir="auto">
              {hit.text}
            </p>
            <p>{t("retrieval.hit.components")}</p>
            <ul>
              {hit.score_components.map((c, i) => {
                const extras: string[] = [];
                if (c.source != null) extras.push(t("retrieval.hit.source", { source: c.source }));
                if (c.source_rank != null)
                  extras.push(t("retrieval.hit.sourceRank", { rank: c.source_rank }));
                if (c.term != null) extras.push(t("retrieval.hit.term", { term: c.term }));
                return (
                  <li key={`${c.name}-${String(i)}`}>
                    {t("retrieval.hit.component", { name: c.name, value: c.value.toFixed(4) })}
                    {extras.length > 0 ? ` (${extras.join(", ")})` : ""}
                  </li>
                );
              })}
            </ul>
            <p>{t("retrieval.hit.anchors")}</p>
            {hit.anchors.length === 0 && <p>{t("retrieval.hit.noAnchors")}</p>}
            <ul>
              {hit.anchors.map((a) => (
                <li key={a.anchor_id}>
                  {a.exact != null && (
                    <p>
                      {t("retrieval.hit.exact")} <q dir="auto">{a.exact}</q>
                    </p>
                  )}
                  {a.text_range != null && (
                    <p>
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
                  >
                    {t("retrieval.hit.open")}
                  </Link>
                </li>
              ))}
            </ul>
          </li>
        ))}
      </ol>
    </div>
  );
}
