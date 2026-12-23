import json
from decimal import Decimal
from pathlib import Path

import pytest
from rag_foundry_domain.controls import (
    CONTROL_IDS,
    CONTROLS,
    StoredControl,
    apply_to_snapshot,
    check_chunk_pair,
    resolve_controls,
    to_experiment_config,
    validate_control_value,
)
from rag_foundry_domain.errors import ControlsError
from rag_foundry_domain.runtime_settings import RuntimeSettings, resolve_run

EXAMPLE = Path(__file__).resolve().parents[2] / "config" / "experiment.example.json"


def _code(fn, *args):
    with pytest.raises(ControlsError) as info:
        fn(*args)
    return info.value.args[0]


def test_registry_has_17_controls():
    assert len(CONTROL_IDS) == 17
    assert set(CONTROL_IDS) == set(CONTROLS)


@pytest.mark.parametrize(
    ("cid", "raw"),
    [
        ("paid_models", 1),
        ("paid_models", "true"),
        ("paid_models", None),
        ("max_cost_per_question_usd", 1),
        ("max_cost_per_question_usd", 1.5),
        ("max_cost_per_question_usd", None),
        ("max_cost_per_question_usd", "0.0000001"),
        ("max_cost_per_question_usd", "10.000001"),
        ("max_cost_per_question_usd", "-1"),
        ("max_cost_per_question_usd", "NaN"),
        ("max_cost_per_question_usd", "1e-3"),
        ("max_cost_per_question_usd", " 1"),
        ("max_cost_per_month_usd", "1000.000001"),
        ("creativity", "wild"),
        ("creativity", 0),
        ("sources_to_read", 3),
        ("sources_to_read", "4"),
    ],
)
def test_invalid_values(cid, raw):
    assert _code(validate_control_value, cid, raw) == "invalid_control_value"


def test_valid_values_and_unknown_id():
    assert validate_control_value("paid_models", True) is True
    assert validate_control_value("max_cost_per_question_usd", "10") == "10"
    assert validate_control_value("max_cost_per_month_usd", "1000.000000") == "1000.000000"
    assert validate_control_value("search_by", "both") == "both"
    assert _code(validate_control_value, "nope", True) == "unknown_control"


def test_check_chunk_pair():
    assert _code(check_chunk_pair, 200, 60) == "overlap_too_large"
    check_chunk_pair(400, 100)
    check_chunk_pair(200, 0)


def test_defaults():
    eff = resolve_controls([], [])
    assert eff.paid_models is False
    assert eff.question_cap_usd == Decimal("0")
    assert eff.month_cap_usd == Decimal("0")
    assert eff.temperature is None and eff.k is None and eff.deadline_s is None and eff.chunking is None
    assert eff.items["creativity"].source == "unset"
    assert eff.items["always_cite"].source == "default"


def test_precedence():
    project = [StoredControl("creativity", "exact"), StoredControl("sources_to_read", "3", locked=True)]
    user = [StoredControl("creativity", "more"), StoredControl("sources_to_read", "8")]
    eff = resolve_controls(project, user)
    assert (eff.temperature, eff.items["creativity"].source) == (0.7, "user")
    assert (eff.k, eff.items["sources_to_read"].source, eff.items["sources_to_read"].locked) == (3, "project", True)
    assert resolve_controls([], user).k == 8


def test_project_only_ignores_user():
    eff = resolve_controls(
        [StoredControl("piece_size", "400"), StoredControl("piece_overlap", "60")],
        [StoredControl("piece_size", "800"), StoredControl("max_cost_per_month_usd", "5")],
    )
    assert eff.chunking == (400, 60)
    assert eff.month_cap_usd == Decimal("0")


def test_money_user_cannot_exceed_project():
    key = "max_cost_per_question_usd"
    eff = resolve_controls([StoredControl(key, "2")], [StoredControl(key, "5")])
    assert (eff.question_cap_usd, eff.items[key].source) == (Decimal("2"), "project")
    eff = resolve_controls([StoredControl(key, "2")], [StoredControl(key, "1.5")])
    assert (eff.question_cap_usd, eff.items[key].source) == (Decimal("1.5"), "user")
    assert resolve_controls([], [StoredControl(key, "1")]).question_cap_usd == Decimal("0")


def test_apply_to_snapshot_changes_hash():
    snap = resolve_run(RuntimeSettings(), [])
    assert apply_to_snapshot(snap, resolve_controls([], [])).sha256() == snap.sha256()
    eff = resolve_controls([StoredControl("creativity", "a_little")], [StoredControl("max_wait", "30")])
    out = apply_to_snapshot(snap, eff)
    assert out.sha256() != snap.sha256()
    assert out.answer.temperature == 0.3
    assert out.run.deadline_s == 30.0
    assert out.sources["answer.temperature"] == "control:project"
    assert out.sources["run.deadline_s"] == "control:user"
    longer = resolve_controls([StoredControl("max_wait", "120")], [])
    assert apply_to_snapshot(snap, longer).run.deadline_s == 120.0


def _example():
    return json.loads(EXAMPLE.read_text(encoding="utf-8"))


def test_config_paths_exist():
    config = _example()
    for spec in CONTROLS.values():
        if spec.config_path is None:
            continue
        node = config
        for part in spec.config_path.split("."):
            assert part in node, spec.config_path
            node = node[part]


@pytest.mark.parametrize(
    ("choice", "ids", "fusion"),
    [("meaning", ["R02"], None), ("words", ["R03"], None), ("both", ["R02", "R03"], "R07")],
)
def test_mapping_search_by(choice, ids, fusion):
    base = _example()
    out = to_experiment_config(resolve_controls([StoredControl("search_by", choice)], []), base)
    retrieval = out["pipeline"]["retrieval"]
    assert [b["technique_id"] for b in retrieval["branches"]] == ids
    assert retrieval["fusion"] == fusion
    assert base == _example()


def test_mapping_values():
    eff = resolve_controls(
        [
            StoredControl("paid_models", True),
            StoredControl("max_cost_per_question_usd", "0.5"),
            StoredControl("check_again", True),
            StoredControl("look_again", "2"),
            StoredControl("reuse_answers", True),
            StoredControl("creativity", "more"),
            StoredControl("sources_to_read", "8"),
            StoredControl("max_wait", "120"),
            StoredControl("piece_size", "800"),
            StoredControl("piece_overlap", "120"),
        ],
        [],
    )
    out = to_experiment_config(eff, _example())
    assert out["experiment"]["budget"] == {
        "paid_calls_enabled": True,
        "max_api_cost_usd": "0.5",
        "max_case_seconds": 120,
    }
    assert out["pipeline"]["retrieval"]["reranker"] == "R19"
    assert out["pipeline"]["retrieval"]["final_k"] == 8
    assert out["pipeline"]["workflow"]["max_retrieval_rounds"] == 3
    assert out["experiment"]["cache_mode"] == "exact"
    assert out["pipeline"]["generation"]["temperature"] == 0.7
    assert out["pipeline"]["chunking"]["target_size"] == 800
    assert out["pipeline"]["chunking"]["overlap"] == 120
    assert out["pipeline"]["chunking"]["unit"] == "unicode_code_point"


def test_money_normalized():
    for raw, text in (("0.500000", "0.5"), ("10.000000", "10"), ("0.000000", "0"), ("7", "7")):
        eff = resolve_controls([StoredControl("max_cost_per_question_usd", raw)], [])
        out = to_experiment_config(eff, _example())
        assert out["experiment"]["budget"]["max_api_cost_usd"] == text


def test_chunking_backstop_and_deadline_not_raised():
    bad = resolve_controls([StoredControl("piece_size", "200"), StoredControl("piece_overlap", "60")], [])
    assert bad.chunking is None
    snap = resolve_run(RuntimeSettings(), [])
    short = apply_to_snapshot(snap, resolve_controls([], []))
    assert short.sources == snap.sources
    low = resolve_run(
        RuntimeSettings.model_validate({"run": {"deadline_s": 20.0}}),
        [],
    )
    out = apply_to_snapshot(low, resolve_controls([StoredControl("max_wait", "60")], []))
    assert out.run.deadline_s == 20.0
    assert out.sources == low.sources
    assert out.sha256() == low.sha256()


def test_unset_leaves_value():
    out = to_experiment_config(resolve_controls([], []), _example())
    assert out["pipeline"]["retrieval"]["final_k"] == 5
    assert out["pipeline"]["retrieval"]["reranker"] is None
    assert out["experiment"]["cache_mode"] == "disabled"
