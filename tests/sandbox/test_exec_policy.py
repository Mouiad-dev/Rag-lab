import asyncio
import secrets

import pytest
from pydantic import ValidationError
from rag_foundry_sandbox import (
    CredentialBroker,
    ExecRequest,
    FakeExit,
    FakeSandbox,
    SandboxError,
    check_exec_request,
    require_isolation,
)

NAME = "RAG_TEST_CANARY_SECRET"


@pytest.fixture
def canary(monkeypatch):
    value = secrets.token_hex(16)
    monkeypatch.setenv(NAME, value)
    return value


@pytest.fixture
def broker(canary):
    return CredentialBroker(frozenset({NAME}))


def code_of(fn, *args):
    with pytest.raises(SandboxError) as ei:
        fn(*args)
    return ei.value.code


def test_canary_in_env_value_argv_or_stdin_refused(broker, canary):
    assert code_of(check_exec_request, ExecRequest(argv=("x",), env={"FOO": canary}), broker) == "secret_in_env"
    assert code_of(check_exec_request, ExecRequest(argv=("x", f"--a={canary}")), broker) == "secret_in_env"
    assert code_of(check_exec_request, ExecRequest(argv=("x",), stdin=canary.encode()), broker) == "secret_in_env"


@pytest.mark.parametrize("key", ["OPENAI_API_KEY", "DB_PASSWORD", "X_AUTH", NAME])
def test_secret_like_env_keys_refused(broker, key):
    assert code_of(check_exec_request, ExecRequest(argv=("x",), env={key: "harmless"}), broker) == "secret_in_env"


def test_clean_request_passes(broker):
    check_exec_request(ExecRequest(argv=("x",), env={"LANG": "C"}), broker)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"argv": ()},
        {"argv": ("",)},
        {"argv": ("a\x00b",)},
        {"argv": ("x",) * 65},
        {"argv": ("x" * 4097,)},
        {"argv": ("x",), "env": {"lower": "v"}},
        {"argv": ("x",), "env": {"A": "v" * 1025}},
        {"argv": ("x",), "env": {f"K{i}": "v" for i in range(33)}},
    ],
)
def test_request_shape_rejected(kwargs):
    with pytest.raises(ValidationError):
        ExecRequest(**kwargs)


def test_argv_is_not_a_shell_string():
    with pytest.raises(ValidationError):
        ExecRequest(argv="echo hi")


def test_broker_use_gives_value_to_host_callable_only(broker, canary):
    seen = []

    async def fn(value):
        seen.append(value)
        return len(value)

    result = asyncio.run(broker.use(NAME, fn))
    assert seen == [canary]
    assert result == 32
    assert canary not in repr(broker)
    assert NAME in repr(broker)
    assert broker.has(NAME)
    assert not broker.has("OTHER_NAME")


def test_broker_unknown_name_unavailable(broker):
    async def fn(value):
        return value

    with pytest.raises(SandboxError) as ei:
        asyncio.run(broker.use("OTHER_NAME", fn))
    assert ei.value.code == "backend_unavailable"


def test_short_secret_refused_at_construction():
    with pytest.raises(SandboxError) as ei:
        CredentialBroker(frozenset({"SHORT"}), {"SHORT": "abcde"})
    assert ei.value.code == "backend_unavailable"


def test_leaks_and_redact(broker, canary):
    assert broker.leaks(f"a {canary} b")
    assert broker.leaks(canary.encode())
    assert not broker.leaks("nothing here")
    assert canary.encode() not in broker.redact(f"a {canary} b")


def test_require_isolation(tmp_path, broker):
    async def handler(view, request):
        return FakeExit()

    sandbox = FakeSandbox(tmp_path / "root", handler, broker)
    assert code_of(require_isolation, sandbox, "container") == "isolation_insufficient"
    assert code_of(require_isolation, sandbox, "microvm") == "isolation_insufficient"
    require_isolation(sandbox, "none")


def test_validation_errors_do_not_echo_the_canary(canary):
    bad = [
        {"argv": ("x",), "env": {"A": canary + "v" * 1025}},
        {"argv": (canary + "x" * 4097,)},
        {"argv": ("x",), "env": {f"K{i}": canary for i in range(33)}},
        {"argv": ("x",), "env": {"lower": canary}},
        {"argv": (canary + "\x00",)},
    ]
    for kwargs in bad:
        with pytest.raises(ValidationError) as ei:
            ExecRequest(**kwargs)
        assert canary not in str(ei.value)
        assert canary not in repr(ei.value)


def test_env_is_immutable_and_unknown_isolation_level_refused(tmp_path, broker):
    request = ExecRequest(argv=("x",), env={"LANG": "C"})
    with pytest.raises(TypeError):
        request.env["LANG"] = "D"

    async def handler(view, request):
        return FakeExit()

    sandbox = FakeSandbox(tmp_path / "root", handler, broker)
    assert code_of(require_isolation, sandbox, "bogus") == "isolation_insufficient"
