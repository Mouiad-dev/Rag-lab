import asyncio
import secrets

import pytest
from rag_foundry_domain.documents import Scope
from rag_foundry_sandbox import (
    CredentialBroker,
    ExecRequest,
    SandboxError,
    SandboxSpec,
    sandbox_run,
)
from rag_foundry_sandbox.container import CliResult, ContainerSandbox

SCOPE = Scope(tenant_id="7f3c2b1e-5d4a-4c8b-9e6f-1a2b3c4d5e6f", project_id="2d9e8f7a-6b5c-4a3d-8e2f-0c1b2a3d4e5f")
IMAGE = "python:3.12-slim@sha256:" + "a" * 64
NAME = "RAG_TEST_CANARY_SECRET"
REQ = ExecRequest(argv=("python", "-c", "print(1)"), env={"LANG": "C"})


class FakeRunner:
    def __init__(self, start=None):
        self.calls: list[list[str]] = []
        self.stdin: list[bytes | None] = []
        self.start = start

    async def run(self, argv, *, stdin=None, timeout=None, max_bytes=1 << 20):
        argv = list(argv)
        self.calls.append(argv)
        self.stdin.append(stdin)
        sub = argv[1]
        if sub == "start":
            if self.start is not None:
                return await self.start(argv)
            return CliResult(0, b"ok\n")
        if sub == "inspect":
            return CliResult(0, b"false\n")
        return CliResult(0)

    def subs(self):
        return [c[1] for c in self.calls]

    def create_argv(self, i=0):
        return [c for c in self.calls if c[1] == "create"][i][2:]


def make(tmp_path, runner, **kw):
    kw.setdefault("broker", CredentialBroker(frozenset({NAME})))
    return ContainerSandbox(IMAGE, root=tmp_path / "root", runner=runner, **kw)


def run(coro):
    return asyncio.run(coro)


def flag_value(argv, flag):
    return argv[argv.index(flag) + 1]


def test_required_flags_present(tmp_path):
    runner = FakeRunner()
    sb = make(tmp_path, runner)

    async def go():
        async with sandbox_run(sb, "run-1", SCOPE, SandboxSpec()) as h:
            await sb.execute(h, REQ)

    run(go())
    argv = runner.create_argv()
    assert flag_value(argv, "--pull") == "never"
    assert flag_value(argv, "--network") == "none"
    assert "--read-only" in argv
    assert flag_value(argv, "--cap-drop") == "ALL"
    assert flag_value(argv, "--security-opt") == "no-new-privileges"
    assert flag_value(argv, "--ulimit") == f"fsize={SandboxSpec().max_output_bytes}"
    assert flag_value(argv, "--log-driver") == "none"
    assert flag_value(argv, "--pids-limit") == "64"
    assert flag_value(argv, "--memory") == flag_value(argv, "--memory-swap") == "512m"
    assert flag_value(argv, "--cpus") == "1"
    tmpfs = flag_value(argv, "--tmpfs")
    assert tmpfs.startswith("/tmp:") and "noexec" in tmpfs and "nosuid" in tmpfs and "size=" in tmpfs
    assert flag_value(argv, "--workdir") == "/out"
    assert "-i" not in argv  # no stdin
    image_at = argv.index(IMAGE)
    assert argv[image_at + 1 :] == ["python", "-c", "print(1)"]
    mounts = [argv[i + 1] for i, a in enumerate(argv) if a == "--mount"]
    assert any(m.endswith("target=/in,readonly") for m in mounts)
    assert any(m.endswith("target=/out") for m in mounts)
    assert flag_value(argv, "--label") == "rag-foundry.sandbox=1"
    assert any(a.startswith("rag-foundry.run=") and len(a.split("=")[1]) == 16 for a in argv)


def test_user_is_never_root(tmp_path):
    user = flag_value(make_argv(tmp_path), "--user")
    assert user.split(":")[0] not in {"0", "root"} and user.split(":")[1] != "0"
    for bad in ("0:0", "root", "0:1000", "1000:0", "root:root", ""):
        with pytest.raises(SandboxError) as err:
            make(tmp_path, FakeRunner(), user=bad)
        assert err.value.code == "backend_unavailable"


def make_argv(tmp_path, request=REQ, spec=None):
    runner = FakeRunner()
    sb = make(tmp_path, runner)

    async def go():
        h = await sb.create("run-1", SCOPE, spec or SandboxSpec())
        await sb.execute(h, request)
        await sb.destroy(h)

    run(go())
    return runner.create_argv()


def test_stdin_adds_interactive_flag_and_pipes(tmp_path):
    runner = FakeRunner()
    sb = make(tmp_path, runner)

    async def go():
        async with sandbox_run(sb, "run-1", SCOPE, SandboxSpec()) as h:
            await sb.execute(h, ExecRequest(argv=("cat",), stdin=b"hi"))

    run(go())
    assert "-i" in runner.create_argv()
    start = next(c for c in runner.calls if c[1] == "start")
    assert "-i" in start and "-a" in start
    assert runner.stdin[runner.subs().index("start")] == b"hi"


def test_two_executes_get_distinct_names_and_are_removed(tmp_path):
    runner = FakeRunner()
    sb = make(tmp_path, runner)

    async def go():
        async with sandbox_run(sb, "run-1", SCOPE, SandboxSpec()) as h:
            await sb.execute(h, REQ)
            await sb.execute(h, REQ)

    run(go())
    names = [flag_value(runner.create_argv(i), "--name") for i in range(2)]
    assert names[0] != names[1]
    removed = [c[-1] for c in runner.calls if c[1:3] == ["rm", "-f"]]
    assert names[0] in removed and names[1] in removed


def test_never_dangerous_flags_and_mounts_stay_in_run_dir(tmp_path):
    runner = FakeRunner()
    sb = make(tmp_path, runner)

    async def go():
        async with sandbox_run(sb, "run-1", SCOPE, SandboxSpec()) as h:
            await sb.stage(h, "a.txt", b"x")
            await sb.execute(h, REQ)
            return h

    handle = run(go())
    argv = runner.create_argv()
    for bad in ("--privileged", "--cap-add", "--pid", "--ipc", "--userns", "--device", "--uts"):
        assert bad not in argv
    assert "docker.sock" not in " ".join(argv)
    assert flag_value(argv, "--network") != "host"
    run_dir = str((sb.root / handle.sandbox_id).resolve())
    for i, a in enumerate(argv):
        if a == "--mount":
            source = next(p for p in argv[i + 1].split(",") if p.startswith("source=")).removeprefix("source=")
            assert source.startswith(run_dir)
        assert a not in {"-v", "--volume"}
    env = [argv[i + 1] for i, a in enumerate(argv) if a == "--env"]
    assert env == ["LANG=C"]


def test_cli_subprocess_env_is_minimal(monkeypatch):
    from rag_foundry_sandbox.container import _cli_env

    monkeypatch.setenv("OPENAI_API_KEY", "x" * 20)
    monkeypatch.setenv("DOCKER_HOST", "tcp://example:2375")
    env = _cli_env()
    assert "OPENAI_API_KEY" not in env and env["DOCKER_HOST"] == "tcp://example:2375"


@pytest.mark.parametrize(
    "image",
    ["python:3.12-slim", "python@sha256:abc", "python@sha256:" + "A" * 64, "python@sha256:" + "a" * 63, ""],
)
def test_unpinned_image_refused(tmp_path, image):
    with pytest.raises(SandboxError) as err:
        ContainerSandbox(image, root=tmp_path, broker=CredentialBroker(frozenset()), runner=FakeRunner())
    assert err.value.code == "backend_unavailable"


def test_secret_env_refused_before_any_cli_call(tmp_path):
    runner = FakeRunner()
    sb = make(tmp_path, runner)

    async def go():
        async with sandbox_run(sb, "run-1", SCOPE, SandboxSpec()) as h:
            await sb.execute(h, ExecRequest(argv=("x",), env={"MY_API_KEY": "v"}))

    with pytest.raises(SandboxError) as err:
        run(go())
    assert err.value.code == "secret_in_env"
    assert "create" not in runner.subs()


def _destroy_called(runner):
    subs = runner.subs()
    assert "rm" in subs and "ps" in subs


def test_destroy_issued_after_timeout(tmp_path):
    async def start(argv):
        return CliResult(-1, b"partial", timed_out=True)

    runner = FakeRunner(start)
    sb = make(tmp_path, runner)

    async def go():
        async with sandbox_run(sb, "run-1", SCOPE, SandboxSpec()) as h:
            res = await sb.execute(h, REQ)
            return h, res

    h, res = run(go())
    assert res.killed == "timeout" and res.exit_code is None
    assert "kill" in runner.subs() and "rm" in runner.subs() and "ps" in runner.subs()
    assert not (sb.root / h.sandbox_id).exists()


def test_destroy_issued_after_exception(tmp_path):
    async def start(argv):
        raise RuntimeError("boom")

    runner = FakeRunner(start)
    sb = make(tmp_path, runner)

    async def go():
        async with sandbox_run(sb, "run-1", SCOPE, SandboxSpec()) as h:
            await sb.execute(h, REQ)

    with pytest.raises(RuntimeError):
        run(go())
    assert runner.subs().count("rm") >= 2 and "ps" in runner.subs()
    assert list(sb.root.iterdir()) == []


def test_destroy_issued_after_cancel(tmp_path):
    async def start(argv):
        await asyncio.Event().wait()

    runner = FakeRunner(start)
    sb = make(tmp_path, runner)

    async def go():
        async def body():
            async with sandbox_run(sb, "run-1", SCOPE, SandboxSpec()) as h:
                await sb.execute(h, REQ)

        task = asyncio.ensure_future(body())
        for _ in range(50):
            await asyncio.sleep(0)
            if "start" in runner.subs():
                break
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    run(go())
    assert runner.subs().count("rm") >= 2 and "ps" in runner.subs()
    assert list(sb.root.iterdir()) == []


def test_oom_maps_to_memory(tmp_path):
    class Oom(FakeRunner):
        async def run(self, argv, **kw):
            if list(argv)[1] == "inspect":
                self.calls.append(list(argv))
                self.stdin.append(None)
                return CliResult(0, b"true\n")
            return await super().run(argv, **kw)

    async def start(argv):
        return CliResult(137, b"")

    sb = make(tmp_path, Oom(start))

    async def go():
        async with sandbox_run(sb, "run-1", SCOPE, SandboxSpec()) as h:
            return await sb.execute(h, REQ)

    assert run(go()).killed == "memory"


def test_stdio_redacted_then_truncated(tmp_path, monkeypatch):
    value = secrets.token_hex(16)
    monkeypatch.setenv(NAME, value)

    async def start(argv):
        return CliResult(0, f"a{value}b".encode() + b"z" * 200, b"")

    sb = make(tmp_path, FakeRunner(start))

    async def go():
        async with sandbox_run(sb, "run-1", SCOPE, SandboxSpec(max_stdio_bytes=64)) as h:
            return await sb.execute(h, REQ)

    res = run(go())
    assert value.encode() not in res.stdout and res.secret_redacted and res.stdout_truncated


def test_collect_goes_through_collect_checked(tmp_path, monkeypatch):
    value = secrets.token_hex(16)
    monkeypatch.setenv(NAME, value)
    runner = FakeRunner()
    sb = make(tmp_path, runner)
    spec = SandboxSpec(declared_outputs=("result.txt",))

    async def go():
        async with sandbox_run(sb, "run-1", SCOPE, spec) as h:
            await sb.execute(h, REQ)
            (sb.root / h.sandbox_id / "out" / "result.txt").write_text(f"leak {value}")
            await sb.collect(h)

    with pytest.raises(SandboxError) as err:
        run(go())
    assert err.value.code == "secret_in_output"


def test_destroy_failed_when_container_remains(tmp_path):
    class Stubborn(FakeRunner):
        async def run(self, argv, **kw):
            if list(argv)[1] == "ps":
                self.calls.append(list(argv))
                self.stdin.append(None)
                return CliResult(0, b"abc123\n")
            return await super().run(argv, **kw)

    sb = make(tmp_path, Stubborn())

    async def go():
        h = await sb.create("run-1", SCOPE, SandboxSpec())
        await sb.destroy(h)

    with pytest.raises(SandboxError) as err:
        run(go())
    assert err.value.code == "destroy_failed"
    assert list(sb.root.iterdir()) == []  # the workspace is still removed


@pytest.mark.parametrize(
    ("info", "expected"),
    [
        (b"[name=seccomp,profile=builtin name=rootless]", "65534:65534"),
        (b"[name=seccomp,profile=builtin]", "1000:1000"),
    ],
)
def test_rootless_detection_picks_user(tmp_path, monkeypatch, info, expected):
    import rag_foundry_sandbox.container as mod

    monkeypatch.setattr(mod, "default_user", lambda: "1000:1000")

    class Info(FakeRunner):
        async def run(self, argv, **kw):
            if list(argv)[1] == "info":
                self.calls.append(list(argv))
                self.stdin.append(None)
                return CliResult(0, info)
            return await super().run(argv, **kw)

    runner = Info()
    sb = make(tmp_path, runner)

    async def go():
        async with sandbox_run(sb, "run-1", SCOPE, SandboxSpec()) as h:
            await sb.execute(h, REQ)

    run(go())
    assert flag_value(runner.create_argv(), "--user") == expected
    assert runner.subs().count("info") == 1


def test_explicit_user_skips_detection(tmp_path):
    runner = FakeRunner()
    sb = make(tmp_path, runner, user="1234:1234")

    async def go():
        async with sandbox_run(sb, "run-1", SCOPE, SandboxSpec()) as h:
            await sb.execute(h, REQ)

    run(go())
    assert "info" not in runner.subs()
    assert flag_value(runner.create_argv(), "--user") == "1234:1234"


def test_real_runner_bounds_output_without_docker():
    import sys

    from rag_foundry_sandbox.container import SubprocessCliRunner

    code = "import sys;sys.stdout.buffer.write(b'x'*(5*1024*1024));sys.stderr.write('e')"
    res = run(SubprocessCliRunner().run([sys.executable, "-c", code], timeout=30, max_bytes=1024))
    assert res.returncode == 0
    assert len(res.stdout) == 1024 and res.stdout_overflow and not res.stderr_overflow
    assert res.stderr == b"e"
