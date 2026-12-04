import type { components } from "../api/schema";

type Input = components["schemas"]["SourceAnchor-Input"];
type Anchor = Pick<Input, "block_id" | "text_range"> & {
  source: Pick<Input["source"], "document_id" | "document_version_id" | "extraction_view_id">;
};

export interface SourceLink {
  to: "/documents/$documentId/versions/$versionId";
  params: { documentId: string; versionId: string };
  search: { view: string; block: string; start?: number; end?: number };
}

/** Link target that opens the source inspector on the anchor's block (and range, when present). */
export function sourceLink(anchor: Anchor): SourceLink {
  const search: SourceLink["search"] = {
    view: anchor.source.extraction_view_id,
    block: anchor.block_id,
  };
  if (anchor.text_range) {
    search.start = anchor.text_range.start;
    search.end = anchor.text_range.end;
  }
  return {
    to: "/documents/$documentId/versions/$versionId",
    params: {
      documentId: anchor.source.document_id,
      versionId: anchor.source.document_version_id,
    },
    search,
  };
}
