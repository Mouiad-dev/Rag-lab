#!/usr/bin/env python3
"""Export the API OpenAPI document without starting the application lifespan."""

from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for source_root in (
    ROOT / "apps" / "api" / "src",
    ROOT / "packages" / "core" / "src",
    ROOT / "packages" / "domain" / "src",
):
    sys.path.insert(0, str(source_root))

if importlib.util.find_spec("fastapi") is None or importlib.util.find_spec("uvicorn") is None:
    # No self-restart: a broken venv would restart forever. Ask for the workspace environment instead.
    print("FAIL: API dependencies missing; run: uv run python scripts/export_openapi.py", file=sys.stderr)
    raise SystemExit(2)

from rag_foundry_api.main import create_app  # noqa: E402
from rag_foundry_core.settings import Settings  # noqa: E402

OUT = ROOT / "apps" / "api" / "openapi.json"


def render() -> str:
    """Return the deterministic OpenAPI document using isolated settings."""
    settings = Settings(
        environment="dev",
        log_level="INFO",
        api_host="127.0.0.1",
        api_port=8000,
        worker_poll_seconds=5.0,
        ollama_base_url="http://127.0.0.1:11434",
        object_store_root=Path("var/objects"),
        max_upload_bytes=100 * 1024 * 1024,
        provider_namespace="rag-foundry-local",
        runtime_config_path=None,
        scout_config_path=None,
        providers_config_path=None,
        scout_schedule_enabled=True,
        techniques_catalogue_path=None,
        database_url=None,
        job_engine="postgres",
        temporal_address=None,
        _env_file=None,
    )
    document = create_app(settings).openapi()
    return json.dumps(document, indent=2, sort_keys=True, ensure_ascii=True) + "\n"


def check(path: Path = OUT) -> int:
    """Return zero when path matches the rendered document, otherwise one."""
    expected = render()
    current = path.read_text(encoding="utf-8") if path.exists() else ""
    try:
        display_path = path.resolve().relative_to(ROOT).as_posix()
    except ValueError:
        display_path = str(path)
    if current != expected:
        print(f"FAIL: {display_path} is stale; run uv run python scripts/export_openapi.py")
        return 1
    print(f"PASS: {display_path} is up to date")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Export or check the API OpenAPI document.")
    parser.add_argument("--check", action="store_true", help="fail if the committed document is stale")
    args = parser.parse_args()
    if args.check:
        return check()

    OUT.parent.mkdir(parents=True, exist_ok=True)
    with OUT.open("w", encoding="utf-8", newline="\n") as output:
        output.write(render())
    print(f"Wrote {OUT.relative_to(ROOT).as_posix()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
