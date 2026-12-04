import pytest
from rag_foundry_providers.key_status import key_status

VAR = "RF_TEST_KEY_STATUS"
SENTINEL = "sk-SENTINEL-1234567890"


def test_present_and_not_leaked(monkeypatch, caplog):
    monkeypatch.setenv(VAR, SENTINEL)
    result = key_status(VAR)
    assert result == "present"
    assert SENTINEL not in result
    assert SENTINEL not in caplog.text


def test_unset_is_missing(monkeypatch):
    monkeypatch.delenv(VAR, raising=False)
    assert key_status(VAR) == "missing"


@pytest.mark.parametrize("value", ["", "   ", "sk with space", "sk-é"])
def test_bad_values_are_missing(monkeypatch, value):
    monkeypatch.setenv(VAR, value)
    assert key_status(VAR) == "missing"


def test_no_name_is_not_required():
    assert key_status(None) == "not_required"


def test_surrounding_whitespace_is_stripped(monkeypatch):
    monkeypatch.setenv(VAR, f"  {SENTINEL}  ")
    assert key_status(VAR) == "present"
