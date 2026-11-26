import uuid
from decimal import Decimal
from importlib.metadata import version

import pytest
from pydantic import ValidationError
from rag_foundry_domain.documents import Scope
from rag_foundry_domain.errors import WorkflowError
from rag_foundry_workflows import (
    EvidenceRef,
    WorkflowLimits,
    WorkflowState,
    canonical_uuid,
    post_node,
    pre_node,
    query_hash,
    remaining_budget,
    safe_reason,
    thread_id,
)

LIMITS = WorkflowLimits()


def _state(**kw):
    base = {
        "run_id": str(uuid.uuid4()),
        "workflow_id": "R29",
        "workflow_version": "1.0.0",
        "tenant_id": str(uuid.uuid4()),
        "project_id": str(uuid.uuid4()),
        "question": "ما هي سياسة الإجازات؟ What is the leave policy?",
    }
    base.update(kw)
    return WorkflowState(**base)


def _ev(n: int, sha: str | None = None) -> EvidenceRef:
    return EvidenceRef(chunk_id=f"c{n}", extraction_view_id="v1", start=0, end=5, text_sha256=sha or f"{n:064x}")


def test_json_round_trip():
    state = _state(
        spent_usd=Decimal("0.0123"),
        notes={"input_tokens": 12, "labels": ["a", "ب"]},
        output={"answer": {"text": "x"}},
        evidence=(_ev(1),),
    )
    data = state.to_json()
    assert data["spent_usd"] == "0.0123"
    assert WorkflowState.from_json(data) == state


def test_secret_keys_rejected_and_token_counts_allowed():
    with pytest.raises(ValidationError):
        _state(notes={"api_key": "x"})
    with pytest.raises(ValidationError):
        _state(output={"a": {"b": [{"auth_header": "x"}]}})
    with pytest.raises(ValidationError):
        _state(notes={"bad key": 1})
    assert _state(notes={"input_tokens": 5}).notes == {"input_tokens": 5}


def test_unknown_field_and_bad_values_rejected():
    with pytest.raises(ValidationError):
        _state(surprise=1)
    with pytest.raises(ValidationError):
        _state(notes={"a": {"nested": 1}})
    with pytest.raises(ValidationError):
        _state(output={"a": "x" * 70000})
    with pytest.raises(ValidationError):
        _state(workflow_id="X29")
    with pytest.raises(ValidationError):
        _ev_bad()


def _ev_bad():
    return EvidenceRef(chunk_id="c", extraction_view_id="v", start=5, end=5, text_sha256="0" * 64)


@pytest.mark.parametrize(
    "bad",
    ["urn:uuid:" + str(uuid.uuid4()), "{" + str(uuid.uuid4()) + "}", str(uuid.uuid4()).upper(), "../x", ""],
)
def test_canonical_uuid_rejects_forms(bad):
    with pytest.raises(WorkflowError) as exc:
        canonical_uuid(bad)
    assert exc.value.code == "invalid_run_id"
    with pytest.raises(WorkflowError):
        _state(run_id=bad)


def test_thread_id_differs_per_tenant_and_project():
    a = Scope(tenant_id=str(uuid.uuid4()), project_id=str(uuid.uuid4()))
    b = Scope(tenant_id=str(uuid.uuid4()), project_id=a.project_id)
    c = Scope(tenant_id=a.tenant_id, project_id=str(uuid.uuid4()))
    run = str(uuid.uuid4())
    assert thread_id(a, run) == f"{a.tenant_id}:{a.project_id}:{run}"
    assert len({thread_id(a, run), thread_id(b, run), thread_id(c, run)}) == 3
    with pytest.raises(WorkflowError):
        thread_id(a, "../x")


def test_query_hash_normalises():
    assert query_hash("Café") == query_hash("CAFÉ")
    assert len(query_hash("x")) == 64


def test_pre_node_order():
    state = _state(step=12)
    assert pre_node(state, LIMITS, elapsed_s=999, cancelled=True) == ("cancelled", "cancelled")
    assert pre_node(state, LIMITS, elapsed_s=999, cancelled=False) == ("budget_exhausted", "steps")
    assert pre_node(_state(step=11), LIMITS, elapsed_s=120, cancelled=False) == ("budget_exhausted", "time")
    assert pre_node(_state(step=11), LIMITS, elapsed_s=119.9, cancelled=False) is None


def _post(state, **kw):
    args = {"starts_round": False, "new_queries": (), "new_evidence": (), "progress_check": False, "limits": LIMITS}
    args.update(kw)
    return post_node(state, **args)


def test_post_node_counts_and_records():
    state, exit_ = _post(_state(), new_queries=("q1",), new_evidence=(_ev(1),), starts_round=True)
    assert exit_ is None
    assert (state.step, state.round) == (1, 1)
    assert state.visited_queries == (query_hash("q1"),)
    assert len(state.evidence) == 1


def test_post_node_rounds_exit():
    state = _state(round=2)
    new, exit_ = _post(state, starts_round=True)
    assert exit_ == ("budget_exhausted", "rounds")
    assert (new.status, new.exit_reason) == ("budget_exhausted", "rounds")


def test_post_node_repeated_query():
    state, _ = _post(_state(), new_queries=("Hello",))
    new, exit_ = _post(state, new_queries=("hello",))
    assert exit_ == ("no_progress", "repeated_query")
    assert new.status == "no_progress"


def test_post_node_no_new_evidence():
    state, _ = _post(_state(), new_evidence=(_ev(1),))
    new, exit_ = _post(state, new_evidence=(_ev(2, sha=_ev(1).text_sha256),), progress_check=True)
    assert exit_ == ("no_progress", "no_new_evidence")
    assert len(new.evidence) == 1
    _, ok = _post(state, new_evidence=(_ev(2),), progress_check=True)
    assert ok is None
    _, skipped = _post(state, new_evidence=(), progress_check=False)
    assert skipped is None


def test_remaining_budget_clamps():
    limits = WorkflowLimits(max_usd=Decimal("0.10"), max_model_calls=5)
    assert remaining_budget(_state(spent_usd=Decimal("0.04"), model_calls=2), limits) == (Decimal("0.06"), 3)
    assert remaining_budget(_state(spent_usd=Decimal("0.5"), model_calls=9), limits) == (Decimal(0), 0)


def test_safe_reason():
    assert safe_reason("steps") == "steps"
    assert safe_reason("Boom: secret sk-123") == "node_error"
    assert safe_reason(None) == "node_error"
    assert safe_reason("a" * 65) == "node_error"


def test_limits_bounds():
    with pytest.raises(ValidationError):
        WorkflowLimits(max_steps=51)
    with pytest.raises(ValidationError):
        WorkflowLimits(max_usd=Decimal(-1))


def test_installed_langgraph_versions_match_pins():
    assert version("langgraph") == "1.2.24"
    assert version("langgraph-checkpoint") == "4.3.2"
    assert version("langgraph-checkpoint-sqlite") == "3.1.3"


def test_camel_case_secret_keys_rejected():
    for bad in ("accessToken", "authToken", "apiKey", "APIKey", "clientSecret"):
        with pytest.raises(ValidationError):
            _state(notes={bad: "x"})
    assert _state(notes={"inputTokens": 5, "outputTokens": 1}).notes == {"inputTokens": 5, "outputTokens": 1}


def test_elapsed_inf_and_nan_rejected():
    with pytest.raises(ValidationError):
        _state(elapsed_s=float("inf"))
    with pytest.raises(ValidationError):
        _state(elapsed_s=float("nan"))


def test_evidence_cap_exits_explicitly():
    full = _state(evidence=tuple(_ev(i) for i in range(199)))
    ok, exit_ = _post(full, new_evidence=(_ev(1000),))
    assert exit_ is None and len(ok.evidence) == 200
    new, exit_ = _post(ok, new_evidence=(_ev(2000),))
    assert exit_ == ("budget_exhausted", "evidence")
    assert len(new.evidence) == 200
    assert (new.status, new.exit_reason) == ("budget_exhausted", "evidence")
    part, exit_ = _post(full, new_evidence=(_ev(3000), _ev(3001)))
    assert exit_ == ("budget_exhausted", "evidence")
    assert len(part.evidence) == 200


def test_in_batch_duplicate_evidence_stored_once():
    new, exit_ = _post(_state(), new_evidence=(_ev(1), _ev(2, sha=_ev(1).text_sha256)))
    assert exit_ is None
    assert len(new.evidence) == 1
