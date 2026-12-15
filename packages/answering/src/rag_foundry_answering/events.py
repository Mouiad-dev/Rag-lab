"""Answer-path events and the nonce-safe delta filter."""

import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

from rag_foundry_contracts.run_events import StageName
from rag_foundry_contracts.runs import Evidence

NONCE_LENGTH = 16


@dataclass(frozen=True)
class StageEvent:
    name: StageName
    phase: Literal["started", "finished", "failed"] | None = None
    elapsed_ms: int | None = None
    items_found: int | None = None
    items_kept: int | None = None
    files: int | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    model_profile_id: str | None = None
    cost_usd: Decimal | None = None


@dataclass(frozen=True)
class EvidenceEvent:
    evidence: tuple[Evidence, ...]


@dataclass(frozen=True)
class DeltaEvent:
    text: str


AnswerEvent = StageEvent | EvidenceEvent | DeltaEvent
AnswerSink = Callable[[AnswerEvent], Awaitable[None]]


class MarkerStreamFilter:
    """Incremental `normalize_nonce_markers`: no emitted piece contains the nonce.

    Joined output equals `normalize_nonce_markers(full, nonce)`, except that a nonce occurring outside the
    accepted marker form is dropped from the output (the service abstains with invalid_citation for it anyway).
    Any suffix that could still become a marker, or the start of the nonce, is held back until it resolves.
    At end of stream, `flush()` also drops a trailing unclosed marker ("[S", digits, space, nonce prefix) and a
    trailing bare nonce prefix of 8 or more characters, so the joined deltas can then differ from the final
    answer by those few characters (the final RunResponse is built from the raw text and is unaffected).
    """

    def __init__(self, nonce: str) -> None:
        if not re.fullmatch(r"[0-9a-f]{16}", nonce):
            raise ValueError("nonce must be 16 lowercase hexadecimal characters")
        self._nonce = nonce
        self._pattern = re.compile(rf"\[(S[1-9][0-9]?) {nonce}\]|{nonce}")
        self._partial = re.compile(
            r"\[(?:S(?:[1-9][0-9]?(?: (?:" + "|".join(nonce[:i] for i in range(NONCE_LENGTH + 1)) + r"))?)?)?\Z"
        )
        self._buffer = ""

    def _held_from(self, tail: str) -> int:
        for i in range(len(tail)):
            rest = tail[i:]
            if (rest[0] == "[" and self._partial.match(rest)) or (
                len(rest) < NONCE_LENGTH and self._nonce.startswith(rest)
            ):
                return i
        return len(tail)

    def feed(self, text: str) -> str:
        self._buffer += text
        out: list[str] = []
        end = 0
        for match in self._pattern.finditer(self._buffer):
            if (
                not match.group(1)
                and match.end() == len(self._buffer)
                and re.search(r"\[S[1-9][0-9]? \Z", self._buffer[end : match.start()])
            ):
                break  # a marker whose closing bracket has not arrived yet; hold it back whole
            out.append(self._buffer[end : match.start()])
            if match.group(1):
                out.append(f"[{match.group(1)}]")
            end = match.end()
        tail = self._buffer[end:]
        cut = self._held_from(tail)
        out.append(tail[:cut])
        self._buffer = tail[cut:]
        return "".join(out)

    def flush(self) -> str:
        """End of stream: release the held text, never any part of the nonce.

        Whole nonces are removed, an unclosed marker prefix ("[S1 " plus any partial nonce) is dropped, and a
        trailing partial nonce of 8 or more characters is dropped.
        """
        rest, self._buffer = self._buffer.replace(self._nonce, ""), ""
        unclosed = re.search(r"\[S(?:[1-9][0-9]?(?: [0-9a-f]*)?)?\Z", rest)
        if unclosed:
            rest = rest[: unclosed.start()]
        for size in range(NONCE_LENGTH - 1, 7, -1):
            if rest.endswith(self._nonce[:size]):
                return rest[:-size]
        return rest
