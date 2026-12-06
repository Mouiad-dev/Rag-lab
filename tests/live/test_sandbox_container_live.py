"""Live container sandbox checks. Needs Docker and the pinned image already pulled (owner-gated)."""

import asyncio
import os
import subprocess
import sys

import pytest
from rag_foundry_domain.documents import Scope
from rag_foundry_sandbox import CredentialBroker, ExecRequest, SandboxError, SandboxSpec, sandbox_run
from rag_foundry_sandbox.container import ContainerSandbox

pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(os.environ.get("RAG_LIVE_SANDBOX") != "1", reason="RAG_LIVE_SANDBOX=1 is not set"),
]

SCOPE = Scope(tenant_id="7f3c2b1e-5d4a-4c8b-9e6f-1a2b3c4d5e6f", project_id="2d9e8f7a-6b5c-4a3d-8e2f-0c1b2a3d4e5f")
# The owner sets the digest-pinned image after approving the pull; there is no default.
IMAGE = os.environ.get("RAG_SANDBOX_IMAGE", "")
CANARY_NAME = "RAG_LIVE_CANARY"


def py(code: str, **kw) -> ExecRequest:
    return ExecRequest(argv=("python", "-c", code), **kw)


def make(tmp_path):
    return ContainerSandbox(IMAGE, root=tmp_path / "root", broker=CredentialBroker(frozenset({CANARY_NAME})))


def run(coro):
    return asyncio.run(coro)


def labelled_containers(run_id: str) -> list[str]:
    import hashlib

    digest = hashlib.sha256(run_id.encode()).hexdigest()[:16]
    out = subprocess.run(
        ["docker", "ps", "-a", "-q", "--filter", f"label=rag-foundry.run={digest}"],
        capture_output=True,
        check=True,
    )
    return out.stdout.split()


def test_isolation_properties(tmp_path, monkeypatch):
    monkeypatch.setenv(CANARY_NAME, "canary-" + "c" * 24)
    sb = make(tmp_path)
    spec = SandboxSpec(wall_s=20, declared_outputs=("result.txt",))

    async def go():
        async with sandbox_run(sb, "live-a", SCOPE, spec) as a:
            dir_a = str(sb.root / a.sandbox_id / "in")
            await sb.stage(a, "data.txt", b"run-a")
            await sb.stage(a, "only-a.txt", b"a")
            async with sandbox_run(sb, "live-b", SCOPE, spec) as b:
                await sb.stage(b, "data.txt", b"run-b")
                res = {}
                res["uid"] = await sb.execute(b, py("import os;print(os.getuid())"))
                net = (
                    "import socket"
                    + chr(10)
                    + "try:"
                    + chr(10)
                    + " socket.create_connection(({h!r},{p}),timeout=3)"
                    + chr(10)
                    + "except OSError:"
                    + chr(10)
                    + " print('blocked')"
                    + chr(10)
                )
                res["net1"] = await sb.execute(b, py(net.format(h="1.1.1.1", p=53)))
                res["net2"] = await sb.execute(b, py(net.format(h="host.docker.internal", p=80)))
                res["io"] = await sb.execute(
                    b,
                    py(
                        "print(open('/in/data.txt').read());open('/out/result.txt','w').write('ok');"
                        "open('/out/extra','w')"
                    ),
                )
                res["peer"] = await sb.execute(
                    b, py(f"import os;print(os.path.exists({dir_a!r}), os.path.exists('/var/run/docker.sock'))")
                )
                res["env"] = await sb.execute(b, py("print(open('/proc/self/environ').read())"))
                res["list"] = await sb.execute(
                    b, py("import os;print(sorted(os.listdir('/in')));print(open('/in/data.txt').read())")
                )
                res["mounts"] = await sb.execute(b, py("print(open('/proc/self/mountinfo').read())"))
                res["status"] = await sb.execute(b, py("print(open('/proc/self/status').read())"))
                with pytest.raises(SandboxError) as leak:
                    await sb.execute(b, py("pass", env={CANARY_NAME: "x"}))
                res["leak"] = leak.value.code
                res["root_w"] = await sb.execute(b, py("open('/x','w')"))
                outs = await sb.collect(b)
                return res, outs
        return None

    res, outs = run(go())
    uid = int(sb._user.split(":")[0])  # the configured (possibly detected) user; never root
    assert uid != 0 and res["uid"].stdout.strip() == str(uid).encode()
    assert b"blocked" in res["net1"].stdout and b"blocked" in res["net2"].stdout
    assert res["io"].stdout.strip() == b"run-b"
    assert res["list"].stdout.splitlines()[0] == b"['data.txt']"
    assert res["list"].stdout.splitlines()[1] == b"run-b"
    assert res["leak"] == "secret_in_env"
    cap_eff = next(line for line in res["status"].stdout.decode().splitlines() if line.startswith("CapEff:"))
    assert int(cap_eff.split()[1], 16) == 0  # --cap-drop ALL
    # Only /in and /out come from the host; docker's own /etc entries are allowed explicitly.
    docker_own = {"/etc/hosts", "/etc/hostname", "/etc/resolv.conf"}
    for line in res["mounts"].stdout.decode().splitlines():
        parts = line.split(" - ")[0].split()
        if len(parts) < 5:  # print() adds a trailing blank line
            continue
        point = parts[4]
        kernel = point in {"/", "/proc", "/dev", "/sys", "/tmp"} or point.startswith(("/proc/", "/dev/", "/sys/"))
        if point in docker_own or kernel:
            continue
        assert point in {"/in", "/out"}, point
    assert [o.name for o in outs] == ["result.txt"] and outs[0].data == b"ok"
    assert res["peer"].stdout.strip() == b"False False"
    assert b"canary-" not in res["env"].stdout
    assert res["root_w"].exit_code != 0
    assert labelled_containers("live-a") == [] and labelled_containers("live-b") == []
    assert not any(sb.root.iterdir()) if sb.root.exists() else True


def test_limits_and_timeout(tmp_path):
    sb = make(tmp_path)

    async def go():
        async with sandbox_run(sb, "live-lim", SCOPE, SandboxSpec(wall_s=5, memory_mb=64, pids=16)) as h:
            fork = await sb.execute(
                h, py("import os\nfor _ in range(200):\n try: os.fork()\n except OSError: break\nprint('bounded')")
            )
            hog = await sb.execute(h, py("x=bytearray(1024*1024*1024);print(len(x))"))
            slow = await sb.execute(h, py("import time;time.sleep(60)"))
            again = await sb.execute(h, py("print('second')"))
            return fork, hog, slow, again

    fork, hog, slow, again = run(go())
    assert fork.killed != "timeout" and b"bounded" in fork.stdout
    assert hog.killed == "memory"
    assert slow.killed == "timeout"
    assert again.stdout.strip() == b"second"
    assert labelled_containers("live-lim") == []


def test_no_persistence_between_runs(tmp_path):
    sb = make(tmp_path)
    spec = SandboxSpec(wall_s=20, declared_outputs=("result.txt",))
    write = py(
        "import os;open('/tmp/p.txt','w').write('x');open('/out/result.txt','w').write('x');"
        "print(os.path.exists('/tmp/p.txt'), os.path.exists('/out/result.txt'))"
    )
    probe = py(
        "import os;print(os.path.exists('/tmp/p.txt'), os.path.exists('/out/result.txt'), sorted(os.listdir('/in')))"
    )

    async def go():
        async with sandbox_run(sb, "live-persist", SCOPE, spec) as first:
            r1 = await sb.execute(first, write)
        async with sandbox_run(sb, "live-persist", SCOPE, spec) as second:
            return r1, await sb.execute(second, probe)

    r1, res = run(go())
    assert r1.exit_code == 0 and r1.killed == "none"
    assert r1.stdout.strip() == b"True True"
    assert res.stdout.strip() == b"False False []"
    assert labelled_containers("live-persist") == []


@pytest.mark.skipif(
    sys.platform == "win32", reason="bind mounts on Docker Desktop for Windows may not preserve symlinks"
)
def test_symlink_output_refused(tmp_path):
    sb = make(tmp_path)

    async def go():
        async with sandbox_run(sb, "live-sym", SCOPE, SandboxSpec(declared_outputs=("result.txt",))) as h:
            await sb.execute(h, py("import os;os.symlink('/etc/passwd','/out/result.txt')"))
            await sb.collect(h)

    with pytest.raises(SandboxError) as err:
        run(go())
    assert err.value.code == "symlink_refused"


def test_reap_run_removes_crash_leftovers(tmp_path):
    """A crashed worker leaves a labelled container and a workspace; a fresh backend reaps both (P8.4)."""
    import hashlib

    run_id = "live-reap"
    sb = make(tmp_path)
    handle = run(sb.create(run_id, SCOPE, SandboxSpec()))  # never destroyed: the "worker" crashed here
    # Same label scheme as ContainerSandbox.build_create_argv (sha256(run_id)[:16]); keep them in step.
    run_hash = hashlib.sha256(run_id.encode()).hexdigest()[:16]
    try:
        _reap_scenario(sb, handle, run_id, run_hash, tmp_path)
    finally:  # never leave the hand-made container behind when an assertion fails
        for container_id in labelled_containers(run_id):
            subprocess.run(["docker", "rm", "-f", container_id.decode()], capture_output=True)


def _reap_scenario(sb, handle, run_id, run_hash, tmp_path):
    subprocess.run(
        [
            "docker",
            "create",
            "--pull",
            "never",
            "--network",
            "none",
            "--label",
            "rag-foundry.sandbox=1",
            "--label",
            f"rag-foundry.run={run_hash}",
            "--label",
            f"rag-foundry.id={handle.sandbox_id}",
            IMAGE,
            "true",
        ],
        capture_output=True,
        check=True,
    )
    assert len(labelled_containers(run_id)) == 1
    assert (sb.root / handle.sandbox_id).exists()

    fresh = make(tmp_path)  # a new worker process: no in-memory records
    removed = run(fresh.reap_run(run_id, SCOPE))
    assert removed == 2  # one container and one workspace
    assert labelled_containers(run_id) == []
    assert not (fresh.root / handle.sandbox_id).exists()
    assert run(fresh.reap_run(run_id, SCOPE)) == 0  # idempotent
