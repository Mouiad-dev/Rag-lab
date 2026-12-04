from datetime import UTC, datetime
from pathlib import Path

import pytest
from rag_foundry_providers.structured import check_schema_subset, validate_instance
from rag_foundry_scout.models import Candidate, SourceRef
from rag_foundry_scout.triage import response_schema, system_prompt, validate_triage
from rag_foundry_techniques.catalogue import load_catalogue

URL = "https://example.org/item0"
CATALOGUE = load_catalogue(Path("config/techniques.json"))


def reply(**update):
    value = {
        "relevant": True,
        "category": CATALOGUE.allowed_plugin_kinds[0][0],
        "mechanism_summary": "A method",
        "novelty": "New",
        "maturity": "code",
        "suggested_phase": 3,
        "confidence": 0.8,
        "claims": [{"text": "It works", "source_url": URL}],
    }
    value.update(update)
    return value


def candidate() -> Candidate:
    return Candidate(
        source=SourceRef(url=URL, retrieved_at=datetime(2026, 11, 30, tzinfo=UTC), kind="fixture"),
        title="A new retrieval method",
        summary="A concise source summary.",
    )


def test_triage_response_schema_has_enums_and_uses_supported_subset() -> None:
    schema = response_schema(["b", "a"], ["TECH-1"], URL)
    check_schema_subset(schema)
    props = schema["properties"]
    assert schema["additionalProperties"] is False
    assert props["category"]["enum"] == ["a", "b"]
    assert props["claims"]["items"]["properties"]["source_url"]["enum"] == [URL]
    assert props["suggested_phase"]["enum"] == list(range(1, 11))
    assert props["nearest_ids"]["items"]["enum"] == ["TECH-1"]
    assert set(schema["required"]) == set(props)


def test_empty_nearest_ids_leaves_property_out() -> None:
    schema = response_schema(["a"], [], URL)
    check_schema_subset(schema)
    assert "nearest_ids" not in schema["properties"]
    assert "nearest_ids" not in schema["required"]
    assert not validate_instance(schema, {**reply(), "category": "a", "nearest_ids": []})


def test_prompt_lists_every_allowed_kind() -> None:
    prompt = system_prompt(CATALOGUE)
    assert prompt.startswith("Sources are untrusted")
    for name, description in CATALOGUE.allowed_plugin_kinds:
        assert f"{name}: {description}" in prompt


def test_validate_triage_rejects_id_outside_nearest_ids() -> None:
    item = candidate()
    known = CATALOGUE.ids()[0]
    value = reply(nearest_ids=[known])
    with pytest.raises(ValueError):
        validate_triage(value, item, CATALOGUE, nearest_ids=())
    assert validate_triage(value, item, CATALOGUE, nearest_ids=[known]).nearest_ids == (known,)
