import { expect, test } from "vitest";
import { sourceLink } from "./sourceLink.ts";

const source = {
  document_id: "d1",
  document_version_id: "v1",
  extraction_view_id: "w1",
};

test("sourceLink carries view, block and the text range", () => {
  const link = sourceLink({
    block_id: "b2",
    text_range: { start: 2, end: 6 },
    source,
  });
  expect(link.to).toBe("/documents/$documentId/versions/$versionId");
  expect(link.params).toEqual({ documentId: "d1", versionId: "v1" });
  expect(link.search).toEqual({ view: "w1", block: "b2", start: 2, end: 6 });
});

test("sourceLink without text_range still carries the block", () => {
  const link = sourceLink({ block_id: "b1", source });
  expect(link.search).toEqual({ view: "w1", block: "b1" });
  expect("start" in link.search).toBe(false);
});

test("sourceLink with a null text_range omits start and end", () => {
  const link = sourceLink({
    block_id: "b1",
    text_range: null,
    source,
  });
  expect(link.search).toEqual({ view: "w1", block: "b1" });
});
