"""The 17 user controls: registry, strict validation, precedence and mapping (ADR-0037)."""

from __future__ import annotations

import copy
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from types import MappingProxyType
from typing import Literal, Protocol

from rag_foundry_domain.documents import Scope
from rag_foundry_domain.errors import ControlsError
from rag_foundry_domain.runtime_settings import AnswerSettings, RunSettings, RunSnapshot

Kind = Literal["switch", "choice", "money"]
Applies = Literal["ask", "tests_only", "next_index"]
Source = Literal["default", "unset", "project", "user"]

MONEY_PATTERN = re.compile(r"^(0|[1-9][0-9]{0,3})(\.[0-9]{1,6})?$")
OVERLAP_DIVISOR = 4


@dataclass(frozen=True)
class ControlSpec:
    control_id: str
    group: str
    kind: Kind
    default: bool | str | None
    applies: Applies
    config_path: str | None
    choices: Mapping[str, object] = field(default_factory=dict)
    project_only: bool = False
    max_value: Decimal | None = None


def _spec(*args, choices: dict[str, object] | None = None, **kwargs) -> ControlSpec:
    return ControlSpec(*args, choices=MappingProxyType(dict(choices or {})), **kwargs)


_SPECS: tuple[ControlSpec, ...] = (
    _spec("paid_models", "money", "switch", False, "ask", "experiment.budget.paid_calls_enabled"),
    _spec(
        "max_cost_per_question_usd",
        "money",
        "money",
        "0",
        "ask",
        "experiment.budget.max_api_cost_usd",
        max_value=Decimal("10"),
    ),
    _spec(
        "max_cost_per_month_usd",
        "money",
        "money",
        "0",
        "ask",
        None,
        project_only=True,
        max_value=Decimal("1000"),
    ),
    _spec(
        "send_file_text_online",
        "privacy",
        "switch",
        False,
        "ask",
        "pipeline.privacy.send_document_text_to_remote_provider",
    ),
    _spec("web_fallback", "privacy", "switch", False, "tests_only", "pipeline.privacy.web_fallback"),
    _spec(
        "keep_file_text_in_logs",
        "privacy",
        "switch",
        False,
        "tests_only",
        "pipeline.privacy.trace_raw_source_text",
        project_only=True,
    ),
    _spec("always_cite", "answers", "switch", True, "tests_only", "pipeline.generation.require_citations"),
    _spec("allow_dont_know", "answers", "switch", True, "tests_only", "pipeline.generation.allow_abstention"),
    _spec(
        "creativity",
        "answers",
        "choice",
        None,
        "ask",
        "pipeline.generation.temperature",
        choices={"exact": 0.0, "a_little": 0.3, "more": 0.7},
    ),
    _spec(
        "sources_to_read",
        "answers",
        "choice",
        None,
        "ask",
        "pipeline.retrieval.final_k",
        choices={"3": 3, "5": 5, "8": 8},
    ),
    _spec(
        "search_by",
        "search",
        "choice",
        "meaning",
        "tests_only",
        "pipeline.retrieval.branches",
        choices={"meaning": "meaning", "words": "words", "both": "both"},
    ),
    _spec("check_again", "search", "switch", False, "tests_only", "pipeline.retrieval.reranker"),
    _spec(
        "look_again",
        "search",
        "choice",
        "0",
        "tests_only",
        "pipeline.workflow.max_retrieval_rounds",
        choices={"0": 0, "1": 1, "2": 2},
    ),
    _spec(
        "max_wait",
        "speed",
        "choice",
        None,
        "ask",
        "experiment.budget.max_case_seconds",
        choices={"30": 30, "60": 60, "120": 120},
    ),
    _spec("reuse_answers", "speed", "switch", False, "tests_only", "experiment.cache_mode"),
    _spec(
        "piece_size",
        "files",
        "choice",
        None,
        "next_index",
        "pipeline.chunking.target_size",
        choices={"200": 200, "400": 400, "800": 800},
        project_only=True,
    ),
    _spec(
        "piece_overlap",
        "files",
        "choice",
        None,
        "next_index",
        "pipeline.chunking.overlap",
        choices={"0": 0, "60": 60, "120": 120},
        project_only=True,
    ),
)

CONTROLS: Mapping[str, ControlSpec] = MappingProxyType({spec.control_id: spec for spec in _SPECS})
CONTROL_IDS: tuple[str, ...] = tuple(spec.control_id for spec in _SPECS)


def get_spec(control_id: str) -> ControlSpec:
    if type(control_id) is not str or control_id not in CONTROLS:
        raise ControlsError("unknown_control")
    return CONTROLS[control_id]


def validate_control_value(control_id: str, raw: object) -> bool | str:
    """Return the value unchanged when it is strictly valid, else raise ControlsError."""
    spec = get_spec(control_id)
    if spec.kind == "switch":
        if type(raw) is not bool:
            raise ControlsError("invalid_control_value")
        return raw
    if type(raw) is not str:
        raise ControlsError("invalid_control_value")
    if spec.kind == "choice":
        if raw not in spec.choices:
            raise ControlsError("invalid_control_value")
        return raw
    if MONEY_PATTERN.fullmatch(raw) is None or spec.max_value is None or Decimal(raw) > spec.max_value:
        raise ControlsError("invalid_control_value")
    return raw


def check_chunk_pair(size: int, overlap: int) -> None:
    if overlap > size // OVERLAP_DIVISOR:
        raise ControlsError("overlap_too_large")


@dataclass(frozen=True)
class StoredControl:
    control_id: str
    value: bool | str
    locked: bool = False


@dataclass(frozen=True)
class ProjectControl:
    control_id: str
    value: bool | str
    locked: bool
    version: int
    updated_by: str
    updated_at: datetime


@dataclass(frozen=True)
class UserControl:
    control_id: str
    actor: str
    value: bool | str
    updated_at: datetime


ACTOR_MAX = 128


def validate_actor(actor: object) -> str:
    if type(actor) is not str or not 1 <= len(actor) <= ACTOR_MAX:
        raise ValueError("actor must be 1..128 characters")
    return actor


class ControlsRepository(Protocol):
    """Tenant- and project-scoped control values. Every write validates the value first."""

    async def project_values(self, scope: Scope) -> tuple[ProjectControl, ...]: ...

    async def user_values(self, scope: Scope, actor: str) -> tuple[UserControl, ...]: ...

    async def set_project(
        self, scope: Scope, control_id: str, value: bool | str, *, locked: bool, actor: str, now: datetime
    ) -> ProjectControl: ...

    async def clear_project(self, scope: Scope, control_id: str) -> bool: ...

    async def set_user(
        self, scope: Scope, actor: str, control_id: str, value: bool | str, now: datetime
    ) -> UserControl: ...

    async def clear_user(self, scope: Scope, actor: str, control_id: str) -> bool: ...


@dataclass(frozen=True)
class EffectiveControl:
    value: bool | str | None
    source: Source
    locked: bool


def _by_id(items: Iterable[StoredControl]) -> dict[str, StoredControl]:
    result: dict[str, StoredControl] = {}
    for item in items:
        validate_control_value(item.control_id, item.value)
        result[item.control_id] = item
    return result


@dataclass(frozen=True)
class EffectiveControls:
    items: Mapping[str, EffectiveControl]

    def _mapped(self, control_id: str) -> object | None:
        item = self.items[control_id]
        if item.value is None:
            return None
        return CONTROLS[control_id].choices[item.value]  # type: ignore[index]

    @property
    def paid_models(self) -> bool:
        return self.items["paid_models"].value is True

    @property
    def question_cap_usd(self) -> Decimal:
        return Decimal(str(self.items["max_cost_per_question_usd"].value))

    @property
    def month_cap_usd(self) -> Decimal:
        return Decimal(str(self.items["max_cost_per_month_usd"].value))

    @property
    def send_file_text_online(self) -> bool:
        return self.items["send_file_text_online"].value is True

    @property
    def temperature(self) -> float | None:
        return self._mapped("creativity")  # type: ignore[return-value]

    @property
    def k(self) -> int | None:
        return self._mapped("sources_to_read")  # type: ignore[return-value]

    @property
    def deadline_s(self) -> int | None:
        return self._mapped("max_wait")  # type: ignore[return-value]

    @property
    def chunking(self) -> tuple[int, int] | None:
        size, overlap = self._mapped("piece_size"), self._mapped("piece_overlap")
        if size is None or overlap is None:
            return None
        try:
            check_chunk_pair(size, overlap)  # type: ignore[arg-type]
        except ControlsError:
            return None
        return size, overlap  # type: ignore[return-value]


def resolve_controls(project: Iterable[StoredControl], user: Iterable[StoredControl]) -> EffectiveControls:
    """Locked project, then user, then project, then default (ADR-0037 D4)."""
    project_values, user_values = _by_id(project), _by_id(user)
    items: dict[str, EffectiveControl] = {}
    for spec in _SPECS:
        proj = project_values.get(spec.control_id)
        usr = None if spec.project_only else user_values.get(spec.control_id)
        locked = proj is not None and proj.locked
        if proj is not None:
            base: bool | str | None = proj.value
            base_source: Source = "project"
        else:
            base = spec.default
            base_source = "default" if spec.default is not None else "unset"
        value, source = base, base_source
        if usr is not None and not locked:
            if spec.kind == "money":
                if base is None or Decimal(str(usr.value)) < Decimal(str(base)):
                    value, source = usr.value, "user"
            else:
                value, source = usr.value, "user"
        items[spec.control_id] = EffectiveControl(value, source, locked)
    return EffectiveControls(MappingProxyType(items))


def _label(item: EffectiveControl) -> str:
    return "control:user" if item.source == "user" else "control:project"


def apply_to_snapshot(snap: RunSnapshot, eff: EffectiveControls) -> RunSnapshot:
    answer, run = snap.answer, snap.run
    sources = dict(snap.sources)
    temperature = eff.temperature
    if temperature is not None:
        answer = AnswerSettings.model_validate({**answer.model_dump(mode="python"), "temperature": temperature})
        sources["answer.temperature"] = _label(eff.items["creativity"])
    deadline = eff.deadline_s
    if deadline is not None:
        if float(deadline) < run.deadline_s:
            run = RunSettings.model_validate({**run.model_dump(mode="python"), "deadline_s": float(deadline)})
            sources["run.deadline_s"] = _label(eff.items["max_wait"])
    return RunSnapshot(answer, run, MappingProxyType(sources))


def _set_path(config: dict, path: str, value: object) -> None:
    node = config
    parts = path.split(".")
    for part in parts[:-1]:
        node = node[part]
    node[parts[-1]] = value


def _money_text(value: Decimal) -> str:
    if value == 0:
        return "0"
    return format(value.normalize(), "f")


def to_experiment_config(eff: EffectiveControls, config: dict) -> dict:
    out = copy.deepcopy(config)
    for spec in _SPECS:
        item = eff.items[spec.control_id]
        if spec.config_path is None or item.value is None:
            continue
        cid = spec.control_id
        if cid == "search_by":
            retrieval = out["pipeline"]["retrieval"]
            old = retrieval.get("branches") or [{}]
            candidate_k = old[0].get("candidate_k", 20)
            ids = {"meaning": ["R02"], "words": ["R03"], "both": ["R02", "R03"]}[str(item.value)]
            retrieval["branches"] = [{"technique_id": t, "candidate_k": candidate_k} for t in ids]
            retrieval["fusion"] = "R07" if item.value == "both" else None
        elif cid == "check_again":
            _set_path(out, spec.config_path, "R19" if item.value is True else None)
        elif cid == "look_again":
            _set_path(out, spec.config_path, 1 + int(spec.choices[str(item.value)]))  # type: ignore[call-overload]
        elif cid == "reuse_answers":
            _set_path(out, spec.config_path, "exact" if item.value is True else "disabled")
        elif spec.kind == "money":
            _set_path(out, spec.config_path, _money_text(Decimal(str(item.value))))
        elif spec.kind == "choice":
            _set_path(out, spec.config_path, spec.choices[str(item.value)])
        else:
            _set_path(out, spec.config_path, item.value)
        if cid in ("piece_size", "piece_overlap"):
            out["pipeline"]["chunking"]["unit"] = "unicode_code_point"
    return out
