#!/usr/bin/env python3
"""One-command quickstart: fresh clone to a cited answer with local Ollama and no API keys.

    python scripts/quickstart.py [--pull-models] [--compose-file FILE ...] [--yes] [--smoke]

Standard library only. External commands run as argument lists without a shell.
The bootstrap token lives in memory only: it is never written to disk or logged, and it is printed once at the
end (not at all under --smoke, where a GitHub Actions mask line is emitted before first use). The generated
database password goes to .env (git-ignored) and is never printed. Output never contains environment values.

Exit codes: 0 ok, 2 precondition missing, 3 step failed.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import secrets
import subprocess
import sys
import urllib.error
import urllib.request
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SAMPLES = ROOT / "examples" / "quickstart" / "samples.json"

EXIT_OK = 0
EXIT_PRECONDITION = 2
EXIT_STEP = 3

# Defaults of packages/providers/.../adapters/ollama.py (a test keeps these in sync with that file).
CHAT_MODEL = "gemma4:e4b"
EMBEDDING_MODEL = "bge-m3"
MODELS = (CHAT_MODEL, EMBEDDING_MODEL)

# LOCAL_DEV_SCOPE.project_id (rag_foundry_domain.documents); a test keeps it in sync.
DEV_PROJECT_ID = "2d9e8f7a-6b5c-4a3d-8e2f-0c1b2a3d4e5f"

# Same shape as rag_foundry_api.tokens.TOKEN_RE; duplicated because this script is stdlib only.
TOKEN_RE = re.compile(r"^ragf_[a-z2-7]{8}_[A-Za-z0-9_-]{43}$")
_KV_RE = re.compile(r"\b[A-Za-z_][A-Za-z0-9_]*=\S+")  # drops anything that looks like KEY=value from error text


class StepError(Exception):
    def __init__(self, step: str, code: int, detail: str = "") -> None:
        super().__init__(step)
        self.step = step
        self.code = code
        self.detail = detail


class Quickstart:
    def __init__(self, args: argparse.Namespace) -> None:
        self.args = args
        self.secrets: list[str] = []  # values to redact from any printed error text
        self.token: str | None = None
        self.api_base = "http://127.0.0.1:8000"

    # ------------------------------------------------------------------ helpers

    def compose(self, *parts: str) -> list[str]:
        cmd = ["docker", "compose"]
        for path in self.args.compose_file:
            cmd += ["-f", path]
        return cmd + list(parts)

    def run(self, cmd: list[str], *, capture: bool = True) -> subprocess.CompletedProcess[str]:
        return run_cmd(cmd, capture=capture)

    def redact(self, text: str) -> str:
        for value in self.secrets:
            if value:
                text = text.replace(value, "***")
        text = _KV_RE.sub("***", text)
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        return (lines[-1] if lines else "")[:200]

    def fail(self, step: str, proc: subprocess.CompletedProcess[str]) -> StepError:
        return StepError(step, EXIT_STEP, self.redact(proc.stderr or ""))

    def step(self, name: str, cmd: list[str], *, capture: bool = True) -> subprocess.CompletedProcess[str]:
        print(f"[quickstart] {name}", flush=True)
        try:
            proc = self.run(cmd, capture=capture)
        except OSError as exc:
            raise StepError(name, EXIT_STEP, type(exc).__name__) from None
        if proc.returncode != 0:
            raise self.fail(name, proc)
        return proc

    # ------------------------------------------------------------------ steps

    def check_docker(self) -> None:
        try:
            proc = self.run(["docker", "compose", "version"])
        except OSError:
            raise StepError("docker compose", EXIT_PRECONDITION, "docker was not found on PATH") from None
        if proc.returncode != 0:
            raise StepError("docker compose", EXIT_PRECONDITION, "docker compose is not available")

    def confirm(self) -> None:
        if self.args.yes:
            return
        if not sys.stdin.isatty():
            raise StepError("confirm", EXIT_PRECONDITION, "not interactive; pass --yes to continue")
        answer = input("Start the local stack (builds the image, may write .env)? [y/N] ")
        if answer.strip().lower() not in ("y", "yes"):
            raise StepError("confirm", EXIT_PRECONDITION, "cancelled")

    def ensure_env(self) -> None:
        env_path = ROOT / ".env"
        if env_path.exists():
            return
        example = ROOT / ".env.example"
        if not example.exists():
            raise StepError(".env", EXIT_PRECONDITION, ".env.example is missing")
        password = secrets.token_urlsafe(24)  # URL-safe alphabet, as compose puts it in a URL
        self.secrets.append(password)
        lines = example.read_text(encoding="utf-8").splitlines()
        out = [f"POSTGRES_PASSWORD={password}" if line.startswith("POSTGRES_PASSWORD=") else line for line in lines]
        env_path.write_text("\n".join(out) + "\n", encoding="utf-8")
        print("[quickstart] created .env with a random database password (not shown)")

    def read_api_port(self) -> None:
        env_path = ROOT / ".env"
        port = "8000"
        if env_path.exists():
            for line in env_path.read_text(encoding="utf-8").splitlines():
                if line.startswith("API_HOST_PORT="):
                    value = line.split("=", 1)[1].strip()
                    if value.isdigit():
                        port = value
        self.api_base = f"http://127.0.0.1:{port}"

    def start_stack(self) -> None:
        # --smoke: a test stub from the override file replaces Ollama, so the real service is not started.
        profile = [] if self.args.smoke else ["--profile", "ollama"]
        self.step("start stack", self.compose(*profile, "up", "-d", "--build", "--wait"), capture=False)

    def ensure_models(self) -> None:
        if self.args.smoke:
            return  # no Ollama models in smoke mode: the stub answers instead
        proc = self.step("list models", self.compose("exec", "-T", "ollama", "ollama", "list"))
        present = {line.split()[0] for line in proc.stdout.splitlines()[1:] if line.split()}
        missing = [m for m in MODELS if m not in present and f"{m}:latest" not in present]
        if not missing:
            return
        if not self.args.pull_models:
            names = ", ".join(missing)
            raise StepError(
                "models",
                EXIT_PRECONDITION,
                f"missing Ollama models: {names}. They are a multi-GB download; "
                "re-run with --pull-models to fetch them.",
            )
        for model in missing:
            self.step(
                f"pull model {model}", self.compose("exec", "-T", "ollama", "ollama", "pull", model), capture=False
            )

    def obtain_token(self) -> None:
        print("[quickstart] bootstrap admin token", flush=True)
        try:
            proc = self.run(self.compose("run", "--rm", "-T", "api", "rag-foundry-auth", "bootstrap"))
        except OSError as exc:
            raise StepError("bootstrap", EXIT_STEP, type(exc).__name__) from None
        token = None
        if proc.returncode == 0:
            for line in proc.stdout.splitlines():
                if TOKEN_RE.fullmatch(line.strip()):
                    token = line.strip()
        elif proc.returncode == 2:  # the CLI's code for "invalid input or token already exists"
            env_token = _env_token()
            if env_token and TOKEN_RE.fullmatch(env_token):
                token = env_token
            else:
                raise StepError(
                    "bootstrap",
                    EXIT_PRECONDITION,
                    "an admin token already exists. Set RAG_FOUNDRY_TOKEN to a valid token and re-run.",
                )
        else:
            raise self.fail("bootstrap", proc)
        if token is None:
            raise StepError("bootstrap", EXIT_STEP, "no token found in the bootstrap output")
        self.token = token
        self.secrets.append(token)
        if self.args.smoke:
            print(f"::add-mask::{token}", flush=True)  # before any use of the token
        elif proc.returncode == 0:
            # Shown right away: a later step may fail, and a rerun cannot bootstrap a second time.
            print()
            print("Your admin token (shown once, save it now):")
            print(token, flush=True)

    def api(self, method: str, path: str, *, body: bytes | None = None, content_type: str | None = None):
        assert self.token is not None
        headers = {"Authorization": f"Bearer {self.token}"}
        if content_type:
            headers["Content-Type"] = content_type
        return http_request(method, self.api_base + path, headers, body)

    def whoami(self) -> str:
        print("[quickstart] check token", flush=True)
        status, data = self.api("GET", "/api/v1/auth/me")
        projects = data.get("project_ids") if isinstance(data, dict) else None
        if status != 200 or not projects:
            raise StepError("check token", EXIT_STEP, f"auth check returned HTTP {status}")
        # The extract/index/ask CLIs always run in the local dev scope, so upload to that project only.
        if DEV_PROJECT_ID not in projects:
            raise StepError(
                "check token",
                EXIT_PRECONDITION,
                "the token has no access to the local dev project the CLIs use. "
                "Use a token from `rag-foundry-auth bootstrap` with default settings.",
            )
        return DEV_PROJECT_ID

    def upload(self, project_id: str, lang: str, sample: dict) -> dict:
        print(f"[quickstart] upload {lang} sample", flush=True)
        body, content_type = multipart_file(sample["filename"], sample["text"].encode("utf-8"))
        status, data = self.api(
            "POST", f"/api/v1/projects/{project_id}/documents", body=body, content_type=content_type
        )
        if status not in (200, 201) or not isinstance(data, dict) or "document_id" not in data:
            raise StepError(f"upload {lang}", EXIT_STEP, f"upload returned HTTP {status}")
        return data

    def worker_cli(self, name: str, *cli: str) -> str:
        # The api service is used (not worker): it has the objects volume read-write, which the CLIs may need,
        # and it carries the same database URL and Ollama URL. --no-deps avoids restarting the stack.
        cmd = self.compose("run", "--rm", "-T", "--no-deps", "api", *cli)
        return self.step(name, cmd).stdout

    def extract(self, lang: str, uploaded: dict) -> str:
        out = self.worker_cli(
            f"extract {lang}",
            "rag-foundry-extract",
            "--document-id",
            uploaded["document_id"],
            "--version-id",
            uploaded["version_id"],
        )
        view_id = _field(out, "view_id")
        if not view_id:
            raise StepError(f"extract {lang}", EXIT_STEP, "no view_id in the output")
        return view_id

    def index(self, view_ids: list[str]) -> str:
        cli = ["rag-foundry-index", "build"]
        for view_id in view_ids:
            cli += ["--view-id", view_id]
        out = self.worker_cli("index", *cli)
        version_id = _field(out, "index_version_id")
        if not version_id:
            raise StepError("index", EXIT_STEP, "no index_version_id in the output")
        return version_id

    def ask(self, lang: str, question: str, index_version_id: str, document_id: str) -> bool:
        out = self.worker_cli(
            f"ask {lang}", "rag-foundry-ask", "--question", question, "--index-version-id", index_version_id
        )
        try:
            response = json.loads(out)
        except ValueError:
            raise StepError(f"ask {lang}", EXIT_STEP, "the answer was not valid JSON") from None
        cited = cited_documents(response)
        print(f"\n[{lang}] Q: {question}")
        print(f"[{lang}] A: {response.get('answer')}")
        for item in response.get("citations") or []:
            for anchor in item.get("anchors") or []:
                exact = (anchor.get("exact") or "")[:120]
                print(f"[{lang}] {item.get('marker')}: {exact}")
        return response.get("status") == "answered" and document_id in cited

    # ------------------------------------------------------------------ flow

    def execute(self) -> int:
        samples = json.loads(SAMPLES.read_text(encoding="utf-8"))
        self.check_docker()
        self.confirm()
        self.ensure_env()
        self.read_api_port()
        self.start_stack()
        self.ensure_models()
        self.obtain_token()
        project_id = self.whoami()
        uploaded = {lang: self.upload(project_id, lang, samples[lang]) for lang in ("en", "ar")}
        views = {lang: self.extract(lang, uploaded[lang]) for lang in ("en", "ar")}
        index_version_id = self.index([views["en"], views["ar"]])
        grounded = {}
        for lang in ("en", "ar"):
            grounded[lang] = self.ask(lang, samples[lang]["question"], index_version_id, uploaded[lang]["document_id"])
        if self.args.smoke:
            bad = [lang for lang, ok in grounded.items() if not ok]
            if bad:
                raise StepError(
                    "smoke citations", EXIT_STEP, f"no citation to the uploaded document for: {','.join(bad)}"
                )
            print("[quickstart] smoke ok")
        else:
            for lang, ok in grounded.items():
                if not ok:
                    print(f"[quickstart] note: the {lang} answer had no citation to its uploaded document")
        return EXIT_OK


# ---------------------------------------------------------------------- module-level seams (mocked in tests)


def run_cmd(cmd: list[str], *, capture: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603 - argument list, no shell
        cmd,
        cwd=ROOT,
        capture_output=capture,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        stdin=subprocess.DEVNULL,
    )


def http_request(method: str, url: str, headers: dict[str, str], body: bytes | None) -> tuple[int, object]:
    req = urllib.request.Request(url, data=body, method=method, headers=headers)  # noqa: S310 - loopback http
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:  # noqa: S310
            status, raw = resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        status, raw = exc.code, exc.read()
    except (urllib.error.URLError, OSError):
        return 0, None
    try:
        return status, json.loads(raw)
    except ValueError:
        return status, None


def multipart_file(filename: str, data: bytes) -> tuple[bytes, str]:
    boundary = uuid.uuid4().hex
    head = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="file"; filename="{filename}"\r\n'
        "Content-Type: text/plain\r\n\r\n"
    ).encode("ascii")
    return head + data + f"\r\n--{boundary}--\r\n".encode("ascii"), f"multipart/form-data; boundary={boundary}"


def _env_token() -> str | None:
    value = os.environ.get("RAG_FOUNDRY_TOKEN")
    return value.strip() if value else None


def _field(output: str, key: str) -> str | None:
    for line in output.splitlines():
        if line.startswith(f"{key}="):
            return line.split("=", 1)[1].strip() or None
    return None


def cited_documents(response: dict) -> set[str]:
    found: set[str] = set()
    for item in response.get("citations") or []:
        for anchor in item.get("anchors") or []:
            doc = (anchor.get("source") or {}).get("document_id")
            if doc:
                found.add(doc)
    return found


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Fresh clone to a cited answer with local Ollama and no keys.")
    parser.add_argument("--pull-models", action="store_true", help="download the two Ollama models (multi-GB)")
    parser.add_argument("--compose-file", action="append", default=[], metavar="FILE", help="repeatable; passed as -f")
    parser.add_argument("--yes", action="store_true", help="do not ask for confirmation")
    parser.add_argument("--smoke", action="store_true", help="CI mode: mask the token, fail without citations")
    args = parser.parse_args(argv)
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    except (AttributeError, ValueError):
        pass
    qs = Quickstart(args)
    try:
        return qs.execute()
    except StepError as exc:
        label = "precondition missing" if exc.code == EXIT_PRECONDITION else "step failed"
        print(f"[quickstart] {label}: {exc.step}" + (f": {exc.detail}" if exc.detail else ""), file=sys.stderr)
        return exc.code


if __name__ == "__main__":
    sys.exit(main())
