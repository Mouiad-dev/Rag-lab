"""Export committed JSON Schemas: ``python -m rag_foundry_contracts.export <dir>``."""

import json
import sys
from pathlib import Path

from rag_foundry_contracts.bundle import BundleBlock, BundleDocument, BundleManifest
from rag_foundry_contracts.pipelines import RetrievalPipelineSpec
from rag_foundry_contracts.regions import AnchorRegionsRequest, AnchorRegionsResponse
from rag_foundry_contracts.resolve import AnchorResolveRequest, AnchorResolveResponse
from rag_foundry_contracts.run_events import RunEvent
from rag_foundry_contracts.runs import RunRequest, RunResponse
from rag_foundry_contracts.source import SourceAnchor


def schemas() -> dict[str, dict]:
    return {
        "source-anchor.v1.json": SourceAnchor.model_json_schema(),
        "anchor-resolve-request.v1.json": AnchorResolveRequest.model_json_schema(),
        "anchor-resolve-response.v1.json": AnchorResolveResponse.model_json_schema(),
        "anchor-regions-request.v1.json": AnchorRegionsRequest.model_json_schema(),
        "anchor-regions-response.v1.json": AnchorRegionsResponse.model_json_schema(),
        "run-request.v1.json": RunRequest.model_json_schema(),
        "run-response.v1.json": RunResponse.model_json_schema(),
        "run-event.v1.json": RunEvent.model_json_schema(),
        "retrieval-pipeline.v1.json": RetrievalPipelineSpec.model_json_schema(),
        "source-bundle-manifest.v1.json": BundleManifest.model_json_schema(),
        "source-bundle-document.v1.json": BundleDocument.model_json_schema(),
        "source-bundle-block.v1.json": BundleBlock.model_json_schema(),
    }


def render(schema: dict) -> str:
    return json.dumps(schema, sort_keys=True, indent=2, ensure_ascii=False) + "\n"


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print("usage: python -m rag_foundry_contracts.export <dir>", file=sys.stderr)
        return 2
    out = Path(argv[0])
    out.mkdir(parents=True, exist_ok=True)
    for name, schema in schemas().items():
        with (out / name).open("w", encoding="utf-8", newline="\n") as fh:
            fh.write(render(schema))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
