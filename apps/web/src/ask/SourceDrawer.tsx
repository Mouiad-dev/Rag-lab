import { useState, type ReactNode, type RefObject } from "react";
import { useQuery } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { XIcon } from "lucide-react";
import { useTranslation } from "react-i18next";
import { Button } from "@/components/ui/button";
import {
  Sheet,
  SheetClose,
  SheetContent,
  SheetDescription,
  SheetTitle,
} from "@/components/ui/sheet";
import type { ApiClient } from "../api/client.ts";
import type { components } from "../api/schema";
import { PROJECT_ID } from "../config.ts";
import { sourceLink } from "../documents/sourceLink.ts";

type Citation = components["schemas"]["Citation"];
type Anchor = components["schemas"]["SourceAnchor-Output"];
type ViewDetail = components["schemas"]["ViewDetail"];

export interface SourceDrawerProps {
  client: ApiClient;
  citation: Citation | null;
  number: number;
  total: number;
  onClose: () => void;
  returnFocus: RefObject<HTMLElement | null>;
}

const MARK_CLASS = "rounded-sm bg-success-soft px-0.5 text-success-soft-foreground";

class ViewTooLargeError extends Error {}

function pageOf(anchor: Anchor): string | null {
  if (anchor.page_label) return anchor.page_label;
  if (anchor.page_index !== null && anchor.page_index !== undefined) {
    return String(anchor.page_index + 1);
  }
  return null;
}

interface Piece {
  key: string;
  heading: string | null;
  before: string;
  marked: string | null;
  after: string;
  unmarkable: boolean;
}

/** Offsets are code points: the canonical text is split once, never searched. */
function buildPieces(view: ViewDetail, anchors: Anchor[]): Piece[] {
  const points = Array.from(view.canonical_text);
  const rows: { ordinal: number; piece: Piece }[] = [];
  anchors.forEach((a, i) => {
    const block = view.blocks.find((b) => b.block_id === a.block_id);
    const key = `${a.anchor_id}:${String(i)}`;
    const textLen = points.length;
    const goodBlock =
      block !== undefined &&
      Number.isInteger(block.start) &&
      Number.isInteger(block.end) &&
      block.start >= 0 &&
      block.start <= block.end &&
      block.end <= textLen;
    if (!block || !goodBlock) {
      rows.push({
        ordinal: Number.MAX_SAFE_INTEGER,
        piece: {
          key,
          heading: null,
          before: a.exact ?? "",
          marked: null,
          after: "",
          unmarkable: true,
        },
      });
      return;
    }
    const chars = points.slice(block.start, block.end);
    const path = block.section_path.length > 0 ? block.section_path : a.section_path;
    const heading = path.length > 0 ? (path[path.length - 1] ?? null) : null;
    const range = a.text_range;
    if (
      range !== null &&
      range !== undefined &&
      Number.isInteger(range.start) &&
      Number.isInteger(range.end) &&
      range.start >= 0 &&
      range.start < range.end &&
      range.end <= chars.length
    ) {
      rows.push({
        ordinal: block.ordinal,
        piece: {
          key,
          heading,
          before: chars.slice(0, range.start).join(""),
          marked: chars.slice(range.start, range.end).join(""),
          after: chars.slice(range.end).join(""),
          unmarkable: false,
        },
      });
    } else {
      rows.push({
        ordinal: block.ordinal,
        piece: { key, heading, before: chars.join(""), marked: null, after: "", unmarkable: true },
      });
    }
  });
  rows.sort((x, y) => x.ordinal - y.ordinal);
  return rows.map((r) => r.piece);
}

function DrawerBody({
  client,
  citation,
  number,
  total,
}: {
  client: ApiClient;
  citation: Citation;
  number: number;
  total: number;
}) {
  const { t } = useTranslation();
  const first = citation.anchors[0];
  const viewId = first?.source.extraction_view_id ?? "";
  const documentId = first?.source.document_id ?? "";
  const versionId = first?.source.document_version_id ?? "";

  const view = useQuery({
    queryKey: ["source-view", PROJECT_ID, viewId],
    enabled: first !== undefined,
    retry: false,
    queryFn: async () => {
      const { data, error, response } = await client.GET(
        "/api/v1/projects/{project_id}/views/{view_id}",
        { params: { path: { project_id: PROJECT_ID, view_id: viewId } } },
      );
      if (response.status === 413) throw new ViewTooLargeError("view_too_large");
      if (error || !data) throw new Error("view_request_failed");
      return data;
    },
  });

  const versions = useQuery({
    queryKey: ["versions", PROJECT_ID, documentId],
    enabled: first !== undefined,
    retry: false,
    queryFn: async () => {
      const { data, error } = await client.GET(
        "/api/v1/projects/{project_id}/documents/{document_id}/versions",
        { params: { path: { project_id: PROJECT_ID, document_id: documentId } } },
      );
      if (error || !data) throw new Error("versions_request_failed");
      return data;
    },
  });

  if (!first) return null;

  const fileName =
    versions.data?.find((v) => v.version_id === versionId)?.original_filename ??
    t("ask.source.file");
  const page = pageOf(first);
  const title =
    page === null ? fileName : `${fileName} \u00b7 ${t("ask.source.page", { p: page })}`;
  const sameView = citation.anchors.filter((a) => a.source.extraction_view_id === viewId);
  const link = sourceLink(first);

  let passage: ReactNode;
  let note: string | null = null;
  let noteExtra: string | null = null;
  if (view.isPending) {
    passage = <p role="status">{t("ask.source.loading")}</p>;
  } else if (view.data) {
    const pieces = buildPieces(view.data, sameView);
    if (pieces.some((p) => p.unmarkable)) note = t("ask.source.mark_failed");
    const shown = pieces.filter(
      (p) => p.heading !== null || p.before !== "" || p.marked !== null || p.after !== "",
    );
    passage = shown.map((p) => (
      <div key={p.key} className="mb-3 last:mb-0">
        {p.heading !== null && (
          <p dir="auto" className="font-extrabold text-foreground">
            {p.heading}
          </p>
        )}
        <p dir="auto" className="whitespace-pre-wrap">
          {p.before}
          {p.marked !== null && <mark className={MARK_CLASS}>{p.marked}</mark>}
          {p.after}
        </p>
      </div>
    ));
  } else {
    note = t("ask.source.load_failed");
    if (sameView.some((a) => a.exact === null || a.exact === undefined)) {
      noteExtra = t("ask.source.mark_failed");
    }
    passage = sameView
      .filter((a) => a.exact !== null && a.exact !== undefined)
      .map((a, i) => (
        <p
          key={`${a.anchor_id}:${String(i)}`}
          dir="auto"
          className="mb-3 whitespace-pre-wrap last:mb-0"
        >
          <mark className={MARK_CLASS}>{a.exact}</mark>
        </p>
      ));
  }

  return (
    <>
      <div className="flex items-start justify-between gap-4">
        <div className="flex min-w-0 flex-col gap-1">
          <span className="text-[13px] font-bold text-primary">
            {t("ask.source.count", { n: number, total })}
          </span>
          <SheetTitle dir="auto" className="text-xl font-extrabold break-words">
            {title}
          </SheetTitle>
        </div>
        <SheetClose asChild>
          <Button
            variant="ghost"
            className="size-11 shrink-0 rounded-full bg-background"
            aria-label={t("ask.source.close")}
          >
            <XIcon aria-hidden="true" />
          </Button>
        </SheetClose>
      </div>
      <div className="rounded-[14px] bg-background p-[18px] text-base leading-relaxed text-secondary-foreground">
        {passage}
      </div>
      {[note, noteExtra].map(
        (n) =>
          n !== null && (
            <p key={n} role="status" className="text-sm text-muted-foreground">
              {n}
            </p>
          ),
      )}
      <div>
        <Link
          to={link.to}
          params={link.params}
          search={link.search}
          className="text-sm font-semibold text-primary underline-offset-4 hover:underline"
        >
          {t("ask.source.open_file")}
        </Link>
      </div>
    </>
  );
}

interface Shown {
  citation: Citation;
  number: number;
  total: number;
}

export default function SourceDrawer({
  client,
  citation,
  number,
  total,
  onClose,
  returnFocus,
}: SourceDrawerProps) {
  // Keep the last citation so the sheet does not slide out empty while it closes.
  const [last, setLast] = useState<Shown | null>(null);
  if (
    citation !== null &&
    (last?.citation !== citation || last.number !== number || last.total !== total)
  ) {
    setLast({ citation, number, total });
  }
  const shown: Shown | null = citation !== null ? { citation, number, total } : last;
  return (
    <Sheet
      open={citation !== null}
      onOpenChange={(open) => {
        if (!open) onClose();
      }}
    >
      <SheetContent
        side="bottom"
        showCloseButton={false}
        aria-describedby={undefined}
        className="mx-auto w-full max-w-[900px] gap-3 rounded-t-[24px] px-7 pt-[18px] pb-7 motion-reduce:animate-none! motion-reduce:transition-none!"
        onCloseAutoFocus={(e) => {
          e.preventDefault();
          returnFocus.current?.focus();
        }}
      >
        <SheetDescription className="sr-only" />
        {shown !== null && (
          <DrawerBody
            client={client}
            citation={shown.citation}
            number={shown.number}
            total={shown.total}
          />
        )}
      </SheetContent>
    </Sheet>
  );
}
