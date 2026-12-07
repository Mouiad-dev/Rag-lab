"""Test stub that speaks a tiny part of the Ollama HTTP API. It is not a model.

Used only by compose.smoke.yaml (CI plumbing check of the quickstart path); never part of the default
stack or any product path. Answers are copied from the supplied evidence, so a passing smoke says nothing
about answer quality: fake model, not a quality signal.

Endpoints: GET /api/tags, POST /api/embed, POST /api/chat. Every response carries the model name
"smoke-fake". Standard library only. Embeddings are hashed bag-of-words vectors (1024 dims, the bge-m3
size), L2-normalised, so overlapping texts score higher; this is deterministic, not semantic. A shared
constant component keeps every cosine at or above COMMON_WEIGHT**2, so the app's low-score gate (0.45 for
bge-m3) does not trip on short questions; the smoke therefore does not exercise that gate.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MODEL_NAME = "smoke-fake"
EMBEDDING_DIM = 1024
MAX_BODY = 8 * 1024 * 1024
COMMON_WEIGHT = 0.8  # of the unit vector; the bag-of-words part gets sqrt(1 - 0.8**2) = 0.6

_WORD = re.compile(r"\w+", re.UNICODE)
_EVIDENCE = re.compile(r"<<<EVIDENCE (S[1-9][0-9]?) [0-9a-f]{16}>>>\n(.*?)\n<<<END S[1-9][0-9]? [0-9a-f]{16}>>>", re.S)
_SENTENCE_END = re.compile("(?<=[.!?؟۔])\\s+")


def embed_text(text: str) -> list[float]:
    vec = [0.0] * EMBEDDING_DIM
    words = _WORD.findall(text.lower()) or [""]
    for word in words:
        digest = hashlib.sha256(word.encode("utf-8")).digest()
        vec[int.from_bytes(digest[:4], "big") % EMBEDDING_DIM] += 1.0
    norm = math.sqrt(sum(v * v for v in vec))
    bow_weight = math.sqrt(1.0 - COMMON_WEIGHT**2)
    out = [bow_weight * v / norm for v in vec]
    out[0] += COMMON_WEIGHT  # unit-length constant direction shared by all texts (dimension 0)
    norm = math.sqrt(sum(v * v for v in out))
    return [v / norm for v in out]


def answer_for(messages: list[dict]) -> str:
    """One sentence copied from the first evidence block, followed by that block's marker."""
    user = next((m.get("content", "") for m in reversed(messages) if m.get("role") == "user"), "")
    match = _EVIDENCE.search(user if isinstance(user, str) else "")
    if match is None:
        return "No evidence was supplied to the smoke stub."
    marker, text = match.group(1), match.group(2).strip()
    sentence = _SENTENCE_END.split(text, maxsplit=1)[0].strip()
    return f"{sentence} [{marker}]"


class Handler(BaseHTTPRequestHandler):
    server_version = "smoke-fake"

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002 - base signature; no request logging
        return

    def _send(self, status: int, body: dict) -> None:
        raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _json_body(self) -> dict | None:
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            return None
        if not 0 < length <= MAX_BODY:
            return None
        try:
            body = json.loads(self.rfile.read(length))
        except ValueError:
            return None
        return body if isinstance(body, dict) else None

    def do_GET(self) -> None:  # noqa: N802
        if self.path == "/api/tags":
            self._send(200, {"models": [{"name": MODEL_NAME, "model": MODEL_NAME}]})
        else:
            self._send(404, {"error": "not found", "model": MODEL_NAME})

    def do_POST(self) -> None:  # noqa: N802
        body = self._json_body()
        if body is None:
            self._send(400, {"error": "bad request", "model": MODEL_NAME})
        elif self.path == "/api/embed":
            raw = body.get("input")
            texts = [raw] if isinstance(raw, str) else raw
            if not isinstance(texts, list) or not all(isinstance(t, str) for t in texts):
                self._send(400, {"error": "bad input", "model": MODEL_NAME})
                return
            self._send(
                200,
                {
                    "model": MODEL_NAME,
                    "embeddings": [embed_text(t) for t in texts],
                    "prompt_eval_count": sum(len(t.split()) for t in texts),
                },
            )
        elif self.path == "/api/chat":
            messages = body.get("messages")
            if not isinstance(messages, list):
                self._send(400, {"error": "bad messages", "model": MODEL_NAME})
                return
            text = answer_for([m for m in messages if isinstance(m, dict)])
            self._send(
                200,
                {
                    "model": MODEL_NAME,
                    "message": {"role": "assistant", "content": text},
                    "done": True,
                    "done_reason": "stop",
                },
            )
        else:
            self._send(404, {"error": "not found", "model": MODEL_NAME})


def make_server(host: str, port: int) -> ThreadingHTTPServer:
    return ThreadingHTTPServer((host, port), Handler)


def main() -> int:
    # Binds all interfaces on purpose: this runs only inside the smoke compose container, with no host port.
    server = make_server("0.0.0.0", 11434)  # noqa: S104
    print("fake ollama stub (test only, not a model) listening on :11434", file=sys.stderr, flush=True)
    server.serve_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main())
