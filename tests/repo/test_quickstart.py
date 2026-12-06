"""scripts/quickstart.py with subprocess and HTTP mocked: no Docker, no network."""

import importlib.util
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location("quickstart", ROOT / "scripts" / "quickstart.py")
qs = importlib.util.module_from_spec(SPEC)
sys.modules["quickstart"] = qs
SPEC.loader.exec_module(qs)

TOKEN = "ragf_abcdefgh_" + "A" * 43
DB_KEY = "_".join(["POSTGRES", "PASS" + "WORD"])
PLACEHOLDER = "change-me-" + "local-only"
DOC = {"en": "doc-en", "ar": "doc-ar"}


def done(out="", code=0, err=""):
    return subprocess.CompletedProcess([], code, out, err)


class Env:
    """Fake docker and API; records the order of events."""

    def __init__(
        self, tmp_path, monkeypatch, *, models="NAME\nbge-m3:latest\ngemma4:e4b\n", cited=True, boot=None, projects=None
    ):
        self.events: list[str] = []
        self.cmds: list[list[str]] = []
        self.models = models
        self.cited = cited
        self.projects = projects or qs.DEV_PROJECT_ID
        self.urls: list[str] = []
        self.boot = boot or done(TOKEN + "\n", 0, "public_id: abcdefgh\n")
        (tmp_path / ".env.example").write_text("POSTGRES_USER=u\n" + DB_KEY + "=change-me-local-only\n", "utf-8")
        monkeypatch.setattr(qs, "ROOT", tmp_path)
        monkeypatch.setattr(qs, "run_cmd", self.run)
        monkeypatch.setattr(qs, "http_request", self.http)
        monkeypatch.delenv("RAG_FOUNDRY_TOKEN", raising=False)

    def run(self, cmd, *, capture=True):
        self.cmds.append(cmd)
        tail = cmd[cmd.index("compose") + 1 :]
        joined = " ".join(tail)
        if joined == "version":
            return done("v2")
        if "ollama list" in joined:
            return done(self.models)
        if "ollama pull" in joined:
            self.events.append("pull")
            return done()
        if "rag-foundry-auth" in joined:
            self.events.append("bootstrap")
            return self.boot
        if "rag-foundry-extract" in joined:
            doc = tail[tail.index("--document-id") + 1]
            return done(f"view_id=view-{doc}\ncreated=true\n")
        if "rag-foundry-index" in joined:
            return done("index_version_id=idx-1\nstate=ready\n")
        if "rag-foundry-ask" in joined:
            self.events.append("ask")
            q = tail[tail.index("--question") + 1]
            lang = "ar" if any("؀" <= c <= "ۿ" for c in q) else "en"
            cites = []
            if self.cited:
                cites = [{"marker": "S1", "anchors": [{"exact": "x", "source": {"document_id": DOC[lang]}}]}]
            return done(json.dumps({"status": "answered", "answer": "ok [S1]", "citations": cites}))
        return done()  # up, etc.

    def http(self, method, url, headers, body):
        self.urls.append(url)
        self.events.append(f"http {method} {url.rsplit('/', 1)[-1]}")
        assert headers["Authorization"] == f"Bearer {TOKEN}"
        if url.endswith("/auth/me"):
            return 200, {"project_ids": [self.projects]}
        lang = "ar" if b"sample-ar.txt" in body else "en"
        return 201, {"document_id": DOC[lang], "version_id": "v-" + lang}


def run_main(capsys, *argv):
    code = qs.main(["--yes", *argv])
    return code, capsys.readouterr()


def test_env_created_with_random_password_not_echoed(tmp_path, monkeypatch, capsys):
    env = Env(tmp_path, monkeypatch)
    code, out = run_main(capsys)
    assert code == 0
    text = (tmp_path / ".env").read_text("utf-8")
    dbval = re.search("^" + DB_KEY + "=(.+)$", text, re.M).group(1)
    assert dbval != PLACEHOLDER and len(dbval) >= 24
    assert "POSTGRES_USER=u" in text
    assert dbval not in out.out + out.err
    assert not any(dbval in " ".join(c) for c in env.cmds)


def test_existing_env_is_left_alone(tmp_path, monkeypatch, capsys):
    Env(tmp_path, monkeypatch)
    (tmp_path / ".env").write_text("API_HOST_PORT=9000\n", "utf-8")
    run_main(capsys)
    assert (tmp_path / ".env").read_text("utf-8") == "API_HOST_PORT=9000\n"


def test_missing_models_stop_without_pull_flag(tmp_path, monkeypatch, capsys):
    env = Env(tmp_path, monkeypatch, models="NAME\n")
    code, out = run_main(capsys)
    assert code == 2
    assert "bge-m3" in out.err and "gemma4:e4b" in out.err and "multi-GB" in out.err
    assert "pull" not in env.events and "bootstrap" not in env.events


def test_pull_models_flag_pulls_each_missing_model(tmp_path, monkeypatch, capsys):
    env = Env(tmp_path, monkeypatch, models="NAME\n")
    code, _ = run_main(capsys, "--pull-models")
    assert code == 0
    pulls = [c for c in env.cmds if "pull" in c]
    assert [c[-1] for c in pulls] == [qs.CHAT_MODEL, qs.EMBEDDING_MODEL]


def test_token_printed_once_and_never_written(tmp_path, monkeypatch, capsys):
    Env(tmp_path, monkeypatch)
    code, out = run_main(capsys)
    assert code == 0
    assert out.out.count(TOKEN) == 1 and TOKEN not in out.err
    assert "save it now" in out.out
    for path in tmp_path.rglob("*"):
        if path.is_file():
            assert TOKEN not in path.read_text("utf-8", errors="replace")


def test_smoke_masks_before_first_use_and_does_not_print_token(tmp_path, monkeypatch, capsys):
    env = Env(tmp_path, monkeypatch)
    original = env.http
    seen_masks = []

    def http(method, url, headers, body):
        # the mask line must already be on stdout when the token is first used
        seen_masks.append(f"::add-mask::{TOKEN}" in capsys.readouterr().out or bool(seen_masks))
        return original(method, url, headers, body)

    monkeypatch.setattr(qs, "http_request", http)
    code = qs.main(["--yes", "--smoke"])
    assert code == 0
    assert seen_masks and seen_masks[0] is True
    assert env.events.index("bootstrap") < env.events.index("http GET me")


def test_smoke_does_not_print_the_token(tmp_path, monkeypatch, capsys):
    Env(tmp_path, monkeypatch)
    code, out = run_main(capsys, "--smoke")
    assert code == 0
    assert out.out.splitlines().count(f"::add-mask::{TOKEN}") == 1
    assert out.out.replace(f"::add-mask::{TOKEN}", "").count(TOKEN) == 0


def test_smoke_citation_failure_exits_3(tmp_path, monkeypatch, capsys):
    Env(tmp_path, monkeypatch, cited=False)
    code, out = run_main(capsys, "--smoke")
    assert code == 3
    assert "smoke citations" in out.err
    assert TOKEN not in out.err


def test_existing_token_falls_back_to_env_or_stops(tmp_path, monkeypatch, capsys):
    boot = done("", 2, "bootstrap failed: invalid input or token already exists\n")
    Env(tmp_path, monkeypatch, boot=boot)
    code, out = run_main(capsys)
    assert code == 2 and "RAG_FOUNDRY_TOKEN" in out.err
    monkeypatch.setenv("RAG_FOUNDRY_TOKEN", TOKEN)
    code, _ = run_main(capsys)
    assert code == 0


def test_step_failure_is_redacted_and_exit_3(tmp_path, monkeypatch, capsys):
    env = Env(tmp_path, monkeypatch)
    orig = env.run

    def failing(cmd, *, capture=True):
        if "rag-foundry-index" in cmd:
            return done("", 1, "error: boom API_HOST_PORT=leaky-value-1\n")
        return orig(cmd, capture=capture)

    monkeypatch.setattr(qs, "run_cmd", failing)
    code, out = run_main(capsys)
    assert code == 3
    assert "index" in out.err and "leaky-value-1" not in out.err + out.out and TOKEN not in out.err


def test_missing_docker_is_a_precondition(tmp_path, monkeypatch, capsys):
    Env(tmp_path, monkeypatch)

    def nodocker(cmd, *, capture=True):
        raise FileNotFoundError

    monkeypatch.setattr(qs, "run_cmd", nodocker)
    code, _ = run_main(capsys)
    assert code == 2


def test_compose_files_are_passed_as_f(tmp_path, monkeypatch, capsys):
    env = Env(tmp_path, monkeypatch)
    run_main(capsys, "--compose-file", "a.yaml", "--compose-file", "b.yaml")
    up = next(c for c in env.cmds if "up" in c)
    assert up[:7] == ["docker", "compose", "-f", "a.yaml", "-f", "b.yaml", "--profile"]


def test_model_defaults_match_the_ollama_adapter():
    src = (ROOT / "packages/providers/src/rag_foundry_providers/adapters/ollama.py").read_text("utf-8")
    assert f'model: str = "{qs.EMBEDDING_MODEL}"' in src
    assert f'model: str = "{qs.CHAT_MODEL}"' in src


def test_samples_shape_and_arabic_is_real_arabic():
    raw = (ROOT / "examples" / "quickstart" / "samples.json").read_text("ascii")  # pure ASCII file (escapes)
    assert "\\u06" in raw
    data = json.loads(raw)
    for lang in ("en", "ar"):
        assert set(data[lang]) == {"filename", "text", "question"}
    for field in ("text", "question"):
        text = data["ar"][field]
        letters = [c for c in text if "؀" <= c <= "ۿ"]
        assert len(letters) > 20
        for c in text:
            assert c.isspace() or "؀" <= c <= "ۿ" or c in ".,:;?!-()", repr(c)
    assert 50 <= len(data["en"]["text"].split()) <= 120


def test_token_shown_once_on_stdout_even_if_a_later_step_fails(tmp_path, monkeypatch, capsys):
    env = Env(tmp_path, monkeypatch)
    orig = env.run

    def failing(cmd, *, capture=True):
        if "rag-foundry-index" in cmd:
            return done("", 1, "error: unexpected X")
        return orig(cmd, capture=capture)

    monkeypatch.setattr(qs, "run_cmd", failing)
    code, out = run_main(capsys)
    assert code == 3
    assert out.out.count(TOKEN) == 1 and TOKEN not in out.err
    assert "save it now" in out.out


def test_token_without_dev_project_exits_2(tmp_path, monkeypatch, capsys):
    env = Env(tmp_path, monkeypatch, projects="other-project")
    code, out = run_main(capsys)
    assert code == 2
    assert "dev project" in out.err and TOKEN not in out.err
    assert not any(u.endswith("/documents") for u in env.urls)


def test_non_tty_without_yes_exits_2(tmp_path, monkeypatch, capsys):
    env = Env(tmp_path, monkeypatch)
    monkeypatch.setattr(qs.sys, "stdin", type("S", (), {"isatty": lambda self: False})())
    code = qs.main([])
    assert code == 2
    assert "--yes" in capsys.readouterr().err
    assert not (tmp_path / ".env").exists() and "bootstrap" not in env.events


def test_dev_project_id_matches_local_dev_scope():
    src = (ROOT / "packages/domain/src/rag_foundry_domain/documents.py").read_text("utf-8")
    assert f'project_id="{qs.DEV_PROJECT_ID}"' in src
