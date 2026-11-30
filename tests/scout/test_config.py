import json
from decimal import Decimal

import pytest
from rag_foundry_scout.config import ScoutConfig, ScoutConfigError, load_scout_config

EXAMPLE = "config/scout.example.json"


def test_example_config_loads() -> None:
    config = load_scout_config(EXAMPLE)
    assert config.model_profile == "local-chat"
    assert config.budget.max_usd_per_run == Decimal("2.0")
    assert config.timezone == "UTC"


def test_unknown_field_is_rejected() -> None:
    raw = json.loads(open(EXAMPLE, encoding="utf-8").read())
    raw.pop("_note")
    raw["unknown"] = True
    with pytest.raises(ValueError):
        ScoutConfig.model_validate(raw, strict=True)


def test_direct_float_usd_is_rejected() -> None:
    raw = json.loads(open(EXAMPLE, encoding="utf-8").read())
    raw.pop("_note")
    raw["budget"]["max_usd_per_run"] = 2.0
    with pytest.raises(ValueError):
        ScoutConfig.model_validate(raw, strict=True)


def test_bad_mode_is_rejected() -> None:
    raw = json.loads(open(EXAMPLE, encoding="utf-8").read())
    raw.pop("_note")
    raw["mode"] = "autonomous"
    with pytest.raises(ValueError):
        ScoutConfig.model_validate(raw, strict=True)


def test_four_field_cron_is_rejected() -> None:
    raw = json.loads(open(EXAMPLE, encoding="utf-8").read())
    raw.pop("_note")
    raw["schedule_cron"] = "0 6 * *"
    with pytest.raises(ValueError):
        ScoutConfig.model_validate(raw, strict=True)


@pytest.mark.parametrize("text", ["[]", "3", "null", "{"])
def test_non_object_json_is_a_coded_error(tmp_path, text) -> None:
    path = tmp_path / "scout.json"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(ScoutConfigError) as error:
        load_scout_config(path)
    assert error.value.code in {"config_not_object", "config_not_json"}


def test_triage_profile_is_not_implemented(tmp_path) -> None:
    raw = json.loads(open(EXAMPLE, encoding="utf-8").read())
    raw["triage_model_profile"] = "local-chat"
    path = tmp_path / "scout.json"
    path.write_text(json.dumps(raw), encoding="utf-8")
    with pytest.raises(ScoutConfigError, match="triage_model_profile") as error:
        load_scout_config(path)
    assert error.value.code == "triage_profile_not_implemented"
