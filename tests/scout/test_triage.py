from rag_foundry_providers.structured import check_schema_subset
from rag_foundry_scout.triage import response_schema


def test_triage_response_schema_uses_supported_subset() -> None:
    schema = response_schema()
    check_schema_subset(schema)
    assert schema["additionalProperties"] is False
